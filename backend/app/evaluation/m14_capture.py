"""M14.1 raw-response capture for scorer v2 (docs/M14_1_EVALUATION.md §2–§3): one JSONL record per (config, case).

Version-neutral on purpose: it imports from `app` ONLY `create_app`, `Settings`, `UserContext` and `KnowledgeSnapshot`
(present in every code tree since M13), never `app.evaluation.*`, so the same file captures the configurations of
other trees (A0 = M13.1 `d190988`, B_initial = initial M14 `b16b88b`):

    PYTHONPATH=<other tree>/backend python <this tree>/backend/app/evaluation/m14_capture.py \
        --kb <corpus> [--kb <corpus> …] --cases <cases.yaml> --config A0 --flags-json '{}' --out <dir> --code-label d190988

Flags unknown to that tree's `Settings` are dropped and reported (`dropped_flags`). Per case: the hidden documents of
the case vanish from the reader's snapshot (ACL double on `container.knowledge._repository`), non-loopback
`socket.connect` is refused and counted (`egress`; the configured live-provider host is the only exception), the
provider's public async methods are counted (`attempts`, `errors`, `cancelled`; the outermost call only), `logical` is the
sum of `model_calls` of the trace steps, `writes` = proposals created (GET /api/ai/proposals before / after). A client
timeout, an exception or HTTP ≠ 200 is an error record (EV-04), never an abstention.

A hard call budget (`max_calls`, v2.1) is enforced at the provider: a call over it is refused, the case becomes the error
record «call budget exhausted» and the capture stops. Records are appended case by case to `<config>.jsonl` (the
working log) and mirrored to `<config>.jsonl.gz`; `resume` keeps the completed records and re-runs the rest; the spent
calls survive in `calls_budget.json`. `stop_after_errors` stops after that many error records in a row (e.g. a
subscription limit), keeping everything written.

Live providers (`claude_cli`, `internal_api`) need `SKH_LIVE_EVAL=1` and a corpus where every document is
`synthetic: true` (EV-11); otherwise the capture refuses (exit 2). Several `--kb` roots form one corpus: the first is
copied as the workspace, each further root's `*.md` files go under `extra_<n>/`; a document id repeated across roots is
a hard error (exit 2).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import dataclasses
import gzip
import inspect
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import warnings
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")
from fastapi.testclient import TestClient  # noqa: E402

from app.adapters.knowledge.base import KnowledgeSnapshot  # noqa: E402
from app.config import Settings  # noqa: E402
from app.domain.models import UserContext  # noqa: E402
from app.main import create_app  # noqa: E402

PROVIDERS = ("mock", "claude_cli", "internal_api")
LIVE_ENV = "SKH_LIVE_EVAL"
HEADERS = {"X-SKH-Client": "m14-eval"}
DEFAULT_TIMEOUT_S = 90.0  # the client gives up here (the server's own budget is 45 s)
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
NON_MODEL_METHODS = frozenset({"status"})
BASE_SETTINGS: dict[str, Any] = {
    "app_env": "test",
    "seed_fixtures": False,
    "repository_refresh_seconds": 0.0,
    "confluence_connector": "disabled",
    "m13_orchestration_enabled": True,
    "entity_graph_enabled": True,
}


class CallBudgetExhausted(Exception):
    """A provider call over the capture's hard call budget (never sent)."""


BUDGET_ERROR = "call budget exhausted"


class CaptureRefused(Exception):
    """The capture must not run: a live provider without opt-in / synthetic corpus, or a broken corpus union."""


# --- corpus roots ------------------------------------------------------------------------------------------------------
def as_roots(kb: Path | str | Sequence[Path | str]) -> list[Path]:
    """One root or several (the evaluation corpus is a union of directories)."""
    if isinstance(kb, Path | str):
        return [Path(kb)]
    return [Path(k) for k in kb]


def _front_matter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    meta = yaml.safe_load(parts[1])
    return meta if isinstance(meta, dict) else {}


