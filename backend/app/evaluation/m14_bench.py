"""M14 load probe (§10): `python -m app.evaluation.m14_bench --out FILE.jsonl [--tree REPO] [--levels 1,2,4,8]`.

Starts the backend of `--tree` as a SEPARATE uvicorn process on loopback (mock AI, every state file in a temporary
directory, no integrations — the `loop_bench` server), with the synthetic base PLUS generated stress documents:

- a hub: one system that HUB_INTEGRATIONS integrations read from, spread over HUB_DOCS documents (each inside the
  per-document limits of 50 entities / 100 entity relations);
- a cycle: two datasets and two integrations that carry data round between them, and two documents that depend on each
  other;
- a large document (just under the 512 KB `max_document_bytes`) that names the hub and links the hub documents.

Each question runs as N identical concurrent `/api/assistant/ask` requests for N in `--levels`, `--repeats` times, once
with M14 off (M13 only) and once with M14 on, while a neighbour loops `GET /api/health` + one document (an ordinary
reader). Per request: latency, HTTP status and workflow state; per batch: the neighbour's worst round trip, server CPU
and peak RSS. Rows go to the JSONL file, a markdown summary (p50 / p95 per question × level × mode, M14 on vs off) to
stdout. Numbers are measurements of THIS machine at THIS moment, not promises. Synthetic data only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from app.evaluation.loop_bench import GIT, HEADERS, ROOT, Neighbour, Sampler, Server

HUB = "SYS-BENCH-HUB"
HUB_DOCS = 8
HUB_INTEGRATIONS_PER_DOC = 48  # 2 relations each: 96 ≤ 100 per document
HUB_INTEGRATIONS = HUB_DOCS * HUB_INTEGRATIONS_PER_DOC
LARGE_DOC = "DEMO-BENCH-LARGE"
LARGE_BYTES = 500 * 1024  # under max_document_bytes (512 KiB) with the front matter
QUESTIONS: dict[str, dict[str, Any]] = {
    "hub": {"question": f"Какие интеграции читают данные из {HUB}?", "skill_id": "explain_graph"},
    "cycle": {"question": "Как данные из DS-BENCH-A попадают в DS-BENCH-B?", "skill_id": "explain_graph"},
    "large": {
        "question": f"Что документ {LARGE_DOC} говорит о системе {HUB} и её ежедневной выгрузке?",
        "skill_id": "research_compare",
    },
}
MODES = {"m13": "false", "m14": "true"}


# --- the synthetic stress documents ------------------------------------------------------------------------------------
def _front(doc_id: str, title: str, kind: str, extra: str) -> str:
    return (
        f'---\nid: {doc_id}\ntitle: "{title}"\ntype: {kind}\nstatus: approved\nowner: demo-bench\nversion: "1.0"\n'
        f"synthetic: true\nreviewed_at: 2026-12-01\nupdated_at: 2026-12-01\ntags: [bench, нагрузка]\n{extra}---\n"
    )


def hub_document(n: int) -> str:
    doc_id = f"DEMO-BENCH-HUB-{n:02d}"
    entities = []
    if n == 1:
        entities.append(f"  - key: {HUB}\n    kind: system\n    name: Хаб нагрузки\n")
    relations = []
    for i in range(HUB_INTEGRATIONS_PER_DOC):
        key = f"INT-BENCH-{n:02d}-{i:02d}"
        entities.append(f"  - key: {key}\n    kind: integration\n    name: Поток нагрузки {n:02d}-{i:02d}\n")
        relations.append(f"  - subject: {key}\n    predicate: reads_from\n    object: {HUB}\n")
        relations.append(f"  - subject: {key}\n    predicate: writes_to\n    object: SYS-CAT\n")
    extra = "entities:\n" + "".join(entities) + "entity_relations:\n" + "".join(relations)
    body = (
        f"## Назначение\n\nСинтетический документ нагрузки {n:02d}: {HUB_INTEGRATIONS_PER_DOC} потоков читают "
        f"данные из {HUB} и пишут их в каталог (SYS-CAT).\n"
    )
    return _front(doc_id, f"Потоки нагрузки {n:02d}", "integration", extra) + body


def cycle_documents() -> dict[str, str]:
    one = (
        "entities:\n"
        "  - key: DS-BENCH-A\n    kind: dataset\n    name: Набор нагрузки A\n"
        "  - key: DS-BENCH-B\n    kind: dataset\n    name: Набор нагрузки B\n"
        "  - key: INT-BENCH-CYC-1\n    kind: integration\n    name: Цикл нагрузки 1\n"
        "entity_relations:\n"
        "  - subject: INT-BENCH-CYC-1\n    predicate: reads_from\n    object: DS-BENCH-A\n"
        "  - subject: INT-BENCH-CYC-1\n    predicate: writes_to\n    object: DS-BENCH-B\n"
        "relations:\n  depends_on: [DEMO-BENCH-CYC-2]\n"
    )
    two = (
        "entities:\n"
        "  - key: INT-BENCH-CYC-2\n    kind: integration\n    name: Цикл нагрузки 2\n"
        "entity_relations:\n"
        "  - subject: INT-BENCH-CYC-2\n    predicate: reads_from\n    object: DS-BENCH-B\n"
        "  - subject: INT-BENCH-CYC-2\n    predicate: writes_to\n    object: DS-BENCH-A\n"
        "relations:\n  depends_on: [DEMO-BENCH-CYC-1]\n"
    )
    body = (
        "## Назначение\n\nСинтетический цикл нагрузки: данные ходят по кругу между DS-BENCH-A и DS-BENCH-B.\n"
    )
    return {
        "DEMO-BENCH-CYC-1": _front("DEMO-BENCH-CYC-1", "Цикл нагрузки 1", "integration", one) + body,
        "DEMO-BENCH-CYC-2": _front("DEMO-BENCH-CYC-2", "Цикл нагрузки 2", "integration", two) + body,
    }


def large_document(size: int = LARGE_BYTES) -> str:
    head = _front(LARGE_DOC, "Большой документ нагрузки", "integration", "") + "## Назначение\n\n"
    section = (
        "## Раздел {i}\n\nСистема "
        + HUB
        + " ежедневно выгружает пакет {i} в каталог; см. [[DEMO-BENCH-HUB-{h:02d}]].\n\n"
        "- пункт со ссылкой [[DEMO-BENCH-CYC-1]]\n- поле bench_field_{i} не пусто\n\n"
        "| поле | значение |\n|---|---|\n| b{i} | c |\n\n"
    )
    out, i = head, 0
    while len((out + section.format(i=i, h=i % HUB_DOCS + 1)).encode("utf-8")) <= size:
        out += section.format(i=i, h=i % HUB_DOCS + 1)
        i += 1
    return out


def stress_corpus(base: Path, into: Path) -> dict[str, int]:
    """Copies the synthetic base into `into` and adds the stress documents; returns their sizes in bytes."""
    shutil.copytree(base, into)
    folder = into / "bench"
    folder.mkdir()
    docs = {f"DEMO-BENCH-HUB-{n:02d}": hub_document(n) for n in range(1, HUB_DOCS + 1)}
    docs |= cycle_documents()
    docs[LARGE_DOC] = large_document()
    sizes: dict[str, int] = {}
    for doc_id, text in docs.items():
        (folder / f"{doc_id}.md").write_text(text, encoding="utf-8")
        sizes[doc_id] = len(text.encode("utf-8"))
    return sizes


# --- the server ----------------------------------------------------------------------------------------------------------
def bench_server(tree: Path, port: int, corpus: Path, m14: str) -> Server:
    """`loop_bench.Server` over the stress corpus with M13 on and M14 on or off (profiles off)."""
    return Server(
        tree,
        port,
        env={
            "FIXTURES_DIR": str(corpus),
            "M13_ORCHESTRATION_ENABLED": "true",
            "M14_GRAPH_EVIDENCE_ENABLED": m14,
            "ENTITY_GRAPH_ENABLED": "true",
            "M14_SEMANTIC_PROFILES_ENABLED": "false",
        },
    )


# --- one batch -----------------------------------------------------------------------------------------------------------
def batch(server: Server, body: dict[str, Any], n: int, timeout: float) -> dict[str, Any]:
    neighbour, sampler = Neighbour(server.base, timeout), Sampler(server)
    neighbour.start()
    sampler.start()
    time.sleep(0.2)
    cpu_before, _ = server.usage()
    latencies: list[float] = [0.0] * n
    outcomes: list[str] = [""] * n

    def one(k: int) -> None:
        started = time.perf_counter()
        try:
            with httpx.Client(base_url=server.base, headers=HEADERS, timeout=timeout) as client:
                r = client.post("/api/assistant/ask", json=body)
            state = ((r.json().get("workflow") or {}).get("state") or "") if r.status_code == 200 else ""
            outcomes[k] = f"{r.status_code}:{state}"
        except httpx.HTTPError as exc:
            outcomes[k] = type(exc).__name__
        latencies[k] = time.perf_counter() - started

    started = time.perf_counter()
    threads = [threading.Thread(target=one, args=(k,)) for k in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - started
    time.sleep(0.1)
    cpu_after, _ = server.usage()
    neighbour.stop_event.set()
    sampler.stop_event.set()
    neighbour.join()
    sampler.join()
    return {
        "batch_s": round(elapsed, 3),
        "latencies_s": [round(x, 3) for x in latencies],
        "outcomes": outcomes,
        "server_cpu_s": round(cpu_after - cpu_before, 2),
        "server_rss_peak_mb": round(sampler.peak_rss, 1),
        **neighbour.summary(),
    }


def run(args: argparse.Namespace) -> list[dict[str, Any]]:
    tree = Path(args.tree).resolve()
    commit = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [GIT, "-C", str(tree), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    levels = [int(x) for x in args.levels.split(",")]
    questions = {k: v for k, v in QUESTIONS.items() if not args.questions or k in args.questions}
    work = Path(tempfile.mkdtemp(prefix="skh-m14-bench-"))
    rows: list[dict[str, Any]] = []
    try:
        sizes = stress_corpus(tree / "fixtures" / "knowledge", work / "knowledge")
        meta = {
            "commit": commit,
            "machine": platform.platform(),
            "cpus": os.cpu_count(),
            "hub_integrations": HUB_INTEGRATIONS,
            "large_doc_bytes": sizes[LARGE_DOC],
        }
        with open(args.out, "a", encoding="utf-8") as out:
            for mode, flag in MODES.items():
                server = bench_server(tree, args.port, work / "knowledge", flag)
                server.start()
                try:
                    with httpx.Client(base_url=server.base, headers=HEADERS, timeout=args.timeout) as client:
                        for body in questions.values():  # warm-up: imports, the snapshot, both graphs
                            client.post("/api/assistant/ask", json=body)
                    for name, body in questions.items():
                        for level in levels:
                            for repeat in range(1, args.repeats + 1):
                                row = {
                                    **meta,
                                    "mode": mode,
                                    "question": name,
                                    "concurrency": level,
                                    "repeat": repeat,
                                    **batch(server, body, level, args.timeout),
                                }
                                rows.append(row)
                                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                                out.flush()
                                print(json.dumps({k: row[k] for k in ("mode", "question", "concurrency", "repeat", "batch_s", "neighbour_max_s", "outcomes")}, ensure_ascii=False), flush=True)  # fmt: skip
                finally:
                    server.stop()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return rows


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def summary(rows: list[dict[str, Any]]) -> str:
    groups: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault((row["question"], row["concurrency"], row["mode"]), []).append(row)
    lines = [
        "| question | conc. | mode | requests | p50 s | p95 s | max s | neighbour max s | server CPU s (median) | "
        "RSS peak MB | outcomes |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    p95: dict[tuple[str, int, str], float] = {}
    for (question, level, mode), items in sorted(groups.items()):
        lat = [x for r in items for x in r["latencies_s"]]
        p95[(question, level, mode)] = _pct(lat, 0.95)
        outcomes = sorted({o for r in items for o in r["outcomes"]})
        lines.append(
            f"| {question} | {level} | {mode} | {len(lat)} | {statistics.median(lat):.3f} | {_pct(lat, 0.95):.3f} | "
            f"{max(lat):.3f} | {max(r['neighbour_max_s'] for r in items):.3f} | "
            f"{statistics.median(r['server_cpu_s'] for r in items):.2f} | "
            f"{max(r['server_rss_peak_mb'] for r in items):.1f} | {', '.join(outcomes)} |"
        )
    lines += ["", "| question | conc. | p95 M13 s | p95 M14 s | M14 vs M13 |", "|---|---|---|---|---|"]
    for (question, level, mode), value in sorted(p95.items()):
        if mode != "m14" or (question, level, "m13") not in p95:
            continue
        base = p95[(question, level, "m13")]
        change = f"{(value - base) / base * 100:+.0f} %" if base else "n/a"
        lines.append(f"| {question} | {level} | {base:.3f} | {value:.3f} | {change} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M14 load probe through a real uvicorn (synthetic, offline)")
    parser.add_argument("--tree", default=str(ROOT), help="repository root of the code under test")
    parser.add_argument("--out", required=True, type=Path, help="JSONL file (appended)")
    parser.add_argument("--port", type=int, default=18741)
    parser.add_argument("--levels", default="1,2,4,8")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--questions", nargs="*", default=[])
    args = parser.parse_args(argv)
    rows = run(args)
    print()
    print(summary(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
