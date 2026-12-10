"""PRE-03 event-loop probe (M13.1 R5): `python -m app.evaluation.loop_bench --out FILE.jsonl [--tree REPO] ...`.

Starts the backend of `--tree` as a SEPARATE uvicorn process on loopback (synthetic fixtures, mock AI, every state file
in a temporary directory, no integrations), then for each input shape × author route sends one request while a
neighbour loops `GET /api/health` + `GET /api/documents/<doc>` (an ordinary reader). Per request it records:

- the request time and status;
- the neighbour's worst round trip and the longest gap between two neighbour round trips (what a reader waited);
- the server process CPU time spent and its peak RSS while the request ran (`ps`, sampled every 100 ms);
- a hash of the response body with volatile fields (ids, timestamps, versions) removed — the same input must give
  the same answer before and after a change (response equivalence).

Each repeat starts a fresh server; one small request per route warms it up first. A concurrency pass then sends N
identical heavy requests at once. Rows go to the JSONL file, a markdown summary (medians over the repeats) to stdout.
Numbers are measurements of THIS machine at THIS moment, not promises (reports/m13.1/PERFORMANCE.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[3]
HEADERS = {"X-SKH-Client": "test"}
# what the bench server inherits from the caller: paths and locale only (M14.1 PF-09 — `dict(os.environ)` passed a
# developer's tokens, provider and integration settings to the server under test, AUD-13)
ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SYSTEMROOT")
NEIGHBOUR_DOC = "DEMO-PROC-009"
DRAFT_DOC = "DEMO-ADR-002"
ROUTES = (
    "import_preview",
    "authoring_check",
    "draft_create",
    "new_document_draft",
    "draft_update",
    "apply_template_preview",
    "find_related",
)
VOLATILE = frozenset(
    {
        "id",
        "at",
        "draft_id",
        "proposal_id",
        "request_id",
        "created_at",
        "updated_at",
        "retrieved_at",
        "expires_at",
        "branch_name",
        "edit_version",
        "expected_version",
        "base_revision",
        "revision",
        "content_hash",
    }
)
_HEX = re.compile(r"\b[0-9a-f]{32}\b")
PS = shutil.which("ps") or "/bin/ps"
GIT = shutil.which("git") or "/usr/bin/git"


def shapes(size: int) -> dict[str, str]:
    def rep(unit: str) -> str:
        return unit * max(1, size // len(unit.encode("utf-8")))

    section = (
        "## Раздел {i}\n\nАбзац про синтетический набор SYN-{i} и его загрузку: ежедневно, таблица ниже.\n\n"
        "- пункт один\n- пункт со ссылкой [[DEMO-PROC-009]]\n\n| поле | значение |\n|---|---|\n| a{i} | b |\n\n"
    )
    valid = ""
    i = 0
    while len((valid + section.format(i=i)).encode("utf-8")) <= size:
        valid += section.format(i=i)
        i += 1
    return {
        "brackets": rep("[") + "\n",
        "wikilink_open": rep("[[") + "\n",
        "valid_markdown": valid,
        "wikilinks_many": rep("[[DEMO-PROC-009]] ") + "\n",
    }


def _normal(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in sorted(value.items()) if k not in VOLATILE}
    if isinstance(value, list):
        return [_normal(v) for v in value]
    if isinstance(value, str):
        return _HEX.sub("<hex>", value)
    return value


def response_hash(response: httpx.Response) -> str:
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text
    blob = json.dumps(_normal(body), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# --- the server under test ---------------------------------------------------------------------------------------------
class Server:
    def __init__(self, tree: Path, port: int, env: dict[str, str] | None = None) -> None:
        self.tree, self.port = tree, port
        self.extra_env = dict(env or {})  # overrides last (m14_bench: its own corpus and the M13 / M14 flags)
        self.state = Path(tempfile.mkdtemp(prefix="skh-loop-bench-"))
        self.proc: subprocess.Popen[bytes] | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def environment(self) -> dict[str, str]:
        """The server's environment: the allowlisted variables of the caller (paths and locale) and the bench's own
        settings — never a token, an integration URL or a provider of the caller's shell (M14.1 PF-09, AUD-13)."""
        s = self.state
        env = {k: os.environ[k] for k in ENV_ALLOWLIST if k in os.environ}
        env.update(
            {
                "APP_ENV": "local",
                "APP_HOST": "127.0.0.1",
                "APP_PORT": str(self.port),
                "AUTH_MODE": "local_demo",
                "AI_PROVIDER": "mock",
                "LOG_LEVEL": "WARNING",
                "FIXTURES_DIR": str(self.tree / "fixtures" / "knowledge"),
                "LOCAL_KNOWLEDGE_DIR": str(s / "knowledge"),
                "SEARCH_INDEX_PATH": str(s / "search.sqlite3"),
                "APP_STATE_PATH": str(s / "app_state.sqlite3"),
                "PUBLICATION_STATE_PATH": str(s / "publications.sqlite3"),
                "WORK_STATE_PATH": str(s / "work.sqlite3"),
                "CONFLUENCE_MOCK_STATE_PATH": str(s / "mock_confluence_state.json"),
                "TRACKER_FAKE_STATE_DIR": str(s / "tracker-fakes"),
                "ONBOARDING_STATE_DIR": str(s / "onboarding"),
                "DISCOVERY_STATE_DIR": str(s / "discovery"),
                "PYTHONPATH": str(self.tree / "backend"),  # the tree under test, never another checkout
            }
        )
        env.update(self.extra_env)
        return env

    def start(self) -> None:
        s = self.state
        env = self.environment()
        log = open(s / "server.log", "ab")  # noqa: SIM115 - the child process owns it
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "app"],
            cwd=self.tree / "backend",
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{self.base}/api/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None:
                raise SystemExit(f"server exited {self.proc.returncode}; log: {s / 'server.log'}")
            time.sleep(0.2)
        raise SystemExit("server did not start in 120 s")

    def stop(self) -> None:
        if self.proc is not None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc = None
        shutil.rmtree(self.state, ignore_errors=True)

    def usage(self) -> tuple[float, float]:
        """(CPU seconds, RSS MB) of the server process."""
        assert self.proc is not None
        out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [PS, "-o", "time=,rss=", "-p", str(self.proc.pid)], capture_output=True, text=True, check=False
        ).stdout.split()
        if len(out) < 2:
            return 0.0, 0.0
        parts = [float(p) for p in out[0].replace("-", ":").split(":")]
        seconds = sum(p * 60**i for i, p in enumerate(reversed(parts)))
        return seconds, int(out[1]) / 1024