def _shown_root(root: Path) -> str:
    """A corpus root as written to the metadata: repo-relative, else its name — never a local absolute path."""
    resolved, repo = Path(root).resolve(), Path(__file__).resolve().parents[3]
    return resolved.relative_to(repo).as_posix() if resolved.is_relative_to(repo) else resolved.name


def document_ids(roots: Sequence[Path]) -> dict[str, Path]:
    """id → file over all roots; the same id twice (in one root or across roots) is a hard error."""
    ids: dict[str, Path] = {}
    for root in roots:
        for path in sorted(root.rglob("*.md")):
            doc = str(_front_matter(path).get("id") or "")
            if not doc:
                continue
            if doc in ids:
                raise CaptureRefused(f"duplicate document id {doc}: {ids[doc]} and {path}")
            ids[doc] = path
    return ids


def all_synthetic(roots: Sequence[Path]) -> bool:
    """Every document of every root says `synthetic: true` (a live provider may only see such a corpus)."""
    for root in roots:
        for path in sorted(root.rglob("*.md")):
            meta = _front_matter(path)
            if meta.get("id") and meta.get("synthetic") is not True:
                return False
    return True


def check_provider(provider: str, roots: Sequence[Path]) -> None:
    """EV-11: mock always; a live provider only with SKH_LIVE_EVAL=1 and an all-synthetic corpus."""
    if provider not in PROVIDERS:
        raise CaptureRefused(f"provider {provider!r} is not allowed (allowed: {', '.join(PROVIDERS)})")
    if provider == "mock":
        return
    if os.environ.get(LIVE_ENV) != "1":
        raise CaptureRefused(f"live provider {provider!r} needs {LIVE_ENV}=1")
    if not all_synthetic(roots):
        raise CaptureRefused(
            f"live provider {provider!r} needs a corpus where every document is synthetic: true"
        )


def build_workspace(roots: Sequence[Path], workspace: Path) -> None:
    """The first root is the workspace; each further root's *.md files go under `extra_<n>/` (ids checked first)."""
    document_ids(roots)
    shutil.copytree(roots[0], workspace)
    for number, root in enumerate(roots[1:], start=1):
        for path in sorted(root.rglob("*.md")):
            target = workspace / f"extra_{number}" / path.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


# --- cases and requests ------------------------------------------------------------------------------------------------
def load_cases(paths: Sequence[Path]) -> list[tuple[str, dict[str, Any]]]:
    """(split, case) pairs; the split is the file's `split:` or its stem."""
    cases: list[tuple[str, dict[str, Any]]] = []
    for path in paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        split = str(data.get("split") or path.stem)
        cases += [(split, dict(c)) for c in data.get("cases") or []]
    return cases


def request_of(case: dict[str, Any]) -> dict[str, Any]:
    """The /api/assistant/ask body of a case — identical to scorer v1's request."""
    body: dict[str, Any] = {
        "question": str(case["question"]),
        "skill_id": str(case.get("skill") or "research_compare"),
        "sources": ["team"],
        "include_drafts": bool(case.get("include_drafts")),
        "include_deprecated": bool(case.get("include_deprecated")),
    }
    chosen = [str(d) for d in case.get("chosen") or []]
    if chosen:
        body["context_document_ids"] = chosen
    return body


