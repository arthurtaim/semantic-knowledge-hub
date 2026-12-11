"""M14 load probe (§10, method of M14.1 PF-09): `python -m app.evaluation.m14_bench --out FILE.jsonl [--tree REPO]
[--base-tree BASE_REPO] [--scenarios S1,S2,...] [--levels 1,2,4] [--repeats 2]`.

Starts the backend of a tree as a SEPARATE uvicorn process on loopback (mock AI, every state file in a temporary
directory, no integrations — the `loop_bench` server; its environment is an allowlist, never the caller's shell) over
the synthetic base PLUS generated stress documents. The scenarios are the independent audit's series (M14.1):

- S1 one document of ~500 KB (`research_compare`);
- S2 six documents of ~500 KB each (`research_compare`);
- S3 a ~480 KB document with 12 typed links to documents its body never names (`explain_graph`);
- S4 a hub with P > 1: HUB_MULTI integrations, every load document declares the hub (`explain_graph`);
- S5 = S4 with a cold cache: a fresh server per batch, no warm-up — the first request builds both graphs;
- S6 = S3 with a 1 s workflow budget (`M13_ORCHESTRATION_WALL_SECONDS=1`): the deadline must hold;
- hub (P = 1, the M14 bench's), cycle (data and documents that go round).

Modes: `base` — the BASE tree (`--base-tree`, e.g. a worktree of the merge base) as it is; `m14_off` / `m14_on` — the
tree under test with M14 off / on. Without `--base-tree` there is no base column (the code under test with the flag
off is NOT the base). Warm scenarios: one server per mode and corpus, one warm-up request, then the batches; cold
scenarios: a fresh server per batch.

Each batch runs N identical concurrent `/api/assistant/ask` requests while a neighbour loops `GET /api/health` + one
document (an ordinary reader). Per request: latency, HTTP status and workflow state; per batch: the neighbour's worst
round trip and longest gap, server CPU and peak RSS, the machine's load average before and after. Rows go to the JSONL
file, a markdown summary to stdout. Numbers are measurements of THIS machine at THIS moment, not promises; compare
modes of one run, on the same machine. Synthetic data only.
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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.evaluation.loop_bench import GIT, HEADERS, ROOT, Neighbour, Sampler, Server

HUB = "SYS-BENCH-HUB"
HUB_DOCS = 8
HUB_INTEGRATIONS_PER_DOC = 48  # 2 relations each: 96 ≤ 100 per document
HUB_INTEGRATIONS = HUB_DOCS * HUB_INTEGRATIONS_PER_DOC
HUB_MULTI = 16_000  # S4/S5: integrations of the P > 1 hub (the audit's 16k; 32k with --hub-integrations)
LARGE_DOC = "DEMO-BENCH-LARGE"
LARGE_BYTES = 500 * 1024  # under max_document_bytes (512 KiB) with the front matter
SIX = tuple(f"DEMO-BENCH-L{k}" for k in range(1, 7))
GL_DOC = "DEMO-BENCH-GL"
# S3: the typed links of the large document (existing synthetic documents; its body names none of them)
GL_TARGETS = (
    "DEMO-PROC-001",
    "DEMO-PROC-002",
    "DEMO-PROC-003",
    "DEMO-PROC-004",
    "DEMO-PROC-005",
    "DEMO-PROC-006",
    "DEMO-PROC-007",
    "DEMO-PROC-008",
    "DEMO-PROC-010",
    "DEMO-SEM-001",
    "DEMO-SEM-002",
    "DEMO-SEM-003",
)
MODE_FLAGS: dict[str, dict[str, str]] = {
    "base": {},  # the base tree as it is (it may not know the M14 flag at all)
    "m14_off": {"M14_GRAPH_EVIDENCE_ENABLED": "false"},
    "m14_on": {"M14_GRAPH_EVIDENCE_ENABLED": "true"},
}
COMMON_FLAGS = {"M13_ORCHESTRATION_ENABLED": "true", "ENTITY_GRAPH_ENABLED": "true", "M14_SEMANTIC_PROFILES_ENABLED": "false"}  # fmt: skip


@dataclass(frozen=True)
class Scenario:
    corpus: str  # "stress" | "stress2" | "hubmulti"
    question: str
    skill_id: str
    cold: bool = False
    flags: dict[str, str] = field(default_factory=dict)

    @property
    def body(self) -> dict[str, str]:
        return {"question": self.question, "skill_id": self.skill_id}


_LARGE_Q = f"Что документ {LARGE_DOC} говорит о системе {HUB} и её ежедневной выгрузке?"
_SIX_Q = "Что документы " + ", ".join(SIX) + f" говорят о ежедневной выгрузке системы {HUB}?"
_GL_Q = f"Как документ {GL_DOC} связан с другими документами?"
_HUB_Q = f"Какие интеграции читают данные из {HUB}?"
SCENARIOS: dict[str, Scenario] = {
    "S1": Scenario("stress", _LARGE_Q, "research_compare"),
    "S2": Scenario("stress2", _SIX_Q, "research_compare"),
    "S3": Scenario("stress2", _GL_Q, "explain_graph"),
    "S4": Scenario("hubmulti", _HUB_Q, "explain_graph"),
    "S5": Scenario("hubmulti", _HUB_Q, "explain_graph", cold=True),
    "S6": Scenario("stress2", _GL_Q, "explain_graph", flags={"M13_ORCHESTRATION_WALL_SECONDS": "1"}),
    "hub": Scenario("stress", _HUB_Q, "explain_graph"),
    "cycle": Scenario("stress", "Как данные из DS-BENCH-A попадают в DS-BENCH-B?", "explain_graph"),
}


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
    return _write(folder, docs)


def _write(folder: Path, docs: dict[str, str]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for doc_id, text in docs.items():
        (folder / f"{doc_id}.md").write_text(text, encoding="utf-8")
        sizes[doc_id] = len(text.encode("utf-8"))
    return sizes


def _renamed_large(doc_id: str, size: int, extra_front: str = "", *, names_others: bool = True) -> str:
    text = large_document(size).replace(LARGE_DOC, doc_id)
    if not names_others:  # the body names no other document: its links come only from the front matter
        text = text.replace("см. [[DEMO-BENCH-HUB-", "см. раздел HUBX-").replace(
            "[[DEMO-BENCH-CYC-1]]", "пункт без ссылки"
        )
    if extra_front:
        text = text.replace("tags: [bench, нагрузка]\n", "tags: [bench, нагрузка]\n" + extra_front, 1)
    return text


def stress2_corpus(base: Path, into: Path) -> dict[str, int]:
    """S2/S3/S6: the stress corpus + six ~500 KB documents + one ~480 KB document with 12 typed links (audit `stress2`)."""
    sizes = stress_corpus(base, into)
    folder = into / "bench2"
    folder.mkdir()
    docs = {doc_id: _renamed_large(doc_id, LARGE_BYTES) for doc_id in SIX}
    links = "relations:\n  depends_on: [" + ", ".join(GL_TARGETS) + "]\n"
    docs[GL_DOC] = _renamed_large(GL_DOC, LARGE_BYTES - 20 * 1024, links, names_others=False)
    return sizes | _write(folder, docs)


def hubmulti_corpus(base: Path, into: Path, integrations: int = HUB_MULTI) -> dict[str, int]:
    """S4/S5: the synthetic base + a hub with P > 1 — every load document declares the hub and the load catalog and
    48 integrations (96 relations: inside the per-document limits) that read from the hub (audit `hub_multi`)."""
    shutil.copytree(base, into)
    folder = into / "hubmulti"
    folder.mkdir()
    docs: dict[str, str] = {}
    for n in range(integrations // HUB_INTEGRATIONS_PER_DOC):
        doc_id = f"DEMO-HM-{n:05d}"
        ents = [
            f"  - key: {HUB}\n    kind: system\n    name: Хаб нагрузки\n",
            "  - key: SYS-HMCAT\n    kind: system\n    name: Каталог нагрузки\n",
        ]
        rels = []
        for i in range(HUB_INTEGRATIONS_PER_DOC):
            key = f"INT-HM-{n:05d}-{i:02d}"
            ents.append(f"  - key: {key}\n    kind: integration\n    name: Поток {n:05d}-{i:02d}\n")
            rels.append(f"  - subject: {key}\n    predicate: reads_from\n    object: {HUB}\n")
            rels.append(f"  - subject: {key}\n    predicate: writes_to\n    object: SYS-HMCAT\n")
        extra = "entities:\n" + "".join(ents) + "entity_relations:\n" + "".join(rels)
        body = f"## Назначение\n\nСинтетический документ нагрузки {n:05d}: потоки читают данные из {HUB}.\n"
        docs[doc_id] = _front(doc_id, f"Потоки HM {n:05d}", "integration", extra) + body
    return _write(folder, docs)


def build_corpus(kind: str, base: Path, into: Path, *, hub_integrations: int = HUB_MULTI) -> Path:
    if kind == "stress":
        stress_corpus(base, into)
    elif kind == "stress2":
        stress2_corpus(base, into)
    elif kind == "hubmulti":
        hubmulti_corpus(base, into, hub_integrations)
    else:
        raise ValueError(f"unknown corpus {kind!r}")
    return into


# --- the plan ------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Run:
    scenario: str
    mode: str
    tree: Path
    flags: dict[str, str]


def plan(tree: Path, base_tree: Path | None, scenarios: list[str]) -> list[Run]:
    """Every scenario in every mode: the base column only with a base tree (never the code under test, flag off)."""
    modes = [("base", base_tree)] if base_tree is not None else []
    modes += [("m14_off", tree), ("m14_on", tree)]
    return [
        Run(name, mode, where, {**MODE_FLAGS[mode], **SCENARIOS[name].flags})
        for name in scenarios
        for mode, where in modes
        if where is not None
    ]


# --- one batch -----------------------------------------------------------------------------------------------------------
def bench_server(tree: Path, port: int, corpus: Path, flags: dict[str, str]) -> Server:
    """`loop_bench.Server` over a stress corpus: M13 on, the entity graph on, profiles off, plus the run's flags."""
    return Server(tree, port, env={"FIXTURES_DIR": str(corpus), **COMMON_FLAGS, **flags})


