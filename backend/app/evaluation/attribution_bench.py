"""AUD-01 probe: the cost of claim attribution against the input size, per input shape (M13.1 audit remediation).

`python -m app.evaluation.attribution_bench functions --tree REPO [--tree REPO2 ...] --out FILE.jsonl`
    every consumer of `app/domain/attribution.py` — M13 `claims_of`, M12 `quality_review._claims`, M10
    `extract_rules` and, where the tree has the module, `governed` / `clauses` / `roles` themselves — on every input
    shape at 10…320 KB, three repeats each. Each (tree, consumer, shape) runs in a CHILD process that imports THAT
    tree's code (`python -P` with `PYTHONPATH=<tree>/backend`), so the old and the new code are measured by the same
    probe. A measurement that does not finish within `--timeout` seconds kills the child: the size is recorded as
    a timeout and the larger sizes of that series are not run (a regex cannot be interrupted from inside).
`python -m app.evaluation.attribution_bench http --tree REPO --out FILE.jsonl`
    the real path: a separate uvicorn of the tree (`loop_bench.Server`: synthetic fixtures, mock AI, temporary state),
    one bulk-import upload (`POST /api/onboarding/batches`, one `.md` file: M8 analysis → M10 rules) and one M12
    quality review of a draft per shape and size, while a neighbour loops `GET /api/health` + `GET /api/documents/…`.

Shapes (the owner's remediation task §1.3): whitespace between two identifiers, whitespace between a relation word and
an identifier, spaces + tabs + a line break, thousands of identifiers, thousands of relation words before one
identifier, relation words before a long coordinated chain, ordinary short relations, text without identifiers,
WikiLinks mixed with plain identifiers, Russian and English relation words mixed. Synthetic text only; numbers are
measurements of THIS machine at THIS moment (`reports/m13.1/audit/AUD01_AUD02_REMEDIATION.md`).
"""

from __future__ import annotations

import argparse
import io
import itertools
import json
import os
import queue
import statistics
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

SIZES_KB = (10, 20, 40, 80, 160, 320)
SHAPES = (
    "ws_between_ids",
    "ws_after_relation_word",
    "mixed_whitespace",
    "many_ids",
    "many_relation_words",
    "relation_chain",
    "short_relations",
    "no_ids",
    "wikilinks",
    "ru_en_operators",
    # relation words inside ONE long whitespace-free token: every one of them reads the rest of the token unless the
    # stretch before the name is read once per name (AUD-01, found after the first fix)
    "relation_words_in_one_token",
    "source_words_in_one_token",
    "bracketed_relation_words",
    "source_words_before_a_chain",
    "source_words_before_spaces",
)
CONSUMERS = ("claims_of", "m12_claims", "m10_rules", "governed", "clauses", "roles")
FRONT = "---\nid: SYN-AUD-001\ntitle: AUD-01\ntype: process\nstatus: approved\nowner: team\ntags: [aud01]\nsynthetic: true\n---\n"