class Neighbour(threading.Thread):
    """An ordinary reader next to the heavy request: health + one document, again and again."""

    def __init__(self, base: str, timeout: float) -> None:
        super().__init__(daemon=True)
        self.base, self.timeout = base, timeout
        self.stop_event = threading.Event()
        self.latencies: list[float] = []
        self.stamps: list[float] = []
        self.errors: list[str] = []

    def run(self) -> None:
        with httpx.Client(base_url=self.base, headers=HEADERS, timeout=self.timeout) as client:
            self.stamps.append(time.perf_counter())
            while not self.stop_event.is_set():
                started = time.perf_counter()
                try:
                    a = client.get("/api/health")
                    b = client.get(f"/api/documents/{NEIGHBOUR_DOC}")
                    if a.status_code != 200 or b.status_code != 200:
                        self.errors.append(f"{a.status_code}/{b.status_code}")
                except httpx.HTTPError as exc:
                    self.errors.append(type(exc).__name__)
                    break
                now = time.perf_counter()
                self.latencies.append(now - started)
                self.stamps.append(now)
                time.sleep(0.02)

    def summary(self) -> dict[str, Any]:
        gaps = [b - a for a, b in zip(self.stamps, self.stamps[1:], strict=False)] or [0.0]
        return {
            "neighbour_probes": len(self.latencies),
            "neighbour_max_s": round(max(self.latencies or [0.0]), 3),
            "neighbour_p50_s": round(statistics.median(self.latencies), 3) if self.latencies else None,
            "neighbour_max_gap_s": round(max(gaps), 3),
            "neighbour_errors": self.errors[:3],
        }