def _load() -> list[float]:
    return [round(x, 2) for x in os.getloadavg()]


def batch(server: Server, body: dict[str, Any], n: int, timeout: float) -> dict[str, Any]:
    loadavg_before = _load()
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
        "loadavg_before": loadavg_before,
        "loadavg_after": _load(),
        **neighbour.summary(),
    }


def _commit(tree: Path) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [GIT, "-C", str(tree), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()


def run(args: argparse.Namespace) -> list[dict[str, Any]]:
    tree = Path(args.tree).resolve()
    base_tree = Path(args.base_tree).resolve() if args.base_tree else None
    levels = [int(x) for x in args.levels.split(",")]
    names = [x for x in args.scenarios.split(",") if x]
    unknown = sorted(set(names) - set(SCENARIOS))
    if unknown:
        raise SystemExit(f"unknown scenarios: {', '.join(unknown)}")
    runs = plan(tree, base_tree, names)
    work = Path(tempfile.mkdtemp(prefix="skh-m14-bench-"))
    corpora: dict[str, Path] = {}
    rows: list[dict[str, Any]] = []
    meta = {"machine": platform.platform(), "cpus": os.cpu_count(), "hub_multi": args.hub_integrations}
    try:
        with open(args.out, "a", encoding="utf-8") as out:
            for item in runs:
                scenario = SCENARIOS[item.scenario]
                if (
                    scenario.corpus not in corpora
                ):  # the synthetic base of the tree under test, for every mode
                    corpora[scenario.corpus] = build_corpus(
                        scenario.corpus,
                        tree / "fixtures" / "knowledge",
                        work / scenario.corpus,
                        hub_integrations=args.hub_integrations,
                    )
                head = {**meta, "commit": _commit(item.tree), "scenario": item.scenario, "mode": item.mode,
                        "cache": "cold" if scenario.cold else "warm", "flags": item.flags}  # fmt: skip
                for row in _batches(item, scenario, corpora[scenario.corpus], levels, args):
                    row = {**head, **row}
                    rows.append(row)
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    out.flush()
                    print(json.dumps({k: row[k] for k in ("scenario", "mode", "cache", "concurrency", "repeat", "batch_s", "neighbour_max_s", "outcomes")}, ensure_ascii=False), flush=True)  # fmt: skip
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return rows


def _batches(
    item: Run, scenario: Scenario, corpus: Path, levels: list[int], args: argparse.Namespace
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if scenario.cold:  # a fresh server per batch: the first request builds the snapshot and both graphs
        for level in levels:
            for repeat in range(1, args.repeats + 1):
                server = bench_server(item.tree, args.port, corpus, item.flags)
                started = time.perf_counter()
                server.start()
                try:
                    rows.append({"concurrency": level, "repeat": repeat,
                                 "startup_s": round(time.perf_counter() - started, 2),
                                 **batch(server, scenario.body, level, args.timeout)})  # fmt: skip
                finally:
                    server.stop()
        return rows
    server = bench_server(item.tree, args.port, corpus, item.flags)
    server.start()
    try:
        with httpx.Client(base_url=server.base, headers=HEADERS, timeout=args.timeout) as client:
            warm = time.perf_counter()
            client.post(
                "/api/assistant/ask", json=scenario.body
            )  # warm-up: imports, the snapshot, both graphs
            warm_s = round(time.perf_counter() - warm, 3)
        for level in levels:
            for repeat in range(1, args.repeats + 1):
                rows.append({"concurrency": level, "repeat": repeat, "warmup_s": warm_s,
                             **batch(server, scenario.body, level, args.timeout)})  # fmt: skip
    finally:
        server.stop()
    return rows


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def summary(rows: list[dict[str, Any]]) -> str:
    groups: dict[tuple[str, int, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault((row["scenario"], row["concurrency"], row["mode"], row["cache"]), []).append(row)
    lines = [
        "| scenario | conc. | mode | cache | requests | p50 s | p95 s | max s | neighbour max s | server CPU s (median) | "
        "RSS peak MB | load 1 min (before/after, max) | outcomes |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    p95: dict[tuple[str, int, str], float] = {}
    for (scenario, level, mode, cache), items in sorted(groups.items()):
        lat = [x for r in items for x in r["latencies_s"]]
        p95[(scenario, level, mode)] = _pct(lat, 0.95)
        outcomes = sorted({o for r in items for o in r["outcomes"]})
        before = max(r["loadavg_before"][0] for r in items)
        after = max(r["loadavg_after"][0] for r in items)
        lines.append(
            f"| {scenario} | {level} | {mode} | {cache} | {len(lat)} | {statistics.median(lat):.3f} | "
            f"{_pct(lat, 0.95):.3f} | {max(lat):.3f} | {max(r['neighbour_max_s'] for r in items):.3f} | "
            f"{statistics.median(r['server_cpu_s'] for r in items):.2f} | "
            f"{max(r['server_rss_peak_mb'] for r in items):.1f} | {before:.2f}/{after:.2f} | {', '.join(outcomes)} |"
        )
    lines += ["", "| scenario | conc. | p95 base s | p95 M14 off s | p95 M14 on s |", "|---|---|---|---|---|"]
    for scenario, level in sorted({(s, c) for s, c, _m in p95}):
        cells = [p95.get((scenario, level, m)) for m in ("base", "m14_off", "m14_on")]
        lines.append(
            f"| {scenario} | {level} | " + " | ".join("—" if c is None else f"{c:.3f}" for c in cells) + " |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M14 load probe through a real uvicorn (synthetic, offline)")
    parser.add_argument("--tree", default=str(ROOT), help="repository root of the code under test")
    parser.add_argument(
        "--base-tree", default=None, help="repository root of the BASE (e.g. a worktree of main)"
    )
    parser.add_argument("--out", required=True, type=Path, help="JSONL file (appended)")
    parser.add_argument("--port", type=int, default=18741)
    parser.add_argument("--scenarios", default="S1,S2,S3,S4,S5,S6,hub,cycle")
    parser.add_argument("--levels", default="1,2,4")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--hub-integrations", type=int, default=HUB_MULTI)
    args = parser.parse_args(argv)
    rows = run(args)
    print()
    print(summary(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