def _fit(head: str, unit: str, tail: str, size: int) -> str:
    """`head` + `unit` repeated + `tail`, about `size` UTF-8 bytes in all."""
    room = size - len((head + tail).encode("utf-8"))
    return head + unit * max(1, room // len(unit.encode("utf-8"))) + tail


def _units(make: Callable[[int], str], size: int) -> str:
    """`make(0) make(1) …` joined by spaces until about `size` UTF-8 bytes."""
    parts: list[str] = []
    used, i = 0, 0
    while used < size:
        part = make(i)
        parts.append(part)
        used += len(part.encode("utf-8")) + 1
        i += 1
    return " ".join(parts)


def body(shape: str, size: int) -> str:
    """One Markdown paragraph (no front matter) of about `size` bytes in the given shape, ending with a period."""
    if shape == "ws_between_ids":  # the auditor's reproduction: «вместо A⟨spaces⟩B»
        return _fit(
            "INT-RELM-DEMO обновляется ежечасно и пишет в датасет вместо DATASET-RELA-DEMO",
            " ",
            "DATASET-RELB-DEMO.",
            size,
        )
    if shape == "ws_after_relation_word":
        return _fit(
            "INT-RELM-DEMO обновляется ежечасно и пишет в датасет вместо", " ", "DATASET-RELA-DEMO.", size
        )
    if shape == "mixed_whitespace":  # spaces and tabs with ONE line break: a soft wrap, still one paragraph
        half = _fit("", " \t", "", size // 2)
        return f"INT-RELM-DEMO обновляется ежечасно вместо DATASET-RELA-DEMO{half}\n{half}DATASET-RELB-DEMO."
    if shape == "many_ids":
        return "Наборы " + _units(lambda i: f"DATASET-N{i}-DEMO", size) + " обновляются ежечасно."
    if shape == "many_relation_words":
        return _fit("", "вместо ", "DATASET-RELA-DEMO обновляется ежечасно.", size)
    if shape == "relation_chain":  # relation words, then a long chain «A и B и C …» every one of them governs
        chain = " и ".join(f"DATASET-C{i}-DEMO" for i in range(max(1, size // 40)))
        return "вместо " * max(1, size // 28) + chain + " обновляются ежечасно."
    if shape == "short_relations":
        return _units(
            lambda i: (
                f"Согласно регламенту SYN-REG-{i}, набор DATASET-A{i}-DEMO обновляется ежечасно вместо "
                f"DATASET-B{i}-DEMO, а интеграция INT-{i}-DEMO пишет в датасет DATASET-A{i}-DEMO."
            ),
            size,
        )
    if shape == "no_ids":
        return _fit(
            "Набор ", "согласно регламенту по данным мониторинга вместо   замены see    ", "ежечасно.", size
        )
    if shape == "wikilinks":
        return _fit(
            "[[INT-RELM-DEMO]] обновляется ежечасно вместо [[DATASET-RELA-DEMO]]",
            " ",
            "[[DATASET-RELB-DEMO]] и DATASET-RELM-DEMO.",
            size,
        )
    if shape == "ru_en_operators":
        return _units(
            lambda i: (
                f"DATASET-E{i}-DEMO is refreshed hourly instead of DATASET-F{i}-DEMO и вместо DATASET-G{i}-DEMO "
                f"according to SYN-R{i} согласно SYN-S{i} see SYN-T{i} unlike SYN-U{i} заменяет SYN-V{i}"
            ),
            size,
        )
    if (
        shape == "relation_words_in_one_token"
    ):  # more than MAX_GOVERN_WORDS words after the token: governs nothing
        return _fit("", "вместо/", " a b c d DATASET-RELA-DEMO обновляется ежечасно.", size)
    if shape == "source_words_in_one_token":  # a source word, then a pending name
        return _fit("", "согласно/", " DATASET-RELA-DEMO обновляется ежечасно.", size)
    if shape == "bracketed_relation_words":
        return _fit("", "вместо(x)", " a b c d DATASET-RELA-DEMO обновляется ежечасно.", size)
    if shape == "source_words_before_a_chain":
        chain = " и ".join(f"DATASET-C{i}-DEMO" for i in range(max(1, size // 80)))
        return _fit("", "согласно/", " " + chain + " обновляются ежечасно.", size)
    if shape == "source_words_before_spaces":  # the name, then a run of spaces read by `_set_off`
        return (
            "согласно/" * max(1, size // 34)
            + " DATASET-RELA-DEMO"
            + " " * (size // 2)
            + "обновляется ежечасно."
        )
    raise ValueError(shape)


# --- the child: measures one consumer of ONE tree (imports only that tree's `app`) ----------------------------------
def _consumer(name: str) -> Callable[[str], int]:
    if name == "claims_of":
        from app.orchestration.claims import claims_of

        return lambda text: len(claims_of(text))
    if name == "m12_claims":
        from app.adapters.knowledge.records import build_record
        from app.services import quality_review as qr

        def m12(text: str) -> int:
            raw = (FRONT + "# Раздел\n\n" + text + "\n").encode("utf-8")
            record = build_record(
                raw,
                path="SYN-AUD-001.md",
                source="local",
                source_uri_for="local://{id}",
                revision="r",
                updated_at=None,
                is_demo=True,
                issues=[],
            )
            if record is None:
                raise RuntimeError("the synthetic front matter no longer builds a record")
            return len(qr._claims(record))

        return m12
    if name == "m10_rules":
        from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules

        registry = Registry()

        def m10(text: str) -> int:
            source = SourceText(
                document_id="SYN-AUD-001",
                revision="r",
                status="approved",
                title="t",
                body="## Потоки\n\n" + text,
            )
            result = extract_rules(source, registry)
            return len(result.candidates)

        return m10
    from app.domain import attribution
    from app.services.quality_review import _KEY_RE

    if name == "governed":
        return lambda text: len(attribution.governed(text, [m.span() for m in _KEY_RE.finditer(text)]))
    if name == "clauses":
        return lambda text: len(attribution.clauses(text))
    if name == "roles":
        return lambda text: len(attribution.roles(text, _KEY_RE)[0])
    raise ValueError(name)


def child(consumer: str, shape: str, sizes: list[int], repeats: int) -> None:
    try:
        call = _consumer(consumer)
    except ImportError as exc:  # the tree has no such module (attribution.py is new in M13.1)
        print(json.dumps({"skip": f"{type(exc).__name__}: {exc}"}), flush=True)
        return
    call(body(shape, 2_000))  # warm-up: imports, compiled patterns
    for size in sizes:
        text = body(shape, size * 1000)
        for repeat in range(1, repeats + 1):
            cpu, wall = time.thread_time(), time.perf_counter()
            result = call(text)
            row = {
                "size_kb": size,
                "bytes": len(text.encode("utf-8")),
                "repeat": repeat,
                "cpu_s": round(time.thread_time() - cpu, 4),
                "wall_s": round(time.perf_counter() - wall, 4),
                "result": result,
            }
            print(json.dumps(row), flush=True)


# --- the parent ------------------------------------------------------------------------------------------------------
def _commit(tree: Path) -> str:
    out = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "-C", str(tree), "rev-parse", "--short", "HEAD"],  # noqa: S607 - git from PATH, read-only
        capture_output=True,
        text=True,
        check=False,
    )
    return out.stdout.strip() or tree.name


def _series(
    tree: Path, consumer: str, shape: str, sizes: list[int], repeats: int, timeout: float
) -> list[dict[str, Any]]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(tree / "backend"),
        "PYTHONHASHSEED": "0",
    }
    argv = [sys.executable, "-P", __file__, "child", consumer, shape, ",".join(map(str, sizes)), str(repeats)]
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        argv, cwd=tree / "backend", env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    rows: list[dict[str, Any]] = []
    expected = [(size, r) for size in sizes for r in range(1, repeats + 1)]
    for size, repeat in expected:
        try:
            line = lines.get(timeout=timeout)
        except queue.Empty:
            proc.kill()
            rows.append({"size_kb": size, "repeat": repeat, "timeout_s": timeout})
            break
        if line is None:
            error = (proc.stderr.read() if proc.stderr else "")[-400:]
            rows.append({"size_kb": size, "repeat": repeat, "error": error or f"exit {proc.wait()}"})
            break
        row = json.loads(line)
        if "skip" in row:
            rows.append({"skip": row["skip"]})
            break
        rows.append(row)
    proc.kill()
    proc.wait()
    return rows


def functions(args: argparse.Namespace) -> list[dict[str, Any]]:
    out = open(args.out, "a", encoding="utf-8")  # noqa: SIM115 - closed below
    rows: list[dict[str, Any]] = []
    try:
        for tree_arg in args.tree:
            tree = Path(tree_arg).resolve()
            commit = _commit(tree)
            for consumer in args.consumers or CONSUMERS:
                for shape in args.shapes or SHAPES:
                    for row in _series(tree, consumer, shape, args.sizes, args.repeats, args.timeout):
                        row = {"tree": commit, "consumer": consumer, "shape": shape, **row}
                        rows.append(row)
                        out.write(json.dumps(row, ensure_ascii=False) + "\n")
                        out.flush()
                        print(json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        out.close()
    return rows


def http(args: argparse.Namespace) -> list[dict[str, Any]]:
    import httpx

    from app.evaluation.loop_bench import DRAFT_DOC, HEADERS, Server, measure

    out = open(args.out, "a", encoding="utf-8")  # noqa: SIM115 - closed below
    rows: list[dict[str, Any]] = []
    try:
        for tree_arg in args.tree:
            tree = Path(tree_arg).resolve()
            commit = _commit(tree)
            server = Server(tree, args.port)
            server.start()
            try:
                with httpx.Client(base_url=server.base, headers=HEADERS, timeout=args.timeout) as client:
                    doc = client.get(f"/api/documents/{DRAFT_DOC}").json()
                    revision, raw = str(doc["revision"]), str(doc["raw"])

                    def upload(text: str) -> Callable[[httpx.Client], httpx.Response]:
                        content = ("# AUD-01\n\n" + text + "\n").encode("utf-8")
                        return lambda c: c.post(
                            "/api/onboarding/batches",
                            files=[("files", ("aud01.md", content, "text/markdown"))],
                            data={"source_kind": "files"},
                        )

                    def review(
                        text: str, raw: str = raw, revision: str = revision
                    ) -> Callable[[httpx.Client], httpx.Response]:
                        head, sep, rest = raw.partition("\n---\n")
                        created = client.post(
                            "/api/drafts",
                            json={
                                "document_id": DRAFT_DOC,
                                "base_revision": revision,
                                "proposed_content": head + sep + "\n# AUD-01\n\n" + text + "\n" + rest,
                                "reason": "Замер AUD-01 (синтетика)",
                            },
                        )
                        created.raise_for_status()
                        draft_id = created.json()["id"]
                        return lambda c: c.post(
                            f"/api/drafts/{draft_id}/quality-review",
                            json={"mode": "rules", "scope": "linked"},
                        )

                    def upload_zip(text: str) -> Callable[[httpx.Client], httpx.Response]:
                        # the auditor's path: one .md in a ZIP without compression (DEFLATE of a run of spaces
                        # trips the archive ratio guard before the parser)
                        buffer = io.BytesIO()
                        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
                            archive.writestr("aud01/aud01.md", "# AUD-01\n\n" + text + "\n")
                        content = buffer.getvalue()
                        return lambda c: c.post(
                            "/api/onboarding/batches",
                            files=[("files", ("aud01.zip", content, "application/zip"))],
                            data={"source_kind": "zip"},
                        )

                    routes = {
                        "onboarding_upload": upload,
                        "onboarding_zip": upload_zip,
                        "draft_quality_review": review,
                    }
                    for name in routes:  # warm-up
                        routes[name]("Прогрев SYN-A обновляется ежечасно.")(client)
                    routes = {
                        name: build for name, build in routes.items() if name in (args.routes or routes)
                    }
                    for shape in args.shapes or SHAPES:
                        for route, build in routes.items():
                            stopped = False
                            for size in args.sizes:
                                if stopped:
                                    break
                                for repeat in range(1, args.repeats + 1):
                                    call = build(body(shape, size * 1000))
                                    row = measure(server, [call], args.timeout)
                                    row = {
                                        "tree": commit,
                                        "route": route,
                                        "shape": shape,
                                        "size_kb": size,
                                        "repeat": repeat,
                                        **row,
                                    }
                                    rows.append(row)
                                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                                    out.flush()
                                    print(json.dumps(row, ensure_ascii=False), flush=True)
                                    # the larger sizes of this series would only take longer
                                    if float(row["t_s"]) > args.stop_after:
                                        stopped = True
                                        break
            finally:
                server.stop()
    finally:
        out.close()
    return rows


def summary(rows: list[dict[str, Any]], key: str) -> str:
    """Median per size and the growth from one size to the next (×2 input: ~2 linear, ~4 quadratic)."""
    groups: dict[tuple[str, str, str], dict[int, list[float]]] = {}
    marks: dict[tuple[str, str, str], dict[int, str]] = {}
    for row in rows:
        if "skip" in row:
            continue
        group = (str(row["tree"]), str(row.get("consumer") or row.get("route")), str(row["shape"]))
        size = int(row["size_kb"])
        if "timeout_s" in row or "error" in row:
            marks.setdefault(group, {})[size] = f"> {row['timeout_s']} s" if "timeout_s" in row else "error"
            continue
        groups.setdefault(group, {}).setdefault(size, []).append(float(row[key]))
    sizes = sorted({s for g in groups.values() for s in g} | {s for g in marks.values() for s in g})
    head = (
        "| tree | consumer / route | shape | " + " | ".join(f"{s} KB" for s in sizes) + " | max ×2 growth |"
    )
    lines = [head, "|" + "---|" * (len(sizes) + 4)]
    for group in sorted(set(groups) | set(marks)):
        values = groups.get(group, {})
        medians = {s: statistics.median(v) for s, v in values.items()}
        cells = [marks.get(group, {}).get(s) or (f"{medians[s]:.3f}" if s in medians else "—") for s in sizes]
        steps = [
            medians[b] / medians[a]
            for a, b in itertools.pairwise(sizes)
            if a in medians and b in medians and medians[a] >= 0.005
        ]
        growth = f"{max(steps):.1f}" if steps else "—"
        lines.append(f"| {group[0]} | {group[1]} | {group[2]} | " + " | ".join(cells) + f" | {growth} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "child":
        _, consumer, shape, sizes, repeats = argv
        child(consumer, shape, [int(s) for s in sizes.split(",")], int(repeats))
        return 0
    parser = argparse.ArgumentParser(description="AUD-01 attribution cost probe (synthetic, offline)")
    parser.add_argument("mode", choices=("functions", "http"))
    parser.add_argument("--tree", action="append", required=True, help="repository root; may repeat")
    parser.add_argument("--out", required=True, type=Path, help="JSONL file (appended)")
    parser.add_argument("--sizes", type=lambda s: [int(x) for x in s.split(",")], default=list(SIZES_KB))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=90.0, help="seconds per measurement")
    parser.add_argument(
        "--stop-after", type=float, default=60.0, help="http: stop a series after a slower request"
    )
    parser.add_argument("--port", type=int, default=18741)
    parser.add_argument("--shapes", nargs="*", default=[])
    parser.add_argument("--consumers", nargs="*", default=[])
    parser.add_argument(
        "--routes", nargs="*", default=[], help="http: onboarding_upload onboarding_zip draft_quality_review"
    )
    args = parser.parse_args(argv)
    if args.mode == "functions":
        rows = functions(args)
        print()
        print(summary(rows, "cpu_s"))
    else:
        rows = http(args)
        print()
        print(summary(rows, "t_s"))
        print()
        print(summary(rows, "neighbour_max_s"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