class Sampler(threading.Thread):
    def __init__(self, server: Server) -> None:
        super().__init__(daemon=True)
        self.server = server
        self.stop_event = threading.Event()
        self.peak_rss = 0.0

    def run(self) -> None:
        while not self.stop_event.is_set():
            self.peak_rss = max(self.peak_rss, self.server.usage()[1])
            time.sleep(0.1)


# --- the requests ------------------------------------------------------------------------------------------------------
class Routes:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        doc = client.get(f"/api/documents/{DRAFT_DOC}").json()
        self.revision, self.raw = str(doc["revision"]), str(doc["raw"])

    def changed(self, body: str, tail: str = "") -> str:
        head, sep, rest = self.raw.partition("\n---\n")
        return head + sep + "\n# Раздел\n\nАбзац.\n\n" + body + tail + "\n" + rest

    def draft(self, body: str) -> tuple[str, int]:
        r = self.client.post(
            "/api/drafts",
            json={
                "document_id": DRAFT_DOC,
                "base_revision": self.revision,
                "proposed_content": self.changed(body),
                "reason": "Замер PRE-03 (синтетика)",
            },
        )
        r.raise_for_status()
        return str(r.json()["id"]), int(r.json()["edit_version"])

    def request(
        self, route: str, body: str, draft: tuple[str, int]
    ) -> Callable[[httpx.Client], httpx.Response]:
        draft_id, version = draft
        calls: dict[str, Callable[[httpx.Client], httpx.Response]] = {
            "import_preview": lambda c: c.post(
                "/api/documents/import/preview", json={"content": body, "filename": "pre03.md"}
            ),
            "authoring_check": lambda c: c.post(
                "/api/authoring/check", json={"metadata": {"title": "Замер PRE-03"}, "body": body}
            ),
            "draft_create": lambda c: c.post(
                "/api/drafts",
                json={
                    "document_id": DRAFT_DOC,
                    "base_revision": self.revision,
                    "proposed_content": self.changed(body, "\nЕщё."),
                    "reason": "Замер PRE-03 (синтетика)",
                },
            ),
            "new_document_draft": lambda c: c.post(
                "/api/authoring/drafts",
                json={
                    "template_id": "knowledge_article",
                    "metadata": {"title": "Замер PRE-03"},
                    "body": body,
                    "reason": "Замер PRE-03 (синтетика)",
                },
            ),
            "draft_update": lambda c: c.put(
                f"/api/drafts/{draft_id}",
                json={"expected_version": version, "proposed_content": self.changed(body, "\nПравка.")},
            ),
            "apply_template_preview": lambda c: c.post(
                f"/api/drafts/{draft_id}/apply-template/preview", json={"template_id": "adr"}
            ),
            "find_related": lambda c: c.post(
                "/api/ai/proposals", json={"kind": "find_related", "draft_id": draft_id}
            ),
        }
        return calls[route]