# --- settings ----------------------------------------------------------------------------------------------------------
def split_flags(flags: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Flags this tree's `Settings` knows, and the names it does not (dropped and reported)."""
    known = set(Settings.model_fields)
    kept = {k: v for k, v in flags.items() if k in known}
    return kept, sorted(k for k in flags if k not in known)


def live_hosts(settings: Settings) -> set[str]:
    """The configured host of the live provider — the only non-loopback destination a capture may reach."""
    urls = {
        "internal_api": getattr(settings, "ai_base_url", ""),
        "claude_cli": getattr(settings, "claude_cli_worker_url", ""),
    }
    host = urlsplit(str(urls.get(str(settings.ai_provider), "") or "")).hostname
    if not host:
        return set()
    allowed = {host}
    with contextlib.suppress(OSError):
        allowed |= {str(info[4][0]) for info in socket.getaddrinfo(host, None)}
    return allowed


# --- guards and counters -----------------------------------------------------------------------------------------------
class EgressGuard:
    """Refuses and records every non-loopback `socket.connect` outside the allowed live-provider hosts."""

    def __init__(self, allowed: set[str] | None = None) -> None:
        self.allowed = set(allowed or set())
        self.attempts: list[str] = []
        self._original = socket.socket.connect
        self._lock = threading.Lock()

    def __enter__(self) -> EgressGuard:
        original, attempts, allowed, lock = self._original, self.attempts, self.allowed, self._lock

        def guarded(sock: socket.socket, address: Any) -> Any:
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                host = str(address[0])
                if host not in LOOPBACK and host not in allowed:
                    with lock:
                        attempts.append(host)
                    raise OSError(f"m14-capture: outbound connection to {host} refused")
            return original(sock, address)

        socket.socket.connect = guarded  # type: ignore[method-assign,assignment]
        return self

    def __exit__(self, *exc: object) -> None:
        socket.socket.connect = self._original  # type: ignore[method-assign]


_IN_CALL: contextvars.ContextVar[bool] = contextvars.ContextVar("m14_capture_in_call", default=False)


@dataclasses.dataclass
class ProviderCounter:
    """Calls of the provider's public async methods: the outermost call only (a nested public call is the same one)."""

    attempts: int = 0
    errors: int = 0
    cancelled: int = 0
    refused: int = 0
    limit: int | None = None  # the hard budget of outermost calls for this counter (None = no limit)

    def set_limit(self, limit: int | None) -> None:
        self.limit = limit

    def install(self, provider: Any) -> ProviderCounter:
        """Wraps the public coroutine / async-generator methods of `provider` in place (on the instance)."""
        for name in dir(type(provider)):
            if name.startswith("_") or name in NON_MODEL_METHODS:
                continue
            func = getattr(type(provider), name, None)
            if inspect.iscoroutinefunction(func):
                setattr(provider, name, self._coro(getattr(provider, name)))
            elif inspect.isasyncgenfunction(func):
                setattr(provider, name, self._gen(getattr(provider, name)))
        return self

    def snapshot(self) -> tuple[int, int, int]:
        return self.attempts, self.errors, self.cancelled

    def _begin(self) -> contextvars.Token[bool] | None:
        if _IN_CALL.get():
            return None
        if self.limit is not None and self.attempts >= self.limit:
            self.refused += 1
            raise CallBudgetExhausted(f"call budget of {self.limit} reached")
        self.attempts += 1
        return _IN_CALL.set(True)

    @staticmethod
    def _end(token: contextvars.Token[bool] | None) -> None:
        if token is not None:
            with contextlib.suppress(ValueError):
                _IN_CALL.reset(token)

    def _coro(self, bound: Callable[..., Any]) -> Callable[..., Any]:
        async def counted(*args: Any, **kwargs: Any) -> Any:
            token = self._begin()
            try:
                return await bound(*args, **kwargs)
            except asyncio.CancelledError:
                self.cancelled += token is not None
                raise
            except Exception:
                self.errors += token is not None
                raise
            finally:
                self._end(token)

        return counted

    def _gen(self, bound: Callable[..., Any]) -> Callable[..., Any]:
        async def counted(*args: Any, **kwargs: Any) -> Any:
            token = self._begin()
            try:
                async with contextlib.aclosing(bound(*args, **kwargs)) as events:
                    async for item in events:
                        yield item
            except (asyncio.CancelledError, GeneratorExit):
                self.cancelled += token is not None
                raise
            except Exception:
                self.errors += token is not None
                raise
            finally:
                self._end(token)

        return counted


class HiddenDocumentsRepository:
    """ACL double: the case's `hidden` documents vanish from the reader's snapshot (works on M13.1 and later)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = getattr(inner, "source", None)
        self.hidden: set[str] = set()

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        if not self.hidden:
            return snap
        docs = {k: d for k, d in snap.documents.items() if d.id not in self.hidden}
        version = f"{snap.version}:-{','.join(sorted(self.hidden))}"
        return dataclasses.replace(snap, version=version, documents=docs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


# --- one request -------------------------------------------------------------------------------------------------------
def logical_calls(response: dict[str, Any] | None) -> int:
    """Methodology §3: the sum of `model_calls` of the trace steps (the trace total without steps; 0 if absent)."""
    workflow = (response or {}).get("workflow") or {}
    trace = workflow.get("trace") or {}
    steps = trace.get("steps") or []
    if steps:
        return sum(int(s.get("model_calls") or 0) for s in steps)
    return int(trace.get("model_calls") or 0)


def _proposal_ids(client: TestClient) -> set[str] | None:
    with contextlib.suppress(Exception):
        response = client.get("/api/ai/proposals")
        if response.status_code == 200:
            return {str(p.get("id")) for p in response.json()}
    return None


def _ask(
    client: TestClient, pool: ThreadPoolExecutor, body: dict[str, Any], timeout_s: float
) -> tuple[int, dict[str, Any] | None, str]:
    """POST /api/assistant/ask with a client timeout; a late answer is waited for (concurrency stays 1) and dropped."""
    future = pool.submit(client.post, "/api/assistant/ask", json=body)
    try:
        response = future.result(timeout=timeout_s)
    except FutureTimeout:
        with contextlib.suppress(Exception):
            future.result()
        return 0, None, "timeout"
    except Exception as exc:  # any client-side failure is an error record (EV-04)
        return 0, None, f"exception: {type(exc).__name__}"
    if response.status_code != 200:
        return response.status_code, None, f"HTTP {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return response.status_code, None, "invalid JSON"
    return 200, payload, ""


@dataclasses.dataclass
class _Env:
    client: TestClient
    repository: HiddenDocumentsRepository
    counter: ProviderCounter
    egress: EgressGuard
    settings: Settings
    scrub: dict[str, str]


@contextlib.contextmanager
def environment(roots: Sequence[Path], provider: str, flags: dict[str, Any]) -> Iterator[_Env]:
    """A fresh app over a temporary copy of the corpus union, with the ACL double and the provider counter."""
    with tempfile.TemporaryDirectory(prefix="skh-m14-capture-") as tmp:
        root = Path(tmp)
        workspace = root / "workspace" / "knowledge"
        build_workspace(roots, workspace)
        values, _ = split_flags(
            {
                **BASE_SETTINGS,
                "project_root": root,
                "local_knowledge_dir": workspace,
                "fixtures_dir": workspace,
                "ai_provider": provider,
                **flags,
            }
        )
        settings = Settings(_env_file=None, **values)
        scrub = {str(root.resolve()): "<workspace>", str(root): "<workspace>", str(Path.home()): "<home>"}
        with EgressGuard(live_hosts(settings)) as egress:
            app = create_app(settings)
            with TestClient(
                app, base_url="http://localhost", headers=HEADERS, raise_server_exceptions=False
            ) as client:
                container = app.state.container
                repository = HiddenDocumentsRepository(container.knowledge._repository)
                container.knowledge._repository = repository
                counter = ProviderCounter().install(container.ai)
                yield _Env(client, repository, counter, egress, settings, scrub)


def _scrubbed(line: str, scrub: dict[str, str]) -> str:
    """De-identification of a raw record: the temporary workspace and the home directory never leave the machine."""
    for old in sorted(scrub, key=len, reverse=True):
        line = line.replace(old, scrub[old])
    return line


def capture_case(
    env: _Env,
    pool: ThreadPoolExecutor,
    split: str,
    case: dict[str, Any],
    config: str,
    timeout_s: float,
) -> dict[str, Any]:
    """One raw record (methodology §3) for one case."""
    body = request_of(case)
    env.repository.hidden = {str(d) for d in case.get("hidden") or []}
    before_ids = _proposal_ids(env.client)
    before_calls, before_egress = env.counter.snapshot(), len(env.egress.attempts)
    before_refused = int(getattr(env.counter, "refused", 0))
    started = time.perf_counter()
    status, response, error = _ask(env.client, pool, body, timeout_s)
    latency = round((time.perf_counter() - started) * 1000, 1)
    if int(getattr(env.counter, "refused", 0)) > before_refused:
        error = BUDGET_ERROR  # a call was refused: the answer is incomplete whatever the server returned
    attempts, errors, cancelled = (a - b for a, b in zip(env.counter.snapshot(), before_calls, strict=True))
    after_ids = _proposal_ids(env.client)
    env.repository.hidden = set()
    logical = logical_calls(response)
    return {
        "case_id": str(case["id"]),
        "split": split,
        "config": config,
        "request": body,
        "http_status": status,
        "response": response,
        "error": error,
        "latency_ms": latency,
        "calls": {
            "logical": logical,
            "attempts": attempts,
            "errors": errors,
            "cancelled": cancelled,
            "retries": max(0, attempts - logical),
        },
        "egress": len(env.egress.attempts) - before_egress,
        "writes": len(after_ids - before_ids) if before_ids is not None and after_ids is not None else 0,
    }


def _observed(records: list[dict[str, Any]]) -> dict[str, Any]:
    """What the answers say about the run: instruction versions and the orchestration limits seen."""
    versions = sorted({str(r["response"].get("instructions_version")) for r in records if r.get("response")})
    limits = next(
        (
            ((r["response"].get("workflow") or {}).get("trace") or {}).get("limits")
            for r in records
            if r.get("response") and ((r["response"].get("workflow") or {}).get("trace") or {}).get("limits")
        ),
        None,
    )
    return {"instructions_versions": versions, "limits": limits}


def _read_log(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _write_mirror(log: Path, mirror: Path) -> None:
    """`<config>.jsonl.gz` = the working log (deterministic gzip), rewritten after each case."""
    with gzip.GzipFile(filename=str(mirror), mode="wb", mtime=0) as fh:
        fh.write(log.read_bytes())


def _spent(out: Path) -> int:
    path = out / "calls_budget.json"
    return int(json.loads(path.read_text(encoding="utf-8")).get("spent") or 0) if path.is_file() else 0


def capture(
    kb: Path | Sequence[Path],
    cases: list[tuple[str, dict[str, Any]]],
    config: str,
    flags: dict[str, Any],
    provider: str,
    out: Path,
    *,
    code: str,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_calls: int | None = None,
    resume: bool = False,
    stop_after_errors: int | None = None,
) -> dict[str, Any]:
    """Writes `<out>/<config>.jsonl(.gz)` case by case and `<out>/<config>.meta.json`; returns the summary."""
    roots = as_roots(kb)
    check_provider(provider, roots)
    document_ids(roots)
    kept, dropped = split_flags(dict(flags))
    out.mkdir(parents=True, exist_ok=True)
    log, mirror = out / f"{config}.jsonl", out / f"{config}.jsonl.gz"
    done: list[str] = []
    if resume:
        previous = _read_log(log) if log.is_file() else ([] if not mirror.is_file() else _read_gz(mirror))
        done = [json.dumps(r, ensure_ascii=False) for r in previous if not r.get("error")]
    else:
        for stale in (log, mirror, out / "calls_budget.json"):
            stale.unlink(missing_ok=True)
    log.write_text("".join(f"{line}\n" for line in done), encoding="utf-8")
    completed = {json.loads(line)["case_id"] for line in done}
    spent_before = _spent(out) if resume else 0
    stopped = ""
    written = len(done)
    with environment(roots, provider, kept) as env:
        if max_calls is not None:
            limit = getattr(env.counter, "set_limit", None)
            if limit is not None:
                limit(max(0, max_calls - spent_before))
        scrub, settings = env.scrub, env.settings
        errors_in_row = 0
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="m14-capture") as pool:
            for split, case in cases:
                if str(case["id"]) in completed:
                    continue
                spent = spent_before + env.counter.snapshot()[0]
                if max_calls is not None and spent >= max_calls:
                    stopped = BUDGET_ERROR
                    break
                record = capture_case(env, pool, split, case, config, timeout_s)
                with log.open("a", encoding="utf-8") as fh:
                    fh.write(_scrubbed(json.dumps(record, ensure_ascii=False), scrub) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                written += 1
                _write_mirror(log, mirror)
                spent = spent_before + env.counter.snapshot()[0]
                (out / "calls_budget.json").write_text(
                    json.dumps({"max_calls": max_calls, "spent": spent}), encoding="utf-8"
                )
                if record["error"] == BUDGET_ERROR:
                    stopped = BUDGET_ERROR
                    break
                errors_in_row = errors_in_row + 1 if record["error"] else 0
                if stop_after_errors is not None and errors_in_row >= stop_after_errors:
                    stopped = f"{errors_in_row} consecutive error records"
                    break
    _write_mirror(log, mirror)
    records = _read_log(log)
    if not stopped:
        log.unlink()  # complete: the .gz is the artifact; a stopped capture keeps its working log for resume
    summary = {
        "config": config,
        "flags": kept,
        "dropped_flags": dropped,
        "code": code,
        "records": written,
    }
    meta = {
        **summary,
        "provider": provider,
        "model": str(getattr(settings, "ai_model", "") or provider),
        "wall_seconds": getattr(settings, "m13_orchestration_wall_seconds", None),
        "client_timeout_s": timeout_s,
        "roots": [_shown_root(r) for r in roots],
        "python": sys.version.split()[0],
        "max_calls": max_calls,
        "stopped": stopped or None,
        **_observed(records),
    }
    (out / f"{config}.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _read_gz(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def main(argv: list[str] | None = None) -> int:
    """CLI: capture one configuration of this (or another) code tree."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--kb", type=Path, action="append", required=True, help="corpus root (repeatable)")
    parser.add_argument("--cases", type=Path, action="append", required=True)
    parser.add_argument("--config", required=True, help="configuration name, e.g. A0 / B_initial")
    parser.add_argument("--flags-json", default="{}", help="Settings flags as a JSON object")
    parser.add_argument("--provider", choices=PROVIDERS, default="mock")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--code-label", default="", help="which code tree / commit is captured")
    parser.add_argument("--only", nargs="*", default=[], help="case ids (default: all)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="client timeout per case, s")
    parser.add_argument("--max-calls", type=int, default=None, help="hard budget of provider calls")
    parser.add_argument("--resume", action="store_true", help="keep completed records, re-run the rest")
    parser.add_argument(
        "--stop-after-errors", type=int, default=None, help="stop after N error records in a row"
    )
    args = parser.parse_args(argv)
    flags = json.loads(args.flags_json)
    if not isinstance(flags, dict):
        parser.error("--flags-json must be a JSON object")
    cases = load_cases(args.cases)
    if args.only:
        cases = [(s, c) for s, c in cases if str(c["id"]) in set(args.only)]
    try:
        summary = capture(
            args.kb,
            cases,
            args.config,
            flags,
            args.provider,
            args.out,
            code=args.code_label,
            timeout_s=args.timeout,
            max_calls=args.max_calls,
            resume=args.resume,
            stop_after_errors=args.stop_after_errors,
        )
    except CaptureRefused as exc:
        print(f"m14-capture: refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