def measure(
    server: Server, calls: list[Callable[[httpx.Client], httpx.Response]], timeout: float
) -> dict[str, Any]:
    neighbour, sampler = Neighbour(server.base, timeout), Sampler(server)
    neighbour.start()
    sampler.start()
    time.sleep(0.2)
    cpu_before, _rss = server.usage()
    results: list[httpx.Response | str] = [""] * len(calls)
    started = time.perf_counter()

    def one(n: int) -> None:
        try:
            with httpx.Client(base_url=server.base, headers=HEADERS, timeout=timeout) as client:
                results[n] = calls[n](client)
        except httpx.HTTPError as exc:
            results[n] = type(exc).__name__

    threads = [threading.Thread(target=one, args=(n,)) for n in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - started
    time.sleep(0.1)
    cpu_after, _rss = server.usage()
    neighbour.stop_event.set()
    sampler.stop_event.set()
    neighbour.join()
    sampler.join()
    responses = [r for r in results if isinstance(r, httpx.Response)]
    return {
        "t_s": round(elapsed, 3),
        "status": [r.status_code if isinstance(r, httpx.Response) else r for r in results],
        "hash": sorted({response_hash(r) for r in responses}),
        "server_cpu_s": round(cpu_after - cpu_before, 2),
        "server_rss_peak_mb": round(sampler.peak_rss, 1),
        **neighbour.summary(),
    }


def run(args: argparse.Namespace) -> list[dict[str, Any]]:
    tree = Path(args.tree).resolve()
    commit = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [GIT, "-C", str(tree), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    bodies = {k: v for k, v in shapes(args.size).items() if not args.shapes or k in args.shapes}
    routes = [r for r in ROUTES if not args.routes or r in args.routes]
    rows: list[dict[str, Any]] = []
    out = open(args.out, "a", encoding="utf-8")  # noqa: SIM115 - closed below
    meta = {"commit": commit, "machine": platform.platform(), "cpus": os.cpu_count(), "size": args.size}

    def emit(row: dict[str, Any]) -> None:
        row = {**meta, **row}
        rows.append(row)
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
        out.flush()
        print(json.dumps(row, ensure_ascii=False), flush=True)

    try:
        for repeat in range(1, args.repeats + 1):
            server = Server(tree, args.port)
            server.start()
            try:
                with httpx.Client(base_url=server.base, headers=HEADERS, timeout=args.timeout) as client:
                    routes_api = Routes(client)
                    warm = routes_api.draft("Прогрев.")
                    for route in routes:  # warm-up: imports, caches, the first snapshot
                        routes_api.request(route, "Прогрев замера.", warm)(client)
                    for shape, body in bodies.items():
                        draft = routes_api.draft(body)
                        for route in routes:
                            row = measure(server, [routes_api.request(route, body, draft)], args.timeout)
                            emit({"repeat": repeat, "shape": shape, "route": route, "concurrency": 1, **row})
                    if repeat == args.repeats and args.concurrency > 1:
                        body = bodies.get("brackets") or next(iter(bodies.values()))
                        draft = routes_api.draft(body)
                        for route in ("import_preview", "authoring_check", "apply_template_preview"):
                            if route not in routes:
                                continue
                            calls = [routes_api.request(route, body, draft)] * args.concurrency
                            row = measure(server, calls, args.timeout)
                            emit(
                                {
                                    "repeat": repeat,
                                    "shape": "brackets",
                                    "route": route,
                                    "concurrency": args.concurrency,
                                    **row,
                                }
                            )
            finally:
                server.stop()
    finally:
        out.close()
    return rows


def summary(rows: list[dict[str, Any]]) -> str:
    groups: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault((row["shape"], row["route"], row["concurrency"]), []).append(row)
    lines = [
        "| shape | route | conc. | n | request s (median) | neighbour max s (median / worst) | max gap s (median) | "
        "server CPU s | RSS peak MB | status | same answer |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (shape, route, conc), items in groups.items():

        def med(key: str, group: list[dict[str, Any]] = items) -> float:
            return round(statistics.median(float(r[key]) for r in group), 2)

        worst = max(float(r["neighbour_max_s"]) for r in items)
        statuses = sorted({str(s) for r in items for s in r["status"]})
        same = len({tuple(r["hash"]) for r in items}) == 1
        lines.append(
            f"| {shape} | {route} | {conc} | {len(items)} | {med('t_s')} | {med('neighbour_max_s')} / {worst:.2f} | "
            f"{med('neighbour_max_gap_s')} | {med('server_cpu_s')} | {med('server_rss_peak_mb')} | "
            f"{','.join(statuses)} | {'yes' if same else 'NO'} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PRE-03 event-loop probe through a real uvicorn (synthetic, offline)"
    )
    parser.add_argument("--tree", default=str(ROOT), help="repository root of the code under test")
    parser.add_argument("--out", required=True, type=Path, help="JSONL file (appended)")
    parser.add_argument("--port", type=int, default=18731)
    parser.add_argument("--size", type=int, default=480_000, help="body bytes per request (default 480 KB)")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--shapes", nargs="*", default=[])
    parser.add_argument("--routes", nargs="*", default=[])
    args = parser.parse_args(argv)
    rows = run(args)
    print()
    print(summary(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
