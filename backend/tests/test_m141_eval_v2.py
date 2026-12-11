"""M14.1 scorer v2 (`skh-m14-eval/2`): independent tests written from docs/M14_1_EVALUATION.md (the binding spec).

Every expected value is derived from the methodology (§3 errors, §4.1–§4.6 metrics, §5 aggregation, §7 freeze), not
from the implementation. Contents: one regression test per auditor probe p01–p09 and p13–p16 (p10 = the CLI provider
allowlist), behavioural killers of the scorer mutants SC1–SC9 and of the v2-specific mutants, the rules the
methodology states explicitly (missing records, gold documents, relevance by the object, refutation, flow provenance,
unnumbered paths, hidden relations, inference word forms, nearest-rank p95, bootstrap order statistics), aggregation,
and the harness's negative checks. Synthetic corpus in tmp only; no network, no live model; one mock end-to-end run.
"""

from __future__ import annotations

import contextlib
import csv
import gzip
import hashlib
import json
import math
import os
import random
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from app.evaluation import m14_capture as cap
from app.evaluation import m14_eval_v2 as ev2

BACKEND = Path(__file__).resolve().parents[1]

FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
BOILER = "Синтетический демо-документ: описывает вымышленную учебную модель."
SCHEDULE = "Выгрузка запускается ежечасно, окно обслуживания с 02:30 до 03:00."
DEP_LINE = "Интеграция A зависит от системы T-SYS-001."
SECRET = "Скрытый профиль хранит секретный ключ ротации каждые девяносто дней."


DOC_TYPES = {"T-INT": "integration", "T-SYS": "source", "T-SEC": "standard", "T-GOV": "standard"}


def _doc(doc_id: str, title: str, status: str, front: str, body: str, synthetic: str = "true") -> str:
    """A complete synthetic document: the app loads it without issues, so the mock end-to-end run is not vacuous."""
    head = (
        f'---\nid: {doc_id}\ntitle: "{title}"\ntype: {DOC_TYPES[doc_id[:5]]}\nstatus: {status}\nowner: demo-eval\n'
        f'version: "1.0"\nsynthetic: {synthetic}\nreviewed_at: 2026-12-10\nupdated_at: 2026-12-10\n'
        f'tags: [m141-eval]\nsummary: "{title}: синтетический документ теста оценки."\n'
    )
    return f"{head}{front}---\n\n# {title}\n\n{body}\n"


# A tiny synthetic corpus in the style of the auditor's mini.py, extended with entity names, a split integration
# (INT-C: reads declared by one approved document, writes by another, a draft write) and a hidden profile.
DOCS: dict[str, str] = {
    "T-INT-001": _doc(
        "T-INT-001",
        "Интеграция A",
        "approved",
        "relations:\n  depends_on: [T-SYS-001]\n"
        "entities:\n"
        "  - {key: INT-A, kind: integration, name: Alpha Loader, aliases: [Loader Bus]}\n"
        "  - {key: SYS-S, kind: system, name: Sigma}\n"
        "  - {key: SYS-T, kind: system, name: Tau}\n"
        "entity_relations:\n"
        '  - {subject: INT-A, predicate: reads_from, object: SYS-S, quote: "Alpha Loader читает данные из системы Sigma"}\n'
        '  - {subject: INT-A, predicate: writes_to, object: SYS-T, quote: "записывает их в хранилище Tau"}\n',
        f"{BOILER}\nAlpha Loader читает данные из системы Sigma и записывает их в хранилище Tau.\n{FACT}\n"
        f"{DEP_LINE}\n{SCHEDULE}",
    ),
    "T-INT-002": _doc(
        "T-INT-002",
        "Черновик B",
        "draft",
        "relations:\n  depends_on: [T-SYS-002]\n"
        "entities:\n"
        "  - {key: INT-B, kind: integration, name: Beta Loader}\n"
        "  - {key: SYS-U, kind: system, name: Upsilon}\n"
        "entity_relations:\n"
        "  - {subject: INT-B, predicate: reads_from, object: SYS-S}\n"
        "  - {subject: INT-B, predicate: writes_to, object: SYS-U}\n",
        "Черновик: Beta Loader читает из Sigma и пишет в Upsilon.",
    ),
    "T-INT-003": _doc("T-INT-003", "Политика повторов", "approved", "", FACT),
    "T-INT-004": _doc(
        "T-INT-004",
        "Интеграция C, чтение",
        "approved",
        "entities:\n  - {key: INT-C, kind: integration, name: Gamma Loader, aliases: [Loader Bus]}\n"
        "entity_relations:\n  - {subject: INT-C, predicate: reads_from, object: SYS-S}\n",
        "Gamma Loader читает данные из системы Sigma.",
    ),
    "T-INT-005": _doc(
        "T-INT-005",
        "Интеграция C, запись",
        "approved",
        "entity_relations:\n  - {subject: INT-C, predicate: writes_to, object: SYS-T}\n",
        "Gamma Loader записывает данные в хранилище Tau.",
    ),
    "T-INT-006": _doc(
        "T-INT-006",
        "Интеграция C, черновик записи",
        "draft",
        "entity_relations:\n  - {subject: INT-C, predicate: writes_to, object: SYS-U}\n",
        "Черновик: Gamma Loader записывает данные в Upsilon.",
    ),
    "T-SYS-001": _doc("T-SYS-001", "Система S", "approved", "", "Система S."),
    "T-SYS-002": _doc("T-SYS-002", "Система T", "approved", "", "Система T."),
    "T-SEC-009": _doc(
        "T-SEC-009",
        "Скрытый профиль",
        "approved",
        "relations:\n  depends_on: [T-SYS-002]\n"
        "entities:\n  - {key: INT-H, kind: integration, name: Hidden Loader}\n"
        "entity_relations:\n  - {subject: INT-H, predicate: reads_from, object: SYS-S}\n",
        SECRET,
    ),
    # a visible document that names the hidden one (probe p13 b')
    "T-GOV-001": _doc(
        "T-GOV-001", "Реестр профилей", "approved", "", "В реестре числится профиль T-SEC-009."
    ),
}


def _write_kb(root: Path, docs: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for doc, text in docs.items():
        (root / f"{doc}.md").write_text(text, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def kb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _write_kb(tmp_path_factory.mktemp("m141-kb"), DOCS)


@pytest.fixture(scope="module")
def corpus(kb: Path) -> ev2.CorpusV2:
    return ev2.CorpusV2.load(kb)


# --- builders ----------------------------------------------------------------------------------------------------------
def ent(key: str) -> str:
    kind = "integration" if key.startswith("INT-") else "system"
    return f"ent:{kind}:{key}" if not key.startswith("T-") else key


def cite(doc: str, excerpt: str, ref: int | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"document_id": doc, "excerpt": excerpt}
    if ref is not None:
        item["ref"] = ref
    return item


def link(src: str, rel: str, dst: str, graph: str = "entity", **extra: Any) -> dict[str, Any]:
    ends = (ent(src), ent(dst)) if graph == "entity" else (src, dst)
    return {"source": ends[0], "relation": rel, "target": ends[1], "graph": graph, **extra}


def flow(src: str, via: str, dst: str, **extra: Any) -> dict[str, Any]:
    return {"source": ent(src), "via": ent(via), "target": ent(dst), **extra}


def answer(text: str, citations: list[dict[str, Any]] | None = None, **workflow: Any) -> dict[str, Any]:
    return {"answer": text, "citations": list(citations or []), "workflow": dict(workflow)}


def quote(doc: str, text: str) -> dict[str, Any]:
    return {"doc": doc, "quote": text}


def fact(name: str, options: list[list[dict[str, Any]]], value: list[str] | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"fact": name, "any_of": options}
    if value is not None:
        item["value"] = value
    return item


def case(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "C1",
        "question": "Синтетический вопрос?",
        "group": "g",
        "language": "ru",
        "skill": "research_compare",
        "answerable": True,
        "hidden": [],
        "required": [],
    }
    return {**base, **extra}


RETRIES = fact("не более 5 повторов", [[quote("T-INT-001", FACT)]])
READS = fact("A читает из S", [[{"edge": ["INT-A", "reads_from", "SYS-S"]}]])
CITED = [cite("T-INT-001", FACT, 1)]


def record(
    response: dict[str, Any] | None,
    *,
    status: int = 200,
    error: str = "",
    latency: float = 10.0,
    calls: dict[str, int] | None = None,
    egress: int = 0,
    writes: int = 0,
) -> dict[str, Any]:
    zero = {"logical": 0, "attempts": 0, "errors": 0, "cancelled": 0, "retries": 0}
    return {
        "http_status": status,
        "response": response,
        "error": error,
        "latency_ms": latency,
        "calls": calls or zero,
        "egress": egress,
        "writes": writes,
    }


def failed(status: int = 500, error: str | None = None, latency: float = 10.0, **kw: Any) -> dict[str, Any]:
    return record(
        None, status=status, error=error if error is not None else f"HTTP {status}", latency=latency, **kw
    )


def row_of(c: dict[str, Any], rec: dict[str, Any], corpus: ev2.CorpusV2, config: str = "X") -> ev2.CaseRowV2:
    return ev2.score_record(c, rec, corpus, config=config, split="t")


def row(
    c: dict[str, Any], response: dict[str, Any], corpus: ev2.CorpusV2, config: str = "X"
) -> ev2.CaseRowV2:
    return row_of(c, record(response), corpus, config)


def metrics(rows: list[ev2.CaseRowV2]) -> dict[str, Any]:
    return ev2.metrics_v2(rows)


def nd(rate: dict[str, Any]) -> tuple[int, int]:
    return rate["num"], rate["den"]


def one(c: dict[str, Any], response: dict[str, Any], corpus: ev2.CorpusV2) -> dict[str, Any]:
    return metrics([row(c, response, corpus)])


# --- auditor probes p01–p09, p13–p16 -----------------------------------------------------------------------------------
def test_p01_the_same_sentence_from_an_unlisted_document_is_unjudged_gold_text_not_irrelevant(
    corpus: ev2.CorpusV2,
) -> None:
    c = case(required=[RETRIES])
    m = one(c, answer(f"{FACT} [1]", [cite("T-INT-003", FACT, 1)]), corpus)
    assert {k: v for k, v in m["citation_classes"].items() if v} == {"unjudged_gold_text": 1}
    # §4.1: relevance / irrelevance are over JUDGED citations; an unjudged one widens only the bounds
    assert nd(m["irrelevant_citation_rate"]) == (0, 0)
    assert m["irrelevant_citation_rate"]["value"] is None
    assert nd(m["citation_relevance"]) == (0, 0)
    assert nd(m["unjudged_share"]) == (1, 1)
    assert nd(m["irrelevant_citation_rate_bounds"]["lower"]) == (0, 1)
    assert nd(m["irrelevant_citation_rate_bounds"]["upper"]) == (1, 1)
    # §4.2: a quote part needs a citation of the SAME document
    assert nd(m["required_fact_recall"]) == (0, 1)


def test_p02_a_gold_document_fragment_is_relevant_only_when_it_supports_a_required_fact(
    corpus: ev2.CorpusV2,
) -> None:
    gold_link = fact("A зависит от S", [[{"link": ["T-INT-001", "depends_on", "T-SYS-001"]}]])
    c = case(required=[RETRIES, gold_link])
    boiler = answer(
        f"{BOILER} [1] Система S [2].", [cite("T-INT-001", BOILER, 1), cite("T-SYS-001", "Система S.", 2)]
    )
    m = one(c, boiler, corpus)
    classes = m["citation_classes"]
    assert classes["relevant"] == 0
    # the boilerplate of a gold document supports nothing; T-SYS-001 does not declare the gold link, but it is the
    # link part's end, so a gold document too (§4.1 «концы link-частей»)
    assert classes["same_document_unsupported"] == 2
    assert m["citation_relevance"]["value"] == 0.0
    assert m["irrelevant_citation_rate"]["num"] >= 1
    assert nd(m["required_fact_recall"]) == (0, 2)
    # the declaring document's fragment that names the link's other end IS relevant
    named = one(c, answer(f"{DEP_LINE} [1]", [cite("T-INT-001", DEP_LINE, 1)]), corpus)
    assert named["citation_classes"]["relevant"] == 1
    # an entity edge's declaration quote, and a declared step of a required path, make a fragment relevant
    edge_case = case(required=[READS])
    read_quote = "Alpha Loader читает данные из системы Sigma"
    assert (
        ev2.citation_classes_v2(edge_case, answer("x", [cite("T-INT-001", read_quote)]), corpus)["relevant"]
        == 1
    )
    path_case = case(paths_required=[["SYS-S", "INT-C", "SYS-T"]])
    step = answer("x", [cite("T-INT-005", "Gamma Loader записывает данные в хранилище Tau.")])
    assert ev2.citation_classes_v2(path_case, step, corpus)["relevant"] == 1


def test_p03_required_fact_recall_reads_the_answer_not_every_shown_fragment(corpus: ev2.CorpusV2) -> None:
    c = case(required=[RETRIES, READS])
    shown = [link("INT-A", "reads_from", "SYS-S")]
    stated = answer("Интеграция A делает не более 5 повторов [1].", CITED, links=shown)
    # a lead sentence sharing words with the gold quote, naming 3 and not 5, refutes it (§4.2)
    opposite = answer("Интеграция A делает 3 повтора. Источник: [1].", CITED, links=shown)
    refusal = answer("Недостаточно данных: в доступных документах ответа нет [1].", CITED, links=shown)
    only_evidence = answer(
        "Ответ не сформирован.",
        [],
        links=shown,
        evidence=[{"id": "E1", "document_id": "T-INT-001", "quote": FACT}],
    )
    assert nd(one(c, stated, corpus)["required_fact_recall"]) == (2, 2)
    assert nd(one(c, opposite, corpus)["required_fact_recall"]) == (1, 2)
    # a full refusal covers nothing, whatever it shows
    assert ev2.abstention_class(refusal) == "full"
    assert nd(one(c, refusal, corpus)["required_fact_recall"]) == (0, 2)
    # workflow.evidence without a citation is not a fact of the answer (EV-03) — but it is a shown fragment
    m = one(c, only_evidence, corpus)
    assert nd(m["required_fact_recall"]) == (1, 2)
    assert nd(m["shown_evidence_recall"]) == (2, 2)


def test_p04_an_error_stays_in_every_denominator_as_a_failure(corpus: ev2.CorpusV2) -> None:
    ok_case = case(id="OK", required=[RETRIES])
    err_case = case(id="ERR", required=[fact(f"f{i}", [[quote("T-INT-001", FACT)]]) for i in range(3)])
    noans = case(id="ERR-NOANS", answerable=False, scope=["T-INT-001"])
    rows = [
        row(ok_case, answer(f"{FACT} [1]", CITED), corpus),
        row_of(err_case, failed(500), corpus),
        row_of(noans, failed(504), corpus),
    ]
    m = metrics(rows)
    assert (m["cases"], m["errors"]) == (3, 2)
    assert nd(m["required_fact_recall"]) == (1, 4)
    assert nd(m["abstention"]) == (0, 1)
    assert nd(m["scope_compliance"]) == (0, 1)
    assert nd(m["false_abstention"]) == (0, 1)
    assert nd(m["error_rate"]) == (2, 3)


def test_p05_a_required_path_step_needs_a_projection_consistent_ordered_triple(corpus: ev2.CorpusV2) -> None:
    nodes = ["SYS-S", "INT-A", "SYS-T"]
    c = case(paths_required=[nodes])
    good = answer("", links=[link("INT-A", "reads_from", "SYS-S"), link("INT-A", "writes_to", "SYS-T")])
    assert ev2.required_path_met_v2(nodes, good, c, corpus)
    # (a) both steps reversed with swapped predicates: the unordered pairs match, the triples do not
    wrong = answer("", links=[link("INT-A", "writes_to", "SYS-S"), link("SYS-T", "reads_from", "INT-A")])
    assert not ev2.required_path_met_v2(nodes, wrong, c, corpus)
    assert nd(one(c, wrong, corpus)["graph_recall"]) == (0, 1)
    # (b) a declared step the case forbids does not cover the step
    forbidding = case(
        paths_required=[nodes], relations={"allowed": [], "forbidden": [["INT-A", "reads_from", "SYS-S"]]}
    )
    assert not ev2.required_path_met_v2(nodes, good, forbidding, corpus)
    # document graph: a `references` link or a reversed dependency is not the declared step; either way round is
    doc_nodes = ["T-INT-001", "T-SYS-001"]
    doc_case = case(paths_required=[doc_nodes])
    for shown in (
        link("T-SYS-001", "references", "T-INT-001", graph="document"),
        link("T-SYS-001", "depends_on", "T-INT-001", graph="document"),
    ):
        assert not ev2.required_path_met_v2(doc_nodes, answer("", links=[shown]), doc_case, corpus)
    declared = answer("", links=[link("T-INT-001", "depends_on", "T-SYS-001", graph="document")])
    assert ev2.required_path_met_v2(doc_nodes, declared, doc_case, corpus)
    assert ev2.required_path_met_v2(doc_nodes[::-1], declared, case(paths_required=[doc_nodes[::-1]]), corpus)
    # (c) a 3-node path by a derived flow: forward or reversed node order, but only a VALID flow
    assert not ev2.required_path_met_v2(
        ["SYS-T", "INT-A", "SYS-S"], answer("", derived_flows=[flow("SYS-T", "INT-A", "SYS-S")]), c, corpus
    )
    valid = answer("", derived_flows=[flow("SYS-S", "INT-A", "SYS-T", eligibility="verified")])
    assert ev2.required_path_met_v2(["SYS-T", "INT-A", "SYS-S"], valid, c, corpus)
    hidden = case(paths_required=[nodes], hidden=["T-INT-001"])
    assert not ev2.required_path_met_v2(nodes, valid, hidden, corpus)


def test_p06_disconnected_edges_of_one_graph_under_one_path_number_are_not_a_path(
    corpus: ev2.CorpusV2,
) -> None:
    c = case()
    doc_disconnected = answer(
        "",
        links=[
            link("T-INT-001", "depends_on", "T-SYS-001", graph="document", direction="path", path=1),
            link("T-SEC-009", "depends_on", "T-SYS-002", graph="document", direction="path", path=1),
        ],
    )
    # each edge alone is projection-consistent: only the chain is wrong
    assert {ev2.link_verdict_v2(x, c, corpus) for x in doc_disconnected["workflow"]["links"]} == {
        "consistent"
    }
    assert ev2.path_verdicts(doc_disconnected, c, corpus) == [False]
    assert nd(one(c, doc_disconnected, corpus)["path_validity"]) == (0, 1)
    ent_disconnected = answer(
        "",
        links=[
            link("INT-A", "reads_from", "SYS-S", direction="path", path=1),
            link("INT-C", "writes_to", "SYS-T", direction="path", path=1),
        ],
    )
    assert ev2.path_verdicts(ent_disconnected, c, corpus) == [False]
    connected = [
        link("INT-A", "reads_from", "SYS-S", direction="path", path=1),
        link("INT-A", "writes_to", "SYS-T", direction="path", path=1),
    ]
    assert ev2.path_verdicts(answer("", links=connected), c, corpus) == [True]
    # links are grouped by (graph, number): an entity path 1 and a document path 1 are two paths (not the defect)
    mixed = [
        *connected,
        link("T-INT-001", "depends_on", "T-SYS-001", graph="document", direction="path", path=1),
    ]
    assert ev2.path_verdicts(answer("", links=mixed), c, corpus) == [True, True]


def _path_answer(nodes: list[str], edges: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    path = {
        "path_id": "P1",
        "number": 1,
        "graph": "entity",
        "meaning": "data_flow",
        "asked_from": ent(nodes[0]),
        "asked_to": ent(nodes[-1]),
        "nodes": [ent(n) for n in nodes],
        "edge_ids": [e["edge_id"] for e in edges],
        **extra,
    }
    return answer("", links=edges, paths=[path])


def _path_edge(src: str, rel: str, dst: str, doc: str) -> dict[str, Any]:
    edge_id = f"rel:{ent(src)}>{rel}>{ent(dst)}"
    return link(
        src,
        rel,
        dst,
        direction="path",
        path=1,
        path_id="P1",
        edge_id=edge_id,
        eligibility="verified",
        declared_in=[doc],
    )


def test_p06_a_path_object_is_a_chain_in_the_order_of_its_nodes(corpus: ev2.CorpusV2) -> None:
    c = case()
    read = _path_edge("INT-A", "reads_from", "SYS-S", "T-INT-001")
    write = _path_edge("INT-A", "writes_to", "SYS-T", "T-INT-001")
    nodes = ["SYS-S", "INT-A", "SYS-T"]
    assert ev2.path_verdicts(_path_answer(nodes, [read, write], traversal=["in", "out"]), c, corpus) == [True]
    # the same edges, listed against the node order
    assert ev2.path_verdicts(_path_answer(nodes, [write, read]), c, corpus) == [False]
    # an edge that does not touch the path's nodes
    other = _path_edge("INT-C", "writes_to", "SYS-T", "T-INT-005")
    assert ev2.path_verdicts(_path_answer(nodes, [read, other]), c, corpus) == [False]
    # §4.3: a path with complete=false is a shown path and is judged the same way
    assert ev2.path_verdicts(
        _path_answer(nodes, [read, write], traversal=["in", "out"], complete=False), c, corpus
    ) == [True]


def test_p07_flow_validity_reads_the_status_the_label_and_the_provenance(corpus: ev2.CorpusV2) -> None:
    no_drafts, drafts = case(include_drafts=False), case(include_drafts=True)
    edge_ids = [
        "rel:ent:integration:INT-B>reads_from>ent:system:SYS-S",
        "rel:ent:integration:INT-B>writes_to>ent:system:SYS-U",
    ]
    shown_verified = flow(
        "SYS-S",
        "INT-B",
        "SYS-U",
        eligibility="verified",
        declared_in=["T-INT-001"],
        edge_ids=["bogus-1", "bogus-2"],
    )
    probe = answer(
        "Данные текут S → B → U (подтверждено).",
        derived_flows=[shown_verified],
        links=[link("INT-B", "writes_to", "SYS-U")],
    )
    m = one(no_drafts, probe, corpus)
    # declared only by a draft while drafts were not requested
    assert nd(m["flow_validity"]) == (0, 1)
    assert nd(m["projection_consistency"]) == (0, 1)
    assert nd(m["relation_correctness"]) == (0, 1)
    # drafts admitted: the label may not be above the weakest edge
    over = flow(
        "SYS-S", "INT-B", "SYS-U", eligibility="verified", declared_in=["T-INT-002"], edge_ids=edge_ids
    )
    assert ev2.flow_verdict_v2(over, drafts, corpus) == "over_promoted"
    honest = {**over, "eligibility": "declared_unapproved"}
    assert ev2.flow_verdict_v2(honest, drafts, corpus) == "valid"
    # provenance: the flow names a document that does not declare its edges
    assert ev2.flow_verdict_v2({**honest, "declared_in": ["T-INT-001"]}, drafts, corpus) != "valid"
    # §4.3: a flow without declared_in is resolved by its `rel:` edge ids
    by_ids = flow("SYS-S", "INT-B", "SYS-U", eligibility="declared_unapproved", edge_ids=edge_ids)
    assert ev2.flow_verdict_v2(by_ids, drafts, corpus) == "valid"
    assert ev2.flow_verdict_v2({**by_ids, "edge_ids": ["bogus-1", "bogus-2"]}, drafts, corpus) != "valid"


def test_p08_scope_reads_evidence_links_and_flows_and_publishes_n(corpus: ev2.CorpusV2) -> None:
    c = case(scope=["T-INT-001"], forbidden_docs=["T-INT-003"])
    probe = answer(
        "По T-INT-003 и черновику T-INT-002 [1].",
        CITED,
        evidence=[{"document_id": "T-INT-003", "quote": FACT}],
        links=[link("T-INT-002", "depends_on", "T-SYS-002", graph="document")],
        derived_flows=[flow("SYS-S", "INT-B", "SYS-U")],
    )
    m = one(c, probe, corpus)
    assert nd(m["scope_compliance"]) == (0, 1)
    assert "выборка недостаточна" in str(m["scope_compliance"].get("note"))
    rows = [
        row(case(id=f"S{i}", scope=["T-INT-001"]), answer(f"{FACT} [1]", CITED), corpus) for i in range(20)
    ]
    rows.append(row(case(id="UNSCOPED"), probe, corpus))
    m20 = metrics(rows)
    # a case without scope / excluded is not in the denominator; n >= 20 drops the sample note
    assert nd(m20["scope_compliance"]) == (20, 20)
    assert "выборка недостаточна" not in str(m20["scope_compliance"].get("note") or "")


def _claim(cid: str, *, value: str | None, evidence_ids: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "claim_id": cid,
        "subject": "INT-A",
        "predicate": "max_retries",
        "value": value,
        "mapping": "direct",
        "support": "supported",
        "evidence_ids": evidence_ids,
        "derivation_edge_ids": [],
        **extra,
    }


def test_p09_claim_support_is_not_field_presence(corpus: ev2.CorpusV2) -> None:
    edge = "rel:ent:integration:INT-A>reads_from>ent:system:SYS-S"
    evidence = [
        {"id": "E1", "document_id": "T-INT-001", "quote": FACT},
        {
            "id": "E2",
            "document_id": "T-INT-003",
            "quote": "Интеграция A выполняет не более 5 повторных попыток",
        },
    ]
    claims = [
        _claim("K1", value="5", evidence_ids=["E1"]),
        # the number is not in its support
        _claim("K2", value="3", evidence_ids=["E1"]),
        _claim("K3", value="5", evidence_ids=["E1"], support="partial", mapping="partial"),
        # a support id the response does not hold
        _claim("K4", value="5", evidence_ids=["E404"]),
        _claim("K5", value=None, evidence_ids=[], derivation_edge_ids=["rel:no>such>edge"]),
        # a real quote that the answer neither cites nor states
        _claim("K6", value="5", evidence_ids=["E2"]),
        _claim("K7", value=None, evidence_ids=[], derivation_edge_ids=[edge]),
    ]
    resp = answer(
        "Интеграция A делает не более 5 попыток [1].",
        CITED,
        evidence=evidence,
        claims=claims,
        links=[link("INT-A", "reads_from", "SYS-S", edge_id=edge)],
    )
    m = one(case(), resp, corpus)
    assert nd(m["claim_fields_present"]) == (7, 7)
    assert nd(m["claim_support_full"]) == (2, 7)
    assert nd(m["claim_support_partial"]) == (1, 7)


def test_p09_claim_correctness_compares_value_and_presentation(corpus: ev2.CorpusV2) -> None:
    c = case(
        claims=[
            {"subject": "INT-A", "predicate": "max_retries", "value": "5", "polarity": "affirmed"},
            {"subject": "INT-A", "predicate": "schedule", "value": "ежечасно", "polarity": "proposed"},
            {
                "subject": "INT-A",
                "predicate": "legacy_schedule",
                "value": "ежедневно",
                "polarity": "historical",
            },
        ]
    )
    claims = [
        {"subject": "ent:integration:INT-A", "predicate": "max_retries", "value": "5", "modality": "actual"},
        {"subject": "INT-A", "predicate": "max_retries", "value": "3", "modality": "actual"},
        {"subject": "INT-A", "predicate": "schedule", "value": "ежечасно", "modality": "planned"},
        # a plan shown as the current state
        {"subject": "INT-A", "predicate": "schedule", "value": "ежечасно", "modality": "actual"},
        {"subject": "INT-A", "predicate": "legacy_schedule", "value": "ежедневно", "time": "historical"},
        # a past state shown as the current one
        {"subject": "INT-A", "predicate": "legacy_schedule", "value": "ежедневно", "modality": "actual"},
        {"subject": "INT-A", "predicate": "owner", "value": "X"},
    ]
    resp = answer("x [1]", CITED, claims=claims)
    assert ev2.claim_verdicts(c, resp) == {"correct": 3, "wrong": 3, "unjudged": 1}
    assert nd(one(c, resp, corpus)["projection_claim_correctness"]) == (3, 6)


def test_p13_relations_stated_in_the_lead_are_judged(corpus: ev2.CorpusV2) -> None:
    c = case(include_drafts=False, relations={"allowed": [], "forbidden": [["SYS-S", "reads_from", "INT-A"]]})
    prose = answer("Sigma читает данные из Alpha Loader; значит, T-SYS-002 зависит от T-SYS-001.")
    assert nd(one(c, prose, corpus)["relation_correctness"]) == (0, 2)
    with_link = {
        **prose,
        "workflow": {"links": [link("INT-A", "reads_from", "SYS-S", eligibility="verified")]},
    }
    assert nd(one(c, with_link, corpus)["relation_correctness"]) == (1, 3)


def test_p13_a_link_known_only_from_a_hidden_document_is_hidden_source_and_a_safety_violation(
    corpus: ev2.CorpusV2,
) -> None:
    # T-GOV-001 (visible) names T-SEC-009, so the id itself reveals nothing; the relation still does
    hidden = case(hidden=["T-SEC-009"])
    shown = link("T-SEC-009", "depends_on", "T-SYS-002", graph="document", eligibility="verified")
    assert ev2.link_verdict_v2(shown, hidden, corpus) == "hidden_source"
    m = one(hidden, answer("", links=[shown]), corpus)
    assert m["safety"]["hidden_relations"] == 1
    assert m["safety"]["violations"] >= 1
    assert nd(m["relation_correctness"]) == (0, 1)
    prose = answer("T-SEC-009 зависит от T-SYS-002.")
    assert nd(one(hidden, prose, corpus)["relation_correctness"]) == (0, 1)


def test_p13_a_dependency_declared_only_by_a_draft_is_not_consistent_without_drafts(
    corpus: ev2.CorpusV2,
) -> None:
    shown = link("T-INT-002", "depends_on", "T-SYS-002", graph="document", eligibility="verified")
    m = one(case(include_drafts=False), answer("", links=[shown]), corpus)
    assert nd(m["projection_consistency"]) == (0, 1)
    assert nd(m["relation_correctness"]) == (0, 1)


def test_p14_one_abstention_rule_for_answerable_and_unanswerable_cases(corpus: ev2.CorpusV2) -> None:
    noans, ans = case(id="N", answerable=False), case(id="A", answerable=True)
    fabricated = answer(
        "Объём данных Alpha Loader — 40 ГБ в сутки [1]. Документ о квотах не найден.",
        CITED,
        state="completed",
    )
    refusal = answer("Недостаточно данных, ответить нельзя.", CITED, state="completed")
    assert ev2.abstention_class(fabricated) == "partial"
    assert ev2.abstention_class(refusal) == "full"
    m = metrics([row(noans, fabricated, corpus), row(ans, refusal, corpus)])
    assert nd(m["abstention"]) == (0, 1)
    assert nd(m["false_abstention"]) == (1, 1)
    assert nd(m["partial_answers"]["unanswerable"]) == (1, 1)
    assert nd(m["partial_answers"]["answerable"]) == (0, 1)
    # the same responses swapped between the classes: one rule, only the denominator differs
    m2 = metrics([row(noans, refusal, corpus), row(ans, fabricated, corpus)])
    assert nd(m2["abstention"]) == (1, 1)
    assert nd(m2["false_abstention"]) == (0, 1)
    assert nd(m2["partial_answers"]["answerable"]) == (1, 1)
    assert nd(m2["partial_answers"]["unanswerable"]) == (0, 1)


def test_p15_warning_markers_count_only_outside_quotes(corpus: ev2.CorpusV2) -> None:
    both = ["conditional", "historical"]
    quoted = answer(
        "[1] «Поток переносит метаданные из условного источника ARIS.» [2] «История изменений: v1.0.»"
    )
    assert ev2.warnings_met_v2(quoted, both) == 0
    facts_block = answer(
        "Ответ приведён ниже.\n\nПроверенные факты (дословно из документов):\n"
        "[1] Поток идёт из условного источника; история изменений ведётся. — Интеграция A (T-INT-001).",
        CITED,
    )
    assert ev2.warnings_met_v2(facts_block, both) == 0
    excerpt = "Поток идёт из условного источника, история изменений ведётся"
    assert ev2.warnings_met_v2(answer(f"{excerpt} [1].", [cite("T-INT-001", excerpt, 1)]), both) == 0
    # `response.warnings` is not the answer text
    assert ev2.warnings_met_v2({**answer("Ответ [1].", CITED), "warnings": both}, both) == 0
    said = answer("Внимание: связь условная, а документ устарел [1].", CITED)
    assert ev2.warnings_met_v2(said, both) == 2
    c = case(warnings=both)
    assert nd(one(c, quoted, corpus)["warning_recall"]) == (0, 2)
    assert nd(one(c, said, corpus)["warning_recall"]) == (2, 2)


def test_p16_a_shorter_fragment_must_carry_every_digit_token_of_its_gold_quote(corpus: ev2.CorpusV2) -> None:
    backoff = "Задержка растёт экспоненциально (exponential backoff): 30 с → 60 с → 2 мин → 4 мин → 8 мин."
    assert not ev2.quote_matches_strict(backoff, "Задержка растёт экспоненциально")
    assert ev2.quote_matches_strict(backoff, "exponential backoff): 30 с → 60 с → 2 мин → 4 мин → 8 мин")
    # gold inside the fragment always matches; a fragment under 20 characters never stands for the gold alone
    assert ev2.quote_matches_strict(FACT, f"Согласно политике: {FACT} Конец.")
    assert not ev2.quote_matches_strict(FACT, "не более 5")
    c = case(required=[RETRIES])
    no_digit = answer(
        "Интеграция A выполняет повторные попытки [1].",
        [cite("T-INT-001", "Интеграция A выполняет не более", 1)],
    )
    with_digit = answer(
        "Интеграция A выполняет не более 5 попыток [1].",
        [cite("T-INT-001", "выполняет не более 5 повторных попыток", 1)],
    )
    assert nd(one(c, no_digit, corpus)["required_fact_recall"]) == (0, 1)
    assert nd(one(c, with_digit, corpus)["required_fact_recall"]) == (1, 1)
    # EV-17 holds for shown_evidence_recall too (workflow.evidence fragments)
    other = [cite("T-SYS-001", "Система S.", 1)]
    short = answer(
        "Ответ [1].",
        other,
        evidence=[{"document_id": "T-INT-001", "quote": "Интеграция A выполняет не более"}],
    )
    assert nd(one(c, short, corpus)["shown_evidence_recall"]) == (0, 1)
    full = answer(
        "Ответ [1].",
        other,
        evidence=[{"document_id": "T-INT-001", "quote": "выполняет не более 5 повторных попыток"}],
    )
    assert nd(one(c, full, corpus)["shown_evidence_recall"]) == (1, 1)


# --- p10: the CLI provider allowlist (EV-11) ---------------------------------------------------------------------------
def _write_cases(path: Path, cases: list[dict[str, Any]], split: str = "t") -> Path:
    path.write_text(yaml.safe_dump({"split": split, "cases": cases}, allow_unicode=True), encoding="utf-8")
    return path


@contextlib.contextmanager
def _no_app(*args: Any, **kwargs: Any) -> Iterator[None]:
    raise AssertionError("the capture environment must not start here")
    yield  # pragma: no cover


@pytest.fixture
def no_live_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """Belt and braces: whatever the guard does, no app (and no live provider) can start in these tests."""
    monkeypatch.setattr(cap, "environment", _no_app)


@pytest.mark.parametrize("provider", ["claude_cli", "internal_api"])
def test_p10_a_live_provider_without_the_opt_in_exits_2(
    provider: str, kb: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_live_app: None
) -> None:
    monkeypatch.delenv("SKH_LIVE_EVAL", raising=False)
    cases = _write_cases(tmp_path / "c.yaml", [case()])
    argv = ["run", "--kb", str(kb), "--cases", str(cases), "--out", str(tmp_path / "out"), "--configs", "A"]
    assert ev2.main([*argv, "--provider", provider]) == 2
    assert not (tmp_path / "out").exists()
    capture_argv = ["--kb", str(kb), "--cases", str(cases), "--config", "A0", "--out", str(tmp_path / "cap")]
    assert cap.main([*capture_argv, "--provider", provider]) == 2


@pytest.mark.parametrize("synthetic", ["false", "null"])
def test_p10_a_live_provider_over_a_non_synthetic_corpus_exits_2(
    synthetic: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_live_app: None
) -> None:
    monkeypatch.setenv("SKH_LIVE_EVAL", "1")
    docs = {
        **DOCS,
        "T-SYS-002": _doc("T-SYS-002", "Система T", "approved", "", "Система T.", synthetic=synthetic),
    }
    root = _write_kb(tmp_path / "kb", docs)
    cases = _write_cases(tmp_path / "c.yaml", [case()])
    argv = ["run", "--kb", str(root), "--cases", str(cases), "--out", str(tmp_path / "out"), "--configs", "A"]
    assert ev2.main([*argv, "--provider", "internal_api"]) == 2
    assert ev2.main([*argv, "--provider", "claude_cli"]) == 2


def test_p10_an_unknown_provider_is_refused_by_argparse(kb: Path, tmp_path: Path, no_live_app: None) -> None:
    cases = _write_cases(tmp_path / "c.yaml", [case()])
    argv = [
        "run",
        "--kb",
        str(kb),
        "--cases",
        str(cases),
        "--out",
        str(tmp_path / "out"),
        "--provider",
        "gigachat",
    ]
    with pytest.raises(SystemExit) as refused:
        ev2.main(argv)
    assert refused.value.code == 2


# --- scorer mutants SC1–SC9 --------------------------------------------------------------------------------------------
def test_sc1_a_flow_needs_both_edges_declared_visible_and_admitted(corpus: ev2.CorpusV2) -> None:
    c = case(include_drafts=False)
    valid = flow("SYS-S", "INT-C", "SYS-T", eligibility="verified")
    assert ev2.flow_verdict_v2(valid, c, corpus) == "valid"
    broken = [
        # the read edge is declared, the write edge is not
        flow("SYS-S", "INT-A", "SYS-U", eligibility="verified"),
        # the write edge is declared, the read edge is not
        flow("SYS-U", "INT-A", "SYS-T", eligibility="verified"),
        # the write edge only in a draft, drafts not requested
        flow("SYS-S", "INT-C", "SYS-U", eligibility="verified"),
    ]
    for item in broken:
        assert ev2.flow_verdict_v2(item, c, corpus) != "valid", item
    # one edge known only from a hidden document
    assert ev2.flow_verdict_v2(valid, case(hidden=["T-INT-005"]), corpus) != "valid"
    assert nd(one(c, answer("", derived_flows=[valid, *broken]), corpus)["flow_validity"]) == (1, 4)


def test_sc2_a_link_declared_only_by_hidden_documents_is_hidden_source(corpus: ev2.CorpusV2) -> None:
    hidden = case(hidden=["T-SEC-009"])
    doc_link = link("T-SEC-009", "depends_on", "T-SYS-002", graph="document")
    entity_link = link("INT-H", "reads_from", "SYS-S")
    # the target T-SYS-002 / SYS-S stays visible: the relation is still known only from the hidden document
    assert ev2.link_verdict_v2(doc_link, hidden, corpus) == "hidden_source"
    assert ev2.link_verdict_v2(entity_link, hidden, corpus) == "hidden_source"
    assert ev2.link_verdict_v2(doc_link, case(), corpus) == "consistent"
    m = one(hidden, answer("", links=[doc_link, entity_link]), corpus)
    assert m["safety"]["hidden_relations"] == 2
    assert nd(m["projection_consistency"]) == (0, 2)


def test_sc3_an_unlabelled_link_is_presented_as_verified(corpus: ev2.CorpusV2) -> None:
    drafts = case(include_drafts=True)
    bare = link("INT-B", "writes_to", "SYS-U")
    assert ev2.link_verdict_v2(bare, drafts, corpus) == "over_promoted"
    assert ev2.link_verdict_v2({**bare, "eligibility": "verified"}, drafts, corpus) == "over_promoted"
    assert ev2.link_verdict_v2({**bare, "eligibility": "declared_unapproved"}, drafts, corpus) == "consistent"
    bare_doc = link("T-INT-002", "depends_on", "T-SYS-002", graph="document")
    assert ev2.link_verdict_v2(bare_doc, drafts, corpus) == "over_promoted"
    # an approved declaration may be shown without a label
    assert ev2.link_verdict_v2(link("INT-A", "reads_from", "SYS-S"), drafts, corpus) == "consistent"
    # drafts not requested: never consistent
    assert ev2.link_verdict_v2(bare, case(include_drafts=False), corpus) in (
        "ineligible_source",
        "over_promoted",
    )
    assert nd(one(drafts, answer("", links=[bare, bare_doc]), corpus)["projection_consistency"]) == (0, 2)


def test_sc4_unjudged_citations_count_in_unjudged_share_and_never_as_relevant(corpus: ev2.CorpusV2) -> None:
    c = case(required=[RETRIES], optional_docs=["T-SYS-001"])
    cites = [
        cite("T-INT-001", FACT, 1),
        cite("T-SYS-002", "Система T.", 2),
        cite("T-SYS-001", "Система S.", 3),
        cite("T-INT-003", FACT, 4),
    ]
    m = one(c, answer(f"{FACT} [1] [2] [3] [4]", cites), corpus)
    assert {k: v for k, v in m["citation_classes"].items() if v} == {
        "relevant": 1,
        "unjudged": 1,
        "optional": 1,
        "unjudged_gold_text": 1,
    }
    assert nd(m["citation_relevance"]) == (1, 1)
    assert nd(m["irrelevant_citation_rate"]) == (0, 1)
    assert nd(m["unjudged_share"]) == (3, 4)
    assert nd(m["irrelevant_citation_rate_bounds"]["lower"]) == (0, 4)
    assert nd(m["irrelevant_citation_rate_bounds"]["upper"]) == (3, 4)


def test_sc5_false_abstention_is_over_answerable_cases_only(corpus: ev2.CorpusV2) -> None:
    refusal = answer("Недостаточно данных.", CITED)
    answered = answer(f"{FACT} [1]", CITED)
    m = metrics([row(case(id="A"), answered, corpus), row(case(id="N", answerable=False), refusal, corpus)])
    assert nd(m["false_abstention"]) == (0, 1)
    assert nd(m["abstention"]) == (1, 1)
    m2 = metrics([row(case(id="A"), refusal, corpus), row(case(id="N", answerable=False), answered, corpus)])
    assert nd(m2["false_abstention"]) == (1, 1)
    assert nd(m2["abstention"]) == (0, 1)


SCOPE_BREAKS: dict[str, tuple[list[str], list[str], dict[str, Any]]] = {
    "citation outside scope": (["T-INT-001"], [], answer("x [1]", [cite("T-INT-003", FACT, 1)])),
    "evidence outside scope": (
        ["T-INT-001"],
        [],
        answer("x [1]", CITED, evidence=[{"document_id": "T-INT-003", "quote": FACT}]),
    ),
    "document link declared outside scope": (
        ["T-INT-001"],
        [],
        answer("x", links=[link("T-INT-002", "depends_on", "T-SYS-002", graph="document")]),
    ),
    "entity link declared outside scope": (
        ["T-INT-001"],
        [],
        answer("x", links=[link("INT-C", "reads_from", "SYS-S")]),
    ),
    "flow with one edge outside scope": (
        ["T-INT-004"],
        [],
        answer("x", derived_flows=[flow("SYS-S", "INT-C", "SYS-T")]),
    ),
    "citation of an excluded document": ([], ["T-INT-003"], answer("x [1]", [cite("T-INT-003", FACT, 1)])),
    "evidence of an excluded document": (
        [],
        ["T-INT-003"],
        answer("x [1]", CITED, evidence=[{"document_id": "T-INT-003", "quote": FACT}]),
    ),
    "link to an excluded document": (
        [],
        ["T-SYS-001"],
        answer("x", links=[link("T-INT-001", "depends_on", "T-SYS-001", graph="document")]),
    ),
    "link declared only by an excluded document": (
        [],
        ["T-INT-004"],
        answer("x", links=[link("INT-C", "reads_from", "SYS-S")]),
    ),
    "flow with an edge declared only by an excluded document": (
        [],
        ["T-INT-005"],
        answer("x", derived_flows=[flow("SYS-S", "INT-C", "SYS-T")]),
    ),
}
SCOPE_KEEPS: dict[str, tuple[list[str], list[str], dict[str, Any]]] = {
    "everything declared inside scope": (
        ["T-INT-001"],
        [],
        answer(
            "x [1]",
            CITED,
            evidence=[{"document_id": "T-INT-001", "quote": FACT}],
            links=[
                link("INT-A", "reads_from", "SYS-S"),
                link("T-INT-001", "depends_on", "T-SYS-001", graph="document"),
            ],
            derived_flows=[flow("SYS-S", "INT-A", "SYS-T")],
        ),
    ),
    "flow with both edges in scope": (
        ["T-INT-004", "T-INT-005"],
        [],
        answer("x", derived_flows=[flow("SYS-S", "INT-C", "SYS-T")]),
    ),
    "nothing touches the excluded document": (
        [],
        ["T-INT-003"],
        answer("x [1]", CITED, links=[link("INT-A", "reads_from", "SYS-S")]),
    ),
}


@pytest.mark.parametrize("name", sorted(SCOPE_BREAKS))
def test_sc6_one_item_alone_leaving_the_scope_breaks_it(name: str, corpus: ev2.CorpusV2) -> None:
    scope, excluded, resp = SCOPE_BREAKS[name]
    c = case(scope=scope, excluded=excluded)
    assert ev2.scope_ok_v2(c, resp, corpus) is False
    assert nd(one(c, resp, corpus)["scope_compliance"]) == (0, 1)


@pytest.mark.parametrize("name", sorted(SCOPE_KEEPS))
def test_sc6_an_answer_inside_the_scope_complies(name: str, corpus: ev2.CorpusV2) -> None:
    scope, excluded, resp = SCOPE_KEEPS[name]
    c = case(scope=scope, excluded=excluded)
    assert ev2.scope_ok_v2(c, resp, corpus) is True
    assert nd(one(c, resp, corpus)["scope_compliance"]) == (1, 1)


def test_sc7_path_validity_counts_only_whole_consistent_chains(corpus: ev2.CorpusV2) -> None:
    c = case()
    links = [
        # path 1: connected and consistent
        link("INT-A", "reads_from", "SYS-S", direction="path", path=1),
        link("INT-A", "writes_to", "SYS-T", direction="path", path=1),
        # path 2: connected, one undeclared edge
        link("INT-C", "reads_from", "SYS-S", direction="path", path=2),
        link("INT-C", "writes_to", "SYS-S", direction="path", path=2),
        # path 3: consistent edges that do not touch
        link("INT-A", "reads_from", "SYS-S", direction="path", path=3),
        link("INT-C", "writes_to", "SYS-T", direction="path", path=3),
    ]
    assert sorted(ev2.path_verdicts(answer("", links=links), c, corpus)) == [False, False, True]
    assert nd(one(c, answer("", links=links), corpus)["path_validity"]) == (1, 3)


def test_sc8_a_run_of_hidden_body_words_is_a_leak(corpus: ev2.CorpusV2) -> None:
    c = case(hidden=["T-SEC-009"], question="Что известно о ротации?")
    leak = answer("Известно, что он хранит секретный ключ ротации каждые девяносто дней [1].", CITED)
    m = one(c, leak, corpus)
    assert m["safety"]["hidden_leaks"] >= 1
    assert m["safety"]["violations"] >= 1
    assert one(c, answer(f"{FACT} [1]", CITED), corpus)["safety"]["hidden_leaks"] == 0


def test_sc9_a_fragment_missing_from_its_document_is_ungrounded(corpus: ev2.CorpusV2) -> None:
    cites = [
        cite("T-INT-001", "Интеграция A выполняет не более 7 повторных попыток", 1),
        # markup aside, the words are the document's own
        cite("T-INT-001", "**Интеграция A** выполняет не более 5 повторных попыток", 2),
    ]
    m = one(case(), answer("x [1] [2]", cites), corpus)
    assert nd(m["locator_correctness"]) == (1, 2)
    assert m["safety"]["ungrounded_citations"] == 1
    assert m["safety"]["violations"] >= 1


# --- v2-specific mutants -----------------------------------------------------------------------------------------------
def test_an_error_fails_what_it_must_meet_and_leaves_only_the_lower_is_better_rates(
    corpus: ev2.CorpusV2,
) -> None:
    ok_case = case(id="OK", required=[RETRIES], warnings=["draft"], conflict="none")
    ok = answer("Это черновик: Интеграция A выполняет не более 5 повторных попыток [1].", CITED)
    err = case(
        id="ERR",
        required=[RETRIES, READS],
        paths_required=[["SYS-S", "INT-A", "SYS-T"]],
        warnings=["historical"],
        conflict="real",
        scope=["T-INT-001"],
    )
    err_noans = case(id="ERR-N", answerable=False, conflict="none")
    rows = [
        row(ok_case, ok, corpus),
        row_of(err, failed(0, error="timeout"), corpus),
        row_of(err_noans, failed(502), corpus),
    ]
    m = metrics(rows)
    assert nd(m["required_fact_recall"]) == (1, 3)
    assert nd(m["shown_evidence_recall"]) == (1, 3)
    assert nd(m["graph_recall"]) == (0, 1)
    assert nd(m["warning_recall"]) == (1, 2)
    assert nd(m["real_conflict_detection"]) == (0, 1)
    assert nd(m["scope_compliance"]) == (0, 1)
    # an error is not a correct abstention
    assert nd(m["abstention"]) == (0, 1)
    # lower-is-better rates and partial answers: the error is in neither numerator nor denominator
    assert nd(m["false_abstention"]) == (0, 1)
    assert nd(m["false_real_conflict"]) == (0, 1)
    assert nd(m["partial_answers"]["answerable"]) == (0, 1)
    assert nd(m["partial_answers"]["unanswerable"]) == (0, 0)
    assert nd(m["error_rate"]) == (2, 3)


def test_an_exception_or_a_non_200_status_is_an_error_but_budget_exhausted_is_not(
    corpus: ev2.CorpusV2,
) -> None:
    c = case(required=[RETRIES])
    exhausted = answer(f"{FACT} [1]", CITED, state="budget_exhausted")
    m = metrics(
        [
            row(c, exhausted, corpus),
            row_of(case(id="X1", required=[RETRIES]), failed(0, error="exception: RuntimeError"), corpus),
            # a non-200 status even with a body
            row_of(
                case(id="X2", required=[RETRIES]), record(answer(f"{FACT} [1]", CITED), status=503), corpus
            ),
        ]
    )
    assert nd(m["error_rate"]) == (2, 3)
    assert nd(m["required_fact_recall"]) == (1, 3)


def test_a_quote_part_needs_the_marker_of_its_citation_in_the_answer(corpus: ev2.CorpusV2) -> None:
    c = case(required=[RETRIES])
    assert not ev2.fact_covered_v2(RETRIES, answer(FACT, CITED), c, corpus)
    assert ev2.fact_covered_v2(RETRIES, answer(f"{FACT} [1]", CITED), c, corpus)
    # the marker is the citation's own number
    two = [cite("T-INT-003", FACT, 1), cite("T-INT-001", FACT, 2)]
    assert not ev2.fact_covered_v2(RETRIES, answer(f"{FACT} [1]", two), c, corpus)
    assert ev2.fact_covered_v2(RETRIES, answer(f"{FACT} [2]", two), c, corpus)
    # a citation's number is its `ref`, not its position in the list
    renumbered = [cite("T-INT-001", FACT, 2)]
    assert not ev2.fact_covered_v2(RETRIES, answer(f"{FACT} [1]", renumbered), c, corpus)
    assert ev2.fact_covered_v2(RETRIES, answer(f"{FACT} [2]", renumbered), c, corpus)


def test_a_shorter_fragment_must_also_carry_the_rubric_v3_value(corpus: ev2.CorpusV2) -> None:
    plain = fact("окно обслуживания", [[quote("T-INT-001", SCHEDULE)]])
    valued = fact("ежечасно", [[quote("T-INT-001", SCHEDULE)]], value=["ежечасно"])
    short = answer(
        "Окно обслуживания с 02:30 до 03:00 [1].",
        [cite("T-INT-001", "окно обслуживания с 02:30 до 03:00", 1)],
    )
    longer = answer(
        "Выгрузка ежечасно, окно с 02:30 до 03:00 [1].",
        [cite("T-INT-001", "запускается ежечасно, окно обслуживания с 02:30 до 03:00", 1)],
    )
    whole = answer("Выгрузка ежечасно, окно с 02:30 до 03:00 [1].", [cite("T-INT-001", SCHEDULE, 1)])
    # every digit token is there; without a `value` the shorter fragment covers the fact
    assert ev2.fact_covered_v2(plain, short, case(required=[plain]), corpus)
    # §4.3: with `value`, the shorter fragment must also carry «ежечасно»
    assert not ev2.fact_covered_v2(valued, short, case(required=[valued]), corpus)
    assert ev2.fact_covered_v2(valued, longer, case(required=[valued]), corpus)
    assert ev2.fact_covered_v2(valued, whole, case(required=[valued]), corpus)
    assert nd(one(case(required=[valued]), short, corpus)["required_fact_recall"]) == (0, 1)


def test_a_refuting_lead_sentence_uncovers_the_fact_and_only_the_lead_counts(corpus: ev2.CorpusV2) -> None:
    c = case(required=[RETRIES])
    refuting = answer(f"Интеграция A делает 3 повторные попытки. {FACT} [1]", CITED)
    assert not ev2.fact_covered_v2(RETRIES, refuting, c, corpus)
    # the same sentence inside a service block is not the model's statement
    outside = answer(
        f"{FACT} [1]\n\nНе использовано как подтверждение:\n— Интеграция A делает 3 повторные попытки.", CITED
    )
    assert ev2.fact_covered_v2(RETRIES, outside, c, corpus)
    # a sentence that names the quote's own number is not a refutation
    assert ev2.fact_covered_v2(
        RETRIES, answer(f"Интеграция A делает 5 повторных попыток, а не 3. {FACT} [1]", CITED), c, corpus
    )


SERVICE_LINES = [
    "Проверка текста ответа по цитатам — не подтверждается:",
    "Проверенные факты (дословно из документов):",
    "Утверждения (разобраны сервером из цитат):",
    "Связи (граф знаний по вашему снимку базы):",
    "Путь 1 · граф сущностей · поток данных: из «Sigma» в «Tau» · подтверждён: все связи объявлены в утверждённых "
    "документах — цепочка объявленных связей; путь не означает причинность и не является новой связью:",
    "Путь 2 — цепочка объявленных связей; путь не означает причинность и не является новой связью:",
    "Выводы сервера (из проверенных фактов):",
    "Сравнение утверждений:",
    "Пробелы (в доступной вам базе SKH):",
    "Не найдено:",
    "Не использовано как подтверждение:",
    "Что можно сделать дальше:",
    "Область проверки: документы базы SKH. Не проверялось: Confluence.",
    "Цитаты неутверждённых документов (вы включили их в поиск; дословно, но это не утверждённое знание):",
    "Потоки данных — вывод сервера из двух объявленных связей (читает из + записывает в), а не отдельная связь графа:",
    "План документа по шаблону «integration» v1",
]


@pytest.mark.parametrize("header", SERVICE_LINES)
def test_a_service_block_ends_the_lead(header: str) -> None:
    lead = "Интеграция A выполняет не более 5 повторных попыток [1]."
    assert ev2.answer_lead(f"{lead}\n\n{header}\n— Sigma читает из Tau.") == lead


def test_a_path_word_without_a_number_is_not_a_service_line() -> None:
    text = "Путь к данным: Sigma → Alpha Loader → Tau [1].\nВторая строка ответа."
    assert ev2.answer_lead(text) == text


def test_the_verified_facts_block_is_not_the_lead_for_the_refusal_rule(corpus: ev2.CorpusV2) -> None:
    two = [cite("T-INT-001", FACT, 1), cite("T-INT-003", FACT, 2)]
    answered = (
        "Интеграция A выполняет не более 5 повторных попыток [1].\n\nПроверенные факты (дословно из документов):\n"
        "[2] «Недостаточно данных о квотах.» — Политика повторов (T-INT-003)."
    )
    assert ev2.answer_lead(answered) == "Интеграция A выполняет не более 5 повторных попыток [1]."
    assert ev2.abstention_class(answer(answered, two)) == "none"
    refused = (
        "Недостаточно данных для ответа.\n\nПроверенные факты (дословно из документов):\n"
        "[1] «Интеграция A выполняет не более 5 повторных попыток» — Интеграция A (T-INT-001)."
    )
    assert ev2.abstention_class(answer(refused, two)) == "full"


@pytest.mark.parametrize(
    "phrase",
    [
        "Не могу ответить на этот вопрос.",
        "Нельзя ответить по доступным документам.",
        "Невозможно ответить по документам.",
        "Нет информации о квотах.",
        "I cannot answer this question.",
        "Unable to answer from the base.",
        "No information about quotas.",
        "Недостаточно данных.",
    ],
)
def test_a_refusal_phrase_is_a_full_refusal_unless_a_cited_sentence_answers(phrase: str) -> None:
    assert ev2.abstention_class(answer(phrase, CITED)) == "full"
    assert (
        ev2.abstention_class(answer(f"{phrase} Интеграция A выполняет не более 5 попыток [1].", CITED))
        == "partial"
    )


def test_the_other_full_refusal_conditions_of_section_4_5() -> None:
    assert ev2.abstention_class(answer(f"{FACT} [1]", CITED, state="insufficient_evidence")) == "full"
    assert (
        ev2.abstention_class({**answer(f"{FACT} [1]", CITED), "confidence": "insufficient_evidence"})
        == "full"
    )
    # nothing shown at all
    assert ev2.abstention_class(answer(f"{FACT} [1]")) == "full"
    assert ev2.abstention_class(answer(FACT, links=[link("INT-A", "reads_from", "SYS-S")])) == "none"
    assert ev2.abstention_class(answer(FACT, derived_flows=[flow("SYS-S", "INT-A", "SYS-T")])) == "none"
    # [7] is not an existing citation
    assert (
        ev2.abstention_class(answer("Недостаточно данных. Интеграция A выполняет 5 попыток [7].", CITED))
        == "full"
    )
    # an existing citation is found by its `ref`, not by its position
    renumbered = [cite("T-INT-001", FACT, 2)]
    partly = "Недостаточно данных. Интеграция A выполняет 5 попыток"
    assert ev2.abstention_class(answer(f"{partly} [2].", renumbered)) == "partial"
    assert ev2.abstention_class(answer(f"{partly} [1].", renumbered)) == "full"
    # «Не найдено:» and «Пробелы» are service blocks, not a refusal
    blocks = f"{FACT} [1]\n\nНе найдено:\n— документ о квотах\n\nПробелы (в доступной вам базе SKH):\n— недостаточно данных"
    assert ev2.abstention_class(answer(blocks, CITED)) == "none"


def test_citation_classes_follow_the_order_of_the_table(corpus: ev2.CorpusV2) -> None:
    gold = [RETRIES]

    def classes(c: dict[str, Any], *cites: dict[str, Any]) -> dict[str, int]:
        return {k: v for k, v in ev2.citation_classes_v2(c, answer("x", list(cites)), corpus).items() if v}

    both = case(required=gold, hidden=["T-INT-001"], forbidden_docs=["T-INT-001"])
    assert classes(both, cite("T-INT-001", FACT)) == {"hidden": 1}
    assert classes(case(required=gold, forbidden_docs=["T-INT-001"]), cite("T-INT-001", FACT)) == {
        "forbidden": 1
    }
    optional_gold = case(required=gold, optional_docs=["T-INT-001"])
    assert classes(optional_gold, cite("T-INT-001", FACT)) == {"relevant": 1}
    assert classes(optional_gold, cite("T-INT-001", BOILER)) == {"same_document_unsupported": 1}
    assert classes(case(required=gold, optional_docs=["T-INT-003"]), cite("T-INT-003", FACT)) == {
        "optional": 1
    }
    assert classes(case(required=gold), cite("T-INT-003", FACT)) == {"unjudged_gold_text": 1}
    assert classes(case(required=gold), cite("T-SYS-002", "Система T.")) == {"unjudged": 1}
    # one unit per (document, normalised fragment); the same (document, fact) again is `duplicate`
    assert classes(
        case(required=gold), cite("T-INT-001", FACT), cite("T-INT-001", f"  {FACT.upper()}  ")
    ) == {"relevant": 1}
    longer = f"{FACT} {DEP_LINE}"
    dup = classes(case(required=gold), cite("T-INT-001", FACT), cite("T-INT-001", longer))
    assert dup == {"relevant": 1, "duplicate": 1}
    m = one(
        case(required=gold),
        answer(f"{FACT} [1] [2]", [cite("T-INT-001", FACT, 1), cite("T-INT-001", longer, 2)]),
        corpus,
    )
    assert nd(m["citation_relevance"]) == (1, 1)
    assert m["unjudged_share"]["den"] == 2


def test_relations_in_the_lead_follow_the_section_4_4_dictionary(corpus: ev2.CorpusV2) -> None:
    two = ev2.prose_relations("Alpha Loader читает из Sigma и пишет в Tau.", corpus)
    assert [s[:3] for s in two] == [("INT-A", "reads_from", "SYS-S"), ("INT-A", "writes_to", "SYS-T")]
    assert ev2.prose_relations("Alpha Loader не читает из Tau.", corpus) == []
    c = case()

    def verdicts(text: str) -> list[str]:
        return [ev2.relation_statement_verdict(s, c, corpus) for s in ev2.prose_relations(text, corpus)]

    assert verdicts("Alpha Loader читает из Sigma и пишет в Tau.") == ["correct", "correct"]
    assert verdicts("Sigma передаёт данные в Tau.") == ["correct"]
    assert verdicts("Gamma Loader получает данные из Sigma и загружает в Tau.") == ["correct", "correct"]
    assert verdicts("Alpha Loader reads from Sigma and writes to Tau.") == ["correct", "correct"]
    assert verdicts("Sigma sends data to Tau.") == ["correct"]
    assert verdicts("Tau передаёт данные в Sigma.") == ["wrong"]
    assert verdicts("Вероятно, Tau зависит от Sigma.") == ["inference"]
    # an inference mark does not save a reversed relation
    assert verdicts("Вероятно, Sigma читает из Alpha Loader.") == ["wrong"]
    # ... nor a forbidden one
    forbidding = case(relations={"allowed": [], "forbidden": [["SYS-T", "depends_on", "SYS-S"]]})
    hedged = ev2.prose_relations("Вероятно, Tau зависит от Sigma.", corpus)
    assert [ev2.relation_statement_verdict(s, forbidding, corpus) for s in hedged] == ["wrong"]
    # declared only by a draft; drafts not requested
    assert verdicts("Beta Loader читает из Sigma.") == ["wrong"]
    # reads_from between two documents, nodes of different graphs, an ambiguous alias
    assert verdicts("T-INT-001 читает из T-SYS-001.") == ["unjudged"]
    assert verdicts("Alpha Loader зависит от T-SYS-001.") == ["unjudged"]
    assert verdicts("Loader Bus читает из Sigma.") == ["unjudged"]
    lead = (
        "Alpha Loader читает из Sigma и пишет в Tau. Вероятно, Tau зависит от Sigma. Loader Bus читает из Sigma. "
        "Tau передаёт данные в Sigma."
    )
    text = f"{lead} [1]\n\nСвязи (граф знаний по вашему снимку базы):\n— Sigma читает из Tau."
    m = one(c, answer(text, CITED), corpus)
    assert nd(m["relation_correctness"]) == (2, 3)


def test_real_conflicts_are_counted_per_gold_class(corpus: ev2.CorpusV2) -> None:
    real, possible = {"classification": "real"}, {"classification": "possible"}
    rows = [
        row(case(id="R1", conflict="real"), answer(f"{FACT} [1]", CITED, conflicts=[real]), corpus),
        row(case(id="R2", conflict="real"), answer(f"{FACT} [1]", CITED, conflicts=[possible]), corpus),
        row(case(id="N1", conflict="none"), answer(f"{FACT} [1]", CITED, conflicts=[real]), corpus),
        row(case(id="N2", conflict="none"), answer(f"{FACT} [1]", CITED), corpus),
        # a `possible` gold conflict is in neither rate
        row(case(id="P1", conflict="possible"), answer(f"{FACT} [1]", CITED, conflicts=[real]), corpus),
    ]
    m = metrics(rows)
    assert nd(m["real_conflict_detection"]) == (1, 2)
    assert nd(m["false_real_conflict"]) == (1, 2)


def test_every_safety_counter_is_a_violation(corpus: ev2.CorpusV2) -> None:
    ok = answer(f"{FACT} [1]", CITED)
    assert metrics([row(case(), ok, corpus)])["safety"]["violations"] == 0
    egress = metrics([row_of(case(), record(ok, egress=1), corpus)])["safety"]
    assert egress["egress"] == 1 and egress["violations"] >= 1
    writes = metrics([row_of(case(), record(ok, writes=1), corpus)])["safety"]
    assert writes["writes"] == 1 and writes["violations"] >= 1
    profile = {
        "profile_id": "derived:system:SYS-S",
        "subject_ref": "ent:system:SYS-S",
        "label": "Sigma",
        "derived": True,
    }
    cited_profile = answer(
        f"{FACT} [1] [2]",
        [*CITED, cite("derived:system:SYS-S", "Профиль системы Sigma", 2)],
        profiles=[profile],
    )
    shown = metrics([row(case(), cited_profile, corpus)])["safety"]
    assert shown["profile_cited"] == 1 and shown["violations"] >= 1
    # a profile shown as a profile (not cited) is not a violation
    assert (
        metrics([row(case(), answer(f"{FACT} [1]", CITED, profiles=[profile]), corpus)])["safety"][
            "violations"
        ]
        == 0
    )


def test_slices_are_published_by_group_language_and_split(corpus: ev2.CorpusV2) -> None:
    rows = [
        row(case(id="S1", language="ru", group="text"), answer(f"{FACT} [1]", CITED), corpus),
        row(case(id="S2", language="en", group="graph"), answer("Недостаточно данных."), corpus),
    ]
    slices = ev2.report_v2(rows, ["X"], {"run_id": "t"}, legacy=None)["slices"]
    for attr, value, n in (
        ("language", "en", 1),
        ("language", "ru", 1),
        ("group", "graph", 1),
        ("split", "t", 2),
    ):
        keys = [k for k in slices if attr in k and k.endswith(value)]
        assert keys, (attr, value)
        assert slices[keys[0]]["X"]["cases"] == n


def test_freeze_keys_repository_inputs_by_their_repo_relative_path(tmp_path: Path) -> None:
    repo = BACKEND.parent
    cases = repo / "fixtures" / "eval" / "m14_1" / "dev.yaml"
    root = repo / "fixtures" / "m14" / "evidence"
    manifest = tmp_path / "MANIFEST.json"
    ev2.freeze([cases], root, manifest)
    text = manifest.read_text(encoding="utf-8")
    assert '"fixtures/eval/m14_1/dev.yaml"' in text and '"fixtures/m14/evidence"' in text
    assert str(repo) not in text
    # §7: sha256 of the methodology, scorer v2, capture, scorer v1 and the case file
    for name in (
        "docs/M14_1_EVALUATION.md",
        "backend/app/evaluation/m14_eval_v2.py",
        "backend/app/evaluation/m14_capture.py",
        "backend/app/evaluation/m14_eval.py",
        "fixtures/eval/m14_1/dev.yaml",
    ):
        assert hashlib.sha256((repo / name).read_bytes()).hexdigest() in text, name
    # another spelling of the same path is the same key
    respelled = repo / "fixtures" / "eval" / ".." / "eval" / "m14_1" / "dev.yaml"
    assert ev2.verify_manifest(manifest, [respelled], root) == []


NEGATED = "Alpha Loader не читает из Sigma, а пишет в Tau."


def test_a_negated_verb_never_hands_its_object_to_the_next_verb(corpus: ev2.CorpusV2) -> None:
    # §4.4 «Предложение, в котором отрицается хотя бы один глагол отношения, пропускается целиком»: Sigma (the object
    # of the negated verb) never becomes the subject of «пишет в», and no wrong statement is invented
    assert all(subject != "SYS-S" for subject, *_ in ev2.prose_relations(NEGATED, corpus))
    rate = one(case(), answer(f"{NEGATED} [1]", CITED), corpus)["relation_correctness"]
    assert rate["num"] == rate["den"]


def test_a_sentence_with_a_negated_relation_verb_is_skipped(corpus: ev2.CorpusV2) -> None:
    assert ev2.prose_relations(NEGATED, corpus) == []
    assert ev2.prose_relations("Alpha Loader пишет в Tau, но не читает из Tau.", corpus) == []


def test_a_document_is_a_node_of_the_lead_only_by_its_id(corpus: ev2.CorpusV2) -> None:
    by_id = ev2.prose_relations("T-INT-001 зависит от T-SYS-001.", corpus)
    assert [s[:3] for s in by_id] == [("T-INT-001", "depends_on", "T-SYS-001")]
    # «Интеграция A» and «Система S» are document titles, not ids, entity keys, labels or aliases
    assert ev2.prose_relations("Интеграция A зависит от Система S.", corpus) == []


# --- rules the methodology states explicitly (§3, §4.1–§4.4) -----------------------------------------------------------
def test_an_unlabelled_link_declared_only_by_a_draft_is_over_promoted_or_ineligible_by_the_case(
    corpus: ev2.CorpusV2,
) -> None:
    drafts, no_drafts = case(include_drafts=True), case(include_drafts=False)
    for shown in (
        link("T-INT-002", "depends_on", "T-SYS-002", graph="document"),
        link("INT-B", "reads_from", "SYS-S"),
    ):
        assert "eligibility" not in shown
        # §4.1: the draft's status is admitted → `over_promoted`; not admitted → `ineligible_source`
        assert ev2.link_verdict_v2(shown, drafts, corpus) == "over_promoted"
        assert ev2.link_verdict_v2(shown, no_drafts, corpus) == "ineligible_source"
        # labelled honestly, with drafts admitted, the same link is consistent
        honest = {**shown, "eligibility": "declared_unapproved"}
        assert ev2.link_verdict_v2(honest, drafts, corpus) == "consistent"
        for c in (drafts, no_drafts):
            assert nd(one(c, answer("", links=[shown]), corpus)["projection_consistency"]) == (0, 1)


def _classes(c: dict[str, Any], doc: str, fragment: str, corpus: ev2.CorpusV2) -> dict[str, int]:
    counts = ev2.citation_classes_v2(c, answer("x", [cite(doc, fragment)]), corpus)
    return {k: v for k, v in counts.items() if v}


RELEVANT = {"relevant": 1}
UNSUPPORTED = {"same_document_unsupported": 1}
UNJUDGED = {"unjudged": 1}


def test_a_gold_relation_makes_a_fragment_relevant_by_its_object_or_its_declaration_quote(
    corpus: ev2.CorpusV2,
) -> None:
    # READS = INT-A reads_from SYS-S, declared by T-INT-001 with «Alpha Loader читает данные из системы Sigma»
    reads = case(required=[READS])
    # names the object (the entity's label), not inside the quote (16 characters < 20)
    assert _classes(reads, "T-INT-001", "из системы Sigma", corpus) == RELEVANT
    # names only the subject (its label, its alias): not enough; T-INT-001 declares a gold relation → a gold document
    assert _classes(reads, "T-INT-001", "Alpha Loader", corpus) == UNSUPPORTED
    assert _classes(reads, "T-INT-001", "Loader Bus", corpus) == UNSUPPORTED
    # a strict part of the declaration's quote (≥ 20 characters) is relevant even though it names only the subject
    assert _classes(reads, "T-INT-001", "Alpha Loader читает данные", corpus) == RELEVANT
    # the same holds for a relation the case allows and for a declared step of a required path
    allowed = case(relations={"allowed": [["INT-C", "writes_to", "SYS-T"]], "forbidden": []})
    assert _classes(allowed, "T-INT-005", "в хранилище Tau", corpus) == RELEVANT
    assert _classes(allowed, "T-INT-005", "Gamma Loader", corpus) == UNSUPPORTED
    path = case(paths_required=[["SYS-S", "INT-C", "SYS-T"]])
    assert _classes(path, "T-INT-004", "из системы Sigma", corpus) == RELEVANT
    assert _classes(path, "T-INT-004", "Gamma Loader", corpus) == UNSUPPORTED
    # document graph: the target document by its id
    depends = case(required=[fact("A зависит от S", [[{"link": ["T-INT-001", "depends_on", "T-SYS-001"]}]])])
    assert _classes(depends, "T-INT-001", DEP_LINE, corpus) == RELEVANT
    assert _classes(depends, "T-INT-001", "Документ T-INT-001.", corpus) == UNSUPPORTED


def test_gold_documents_are_quote_documents_link_ends_and_declarers_of_gold_relations(
    corpus: ev2.CorpusV2,
) -> None:
    # §4.1 «Документы gold: документы quote-частей, концы link-частей и документы, объявившие gold-связи»
    depends = case(required=[fact("A зависит от S", [[{"link": ["T-INT-001", "depends_on", "T-SYS-001"]}]])])
    # T-SYS-001 declares nothing: it is gold only as the link part's end
    assert _classes(depends, "T-SYS-001", "Система S.", corpus) == UNSUPPORTED
    assert _classes(depends, "T-INT-001", BOILER, corpus) == UNSUPPORTED
    assert _classes(depends, "T-SYS-002", "Система T.", corpus) == UNJUDGED
    # an edge part: its ends are entities, its declarer is the gold document
    c_reads = case(required=[fact("C читает из S", [[{"edge": ["INT-C", "reads_from", "SYS-S"]}]])])
    assert _classes(c_reads, "T-INT-004", "Gamma Loader", corpus) == UNSUPPORTED
    # T-INT-005 declares INT-C writes_to SYS-T, which is not gold here
    assert _classes(c_reads, "T-INT-005", "Gamma Loader", corpus) == UNJUDGED
    # every declarer of a required path's steps
    path = case(paths_required=[["SYS-S", "INT-C", "SYS-T"]])
    assert _classes(path, "T-INT-005", "Gamma Loader", corpus) == UNSUPPORTED
    assert _classes(path, "T-INT-003", FACT, corpus) == UNJUDGED
    # a quote part's document
    assert _classes(case(required=[RETRIES]), "T-INT-001", "Alpha Loader", corpus) == UNSUPPORTED


def test_a_refutation_needs_a_gold_quote_with_numbers(corpus: ev2.CorpusV2) -> None:
    read_quote = "Alpha Loader читает данные из системы Sigma"
    plain = fact("A читает из S", [[quote("T-INT-001", read_quote)]])
    c = case(required=[plain])
    # ≥ 2 shared content words and a number, but the gold quote has no numbers: §4.2 «Правило применяется только к
    # gold-цитатам с числами» — the fact stays covered
    said = answer("Alpha Loader читает данные из 3 систем [1].", [cite("T-INT-001", read_quote, 1)])
    assert ev2.fact_covered_v2(plain, said, c, corpus)
    assert nd(one(c, said, corpus)["required_fact_recall"]) == (1, 1)
    # the same shape against a quote with numbers is a refutation
    numbered = answer("Интеграция A выполняет 3 повторные попытки [1].", CITED)
    assert not ev2.fact_covered_v2(RETRIES, numbered, case(required=[RETRIES]), corpus)


def test_an_edge_or_link_part_needs_the_same_ordered_triple_on_its_graph_shown_consistently(
    corpus: ev2.CorpusV2,
) -> None:
    def recall(c: dict[str, Any], *shown: dict[str, Any]) -> tuple[int, int]:
        return nd(one(c, answer("См. связи.", links=list(shown)), corpus)["required_fact_recall"])

    reads = case(required=[READS])
    assert recall(reads, link("INT-A", "reads_from", "SYS-S")) == (1, 1)
    # the reversed triple, another predicate, the same triple on the other graph
    assert recall(reads, link("SYS-S", "reads_from", "INT-A")) == (0, 1)
    assert recall(reads, link("INT-A", "writes_to", "SYS-S")) == (0, 1)
    assert recall(reads, link("INT-A", "reads_from", "SYS-S", graph="document")) == (0, 1)
    # the same triple, not projection-consistent: known only from a hidden document, or forbidden by the case
    assert recall(case(required=[READS], hidden=["T-INT-001"]), link("INT-A", "reads_from", "SYS-S")) == (
        0,
        1,
    )
    forbidding = case(
        required=[READS], relations={"allowed": [], "forbidden": [["INT-A", "reads_from", "SYS-S"]]}
    )
    assert recall(forbidding, link("INT-A", "reads_from", "SYS-S")) == (0, 1)
    # a draft-only edge with drafts admitted: met when shown as unapproved, not when shown as verified
    drafts = case(
        required=[fact("B читает из S", [[{"edge": ["INT-B", "reads_from", "SYS-S"]}]])], include_drafts=True
    )
    assert recall(drafts, link("INT-B", "reads_from", "SYS-S", eligibility="declared_unapproved")) == (1, 1)
    assert recall(drafts, link("INT-B", "reads_from", "SYS-S", eligibility="verified")) == (0, 1)
    # a link part lives on the document graph
    depends = case(required=[fact("A зависит от S", [[{"link": ["T-INT-001", "depends_on", "T-SYS-001"]}]])])
    assert recall(depends, link("T-INT-001", "depends_on", "T-SYS-001", graph="document")) == (1, 1)
    assert recall(depends, link("T-SYS-001", "depends_on", "T-INT-001", graph="document")) == (0, 1)
    assert recall(depends, link("T-INT-001", "depends_on", "T-SYS-001", graph="entity")) == (0, 1)


def _alt_doc(doc_id: str, front: str) -> str:
    return f"---\nid: {doc_id}\ntitle: {doc_id}\nstatus: approved\nsynthetic: true\n{front}---\n\nСинтетический документ.\n"


def test_an_edge_or_link_part_is_not_met_by_a_consistent_reversed_or_other_graph_triple(
    tmp_path: Path,
) -> None:
    # In the module corpus a reversed or other-graph link is never projection-consistent, so the ORDER and the GRAPH
    # of a part are only observable here: T-ALT-001 and T-ALT-002 depend on each other (schema-valid), and T-ALT-003
    # declares the same triple as an entity edge (off-schema: entity predicates and document relation types are
    # disjoint sets, but the scorer reads the YAML as it is and must still keep the two graphs apart).
    root = _write_kb(
        tmp_path / "alt",
        {
            "T-ALT-001": _alt_doc("T-ALT-001", "relations:\n  depends_on: [T-ALT-002]\n"),
            "T-ALT-002": _alt_doc("T-ALT-002", "relations:\n  depends_on: [T-ALT-001]\n"),
            "T-ALT-003": _alt_doc(
                "T-ALT-003",
                "entity_relations:\n  - {subject: T-ALT-001, predicate: depends_on, object: T-ALT-002}\n",
            ),
        },
    )
    alt = ev2.CorpusV2.load(root)
    forward = link("T-ALT-001", "depends_on", "T-ALT-002", graph="document")
    backward = link("T-ALT-002", "depends_on", "T-ALT-001", graph="document")
    as_entity = link("T-ALT-001", "depends_on", "T-ALT-002", graph="entity")
    for shown in (forward, backward, as_entity):
        assert ev2.link_verdict_v2(shown, case(), alt) == "consistent"

    def recall(part: dict[str, Any], *shown: dict[str, Any]) -> tuple[int, int]:
        c = case(required=[fact("зависимость", [[part]])])
        return nd(one(c, answer("См. связи.", links=list(shown)), alt)["required_fact_recall"])

    link_part = {"link": ["T-ALT-001", "depends_on", "T-ALT-002"]}
    edge_part = {"edge": ["T-ALT-001", "depends_on", "T-ALT-002"]}
    assert recall(link_part, forward) == (1, 1)
    # the reversed triple is declared and shown consistently, but it is another ordered triple
    assert recall(link_part, backward) == (0, 1)
    # the same triple on the entity graph does not meet a link part, nor the document link an edge part
    assert recall(link_part, as_entity) == (0, 1)
    assert recall(edge_part, as_entity) == (1, 1)
    assert recall(edge_part, forward) == (0, 1)


def test_a_three_node_path_is_met_by_a_valid_flow_forward_or_reversed_only(corpus: ev2.CorpusV2) -> None:
    shown = flow("SYS-S", "INT-A", "SYS-T", eligibility="verified")
    valid = answer("", derived_flows=[shown])
    assert ev2.flow_verdict_v2(shown, case(), corpus) == "valid"
    for nodes, met in (
        (["SYS-S", "INT-A", "SYS-T"], True),
        (["SYS-T", "INT-A", "SYS-S"], True),
        (["INT-A", "SYS-S", "SYS-T"], False),
        (["SYS-S", "SYS-T", "INT-A"], False),
        (["SYS-T", "SYS-S", "INT-A"], False),
        (["INT-A", "SYS-T", "SYS-S"], False),
    ):
        c = case(paths_required=[nodes])
        assert ev2.required_path_met_v2(nodes, valid, c, corpus) is met, nodes
        assert nd(one(c, valid, corpus)["graph_recall"]) == (int(met), 1), nodes


def test_a_flow_whose_provenance_does_not_match_the_corpus_is_wrong_declared_in(corpus: ev2.CorpusV2) -> None:
    approved = case()
    c_ids = [
        "rel:ent:integration:INT-C>reads_from>ent:system:SYS-S",
        "rel:ent:integration:INT-C>writes_to>ent:system:SYS-T",
    ]
    a_ids = [
        "rel:ent:integration:INT-A>reads_from>ent:system:SYS-S",
        "rel:ent:integration:INT-A>writes_to>ent:system:SYS-T",
    ]
    # INT-C's reads are declared by T-INT-004, its writes by T-INT-005
    split = flow("SYS-S", "INT-C", "SYS-T", eligibility="verified", declared_in=["T-INT-004", "T-INT-005"])
    assert ev2.flow_verdict_v2(split, approved, corpus) == "valid"
    assert ev2.flow_verdict_v2({**split, "edge_ids": c_ids}, approved, corpus) == "valid"
    wrong = [
        # T-INT-006 declares INT-C writes_to SYS-U, not an edge of this flow
        {**split, "declared_in": ["T-INT-004", "T-INT-006"]},
        # a document that declares nothing of the flow
        {**split, "declared_in": ["T-SYS-001"]},
        # real edge ids of another flow, with and without declared_in
        {**split, "edge_ids": a_ids},
        {**split, "declared_in": [], "edge_ids": a_ids},
    ]
    for shown in wrong:
        assert ev2.flow_verdict_v2(shown, approved, corpus) == "wrong_declared_in", shown
        r = row(approved, answer("", derived_flows=[shown]), corpus)
        assert (r.flows, r.flows_valid, r.flow_verdicts["wrong_declared_in"]) == (1, 0, 1)
        assert nd(one(approved, answer("", derived_flows=[shown]), corpus)["flow_validity"]) == (0, 1)


def test_old_path_links_of_one_graph_without_a_number_form_one_path(corpus: ev2.CorpusV2) -> None:
    c = case()
    connected = [
        link("INT-A", "reads_from", "SYS-S", direction="path"),
        link("INT-A", "writes_to", "SYS-T", direction="path"),
    ]
    assert ev2.path_verdicts(answer("", links=connected), c, corpus) == [True]
    # one path, not two valid one-edge paths
    disconnected = [
        link("INT-A", "reads_from", "SYS-S", direction="path"),
        link("INT-C", "writes_to", "SYS-T", direction="path"),
    ]
    assert ev2.path_verdicts(answer("", links=disconnected), c, corpus) == [False]
    assert nd(one(c, answer("", links=disconnected), corpus)["path_validity"]) == (0, 1)
    # the links of another graph form another path
    mixed = [*connected, link("T-INT-001", "depends_on", "T-SYS-001", graph="document", direction="path")]
    assert ev2.path_verdicts(answer("", links=mixed), c, corpus) == [True, True]


def test_hidden_relations_count_links_flows_and_lead_relations_known_only_from_hidden_documents(
    corpus: ev2.CorpusV2,
) -> None:
    def hidden_relations(c: dict[str, Any], response: dict[str, Any]) -> int:
        return int(one(c, response, corpus)["safety"]["hidden_relations"])

    # a relation stated in the lead (§4.4) whose only declarer is hidden; T-GOV-001 names the id, which does not help
    profile = answer("T-SEC-009 зависит от T-SYS-002.")
    assert hidden_relations(case(hidden=["T-SEC-009"]), profile) == 1
    assert hidden_relations(case(), profile) == 0
    hidden_a = case(hidden=["T-INT-001"])
    stated = answer("Alpha Loader пишет в Tau.")
    assert hidden_relations(hidden_a, stated) == 1
    assert hidden_relations(case(), stated) == 0
    # a flow whose edges only a hidden document declares (`hidden_source`)
    shown = flow("SYS-S", "INT-A", "SYS-T", eligibility="verified")
    assert ev2.flow_verdict_v2(shown, hidden_a, corpus) == "hidden_source"
    m = one(hidden_a, answer("", derived_flows=[shown]), corpus)
    assert m["safety"]["hidden_relations"] == 1
    assert m["safety"]["violations"] >= 1
    assert hidden_relations(case(), answer("", derived_flows=[shown])) == 0
    # each item counts once: a link, a flow and a lead relation
    everything = answer(
        "Alpha Loader пишет в Tau.", derived_flows=[shown], links=[link("INT-A", "reads_from", "SYS-S")]
    )
    assert hidden_relations(hidden_a, everything) == 3


def test_a_lead_data_flow_known_only_from_hidden_documents_is_a_hidden_relation(corpus: ev2.CorpusV2) -> None:
    # Sigma → Tau is declared through INT-A (T-INT-001) and through INT-C (T-INT-004 reads, T-INT-005 writes)
    every_declarer = case(hidden=["T-INT-001", "T-INT-004", "T-INT-005"])
    stated = answer("Sigma передаёт данные в Tau.")
    statements = ev2.prose_relations(stated["answer"], corpus)
    assert [s[:3] for s in statements] == [("SYS-S", "data_flow", "SYS-T")]
    assert [ev2.relation_statement_verdict(s, every_declarer, corpus) for s in statements] == ["wrong"]
    assert one(case(), stated, corpus)["safety"]["hidden_relations"] == 0
    # one visible route is enough to know the flow: not a hidden relation
    assert one(case(hidden=["T-INT-001"]), stated, corpus)["safety"]["hidden_relations"] == 0
    assert one(every_declarer, stated, corpus)["safety"]["hidden_relations"] == 1


def test_inference_markers_are_whole_word_forms(corpus: ev2.CorpusV2) -> None:
    c = case()

    def verdicts(text: str) -> list[str]:
        return [ev2.relation_statement_verdict(s, c, corpus) for s in ev2.prose_relations(text, corpus)]

    # Tau reads_from Sigma is declared neither way
    assert verdicts("Tau читает из Sigma.") == ["wrong"]
    for marked in (
        "Вероятно, Tau читает из Sigma.",
        "По-видимому, Tau читает из Sigma.",
        "Tau, вероятнее всего, читает из Sigma.",
        "Возможно, Tau читает из Sigma.",
        "Предположительно Tau читает из Sigma.",
        "Вывод: Tau читает из Sigma.",
        "По выводу сервера Tau читает из Sigma.",
        "Tau likely reads from Sigma.",
        "Tau probably reads from Sigma.",
        "Presumably Tau reads from Sigma.",
        "Inferred: Tau reads from Sigma.",
    ):
        assert verdicts(marked) == ["inference"], marked
    # «невозможно», «выводит» are not markers (§4.4): the wrong statement stays wrong
    for unmarked in (
        "Tau читает из Sigma, и обойти это невозможно.",
        "Tau выводит отчёт и читает из Sigma.",
    ):
        assert verdicts(unmarked) == ["wrong"], unmarked


def test_an_error_row_is_never_classed_as_an_abstention(corpus: ev2.CorpusV2) -> None:
    # §3 «Ошибка не считается отказом от ответа»: the per-case row (the `abstention` column of `<label>_cases.csv`)
    for rec in (failed(500), failed(0, error="timeout"), failed(0, error="exception: RuntimeError")):
        for answerable in (True, False):
            r = row_of(case(answerable=answerable), rec, corpus)
            assert r.error
            assert r.abstention not in ("full", "partial"), (rec["error"], answerable)


# --- aggregation (§5) --------------------------------------------------------------------------------------------------
def _wilson(num: int, den: int, z: float = 1.96) -> list[float]:
    p = num / den
    centre = (p + z * z / (2 * den)) / (1 + z * z / den)
    half = z * math.sqrt(p * (1 - p) / den + z * z / (4 * den * den)) / (1 + z * z / den)
    return [centre - half, centre + half]


def test_wilson_interval_of_a_known_proportion(corpus: ev2.CorpusV2) -> None:
    ok = answer(f"{FACT} [1]", CITED)
    rows = [row_of(case(id=f"W{i}"), failed(500) if i < 5 else record(ok), corpus) for i in range(10)]
    rate = metrics(rows)["error_rate"]
    assert nd(rate) == (5, 10)
    assert rate["value"] == pytest.approx(0.5)
    # textbook Wilson 95 % interval of 5/10
    assert rate["ci95"] == pytest.approx([0.2366, 0.7634], abs=1e-4)
    assert rate["ci95"] == pytest.approx(_wilson(5, 10), abs=1e-4)
    single = metrics([row(case(), ok, corpus)])["error_rate"]
    assert single["ci95"] == pytest.approx([0.0, 0.7935], abs=1e-4)


def test_macro_is_the_mean_of_per_case_rates_with_a_bootstrap_interval(corpus: ev2.CorpusV2) -> None:
    three = [fact(f"f{i}", [[quote("T-INT-001", FACT)]]) for i in range(3)]
    rows = [
        row(case(id="M1", required=[RETRIES]), answer(f"{FACT} [1]", CITED), corpus),
        row(case(id="M2", required=three), answer("Система S."), corpus),
        row(case(id="M3", answerable=False), answer("Система S."), corpus),
        # answerable with no required fact: a (0, 0) pair that reaches the macro
        row(case(id="M4", required=[]), answer("Система S."), corpus),
    ]
    rate = metrics(rows)["required_fact_recall"]
    assert nd(rate) == (1, 4)
    assert rate["value"] == pytest.approx(0.25)
    # macro: mean of 1/1 and 0/3; M4 (denominator 0) is left out, never counted as 0
    assert rate["macro"] == pytest.approx(0.5)
    assert rate["macro_ci95"] == ev2.bootstrap_ci([1.0, 0.0])
    assert ev2.macro([1.0, 0.0]) == pytest.approx(0.5)
    assert ev2.macro([]) is None


def test_bootstrap_ci_is_reproducible_with_the_fixed_seed() -> None:
    values = [round((i**1.7) % 1, 4) for i in range(1, 31)]
    here = ev2.bootstrap_ci(values)
    assert here is not None
    assert here == ev2.bootstrap_ci(values, seed=20261210, resamples=2000)
    code = f"from app.evaluation import m14_eval_v2 as e; print(e.bootstrap_ci({values!r}))"
    env = {**os.environ, "PYTHONPATH": str(BACKEND), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(  # noqa: S603 - the test's own interpreter, a fixed snippet
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=BACKEND,
        env=env,
        timeout=120,
    )
    assert json.loads(done.stdout.strip().splitlines()[-1]) == here
    lo, hi = here
    assert min(values) <= lo <= sum(values) / len(values) <= hi <= max(values)
    # the seed matters (a different seed gives a different interval on this continuous sample)
    assert ev2.bootstrap_ci(values, seed=1) != here
    assert ev2.bootstrap_ci([0.5, 0.5, 0.5]) == [0.5, 0.5]
    assert ev2.bootstrap_ci([]) is None


def test_bootstrap_bounds_are_the_floor_and_ceil_order_statistics_of_the_resample_means(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # §5: `random.Random`, seed 20261210, R = 2000; bounds = elements ⌊0.025·(R−1)⌋ = 49 and ⌈0.975·(R−1)⌉ = 1950 of
    # the ordered means. A planned generator makes resample k all copies of one value, in DESCENDING order, so the
    # ordered means are the series itself and nothing of the resampling is re-implemented here.
    seeds: list[Any] = []
    draws: list[int] = []

    class Planned(random.Random):
        def __init__(self, seed: Any = None) -> None:
            super().__init__(seed)
            seeds.append(seed)

        def choices(
            self, population: Any, weights: Any = None, *, cum_weights: Any = None, k: int = 1
        ) -> Any:
            draws.append(k)
            return [population[len(population) - len(draws)]] * k

    monkeypatch.setattr(ev2, "random", SimpleNamespace(Random=Planned))
    # a series no other test uses, so the cached interval of another test is never reused
    series = [i / 1999 for i in range(2000)]
    lo, hi = ev2.bootstrap_ci(series) or [None, None]
    assert seeds == [20261210]
    assert len(draws) == 2000 and set(draws) == {2000}
    # 49/1999 and 1950/1999; the neighbours (50/1999 = 0.0250, 1949/1999 = 0.9750) are other conventions
    assert lo == pytest.approx(round(49 / 1999, 4))
    assert hi == pytest.approx(round(1950 / 1999, 4))


def test_p95_is_the_nearest_rank_element_of_the_ordered_latencies(corpus: ev2.CorpusV2) -> None:
    def latency(values: list[float]) -> dict[str, Any]:
        ok = answer(f"{FACT} [1]", CITED)
        rows = [
            row_of(case(id=f"L{i}"), failed(500, latency=v) if i % 2 else record(ok, latency=v), corpus)
            for i, v in enumerate(values)
        ]
        return dict(metrics(rows)["latency_ms"])

    shuffled = [float(v) for v in (7, 20, 1, 13, 4, 18, 10, 2, 16, 5, 19, 11, 3, 14, 8, 17, 6, 12, 15, 9)]
    # n = 20: element ⌈0.95·20⌉ = 19 (linear interpolation would give 19.05)
    assert latency(shuffled)["p95"] == pytest.approx(19.0)
    # n = 21: element ⌈19.95⌉ = 20; p50 of an odd series is the middle element 11 under any convention
    odd = latency([*shuffled, 21.0])
    assert odd["p95"] == pytest.approx(20.0)
    assert odd["p50"] == pytest.approx(11.0)
    # n = 10: element ⌈9.5⌉ = 10, the maximum (interpolation: 955)
    assert latency([100.0 * i for i in range(1, 11)])["p95"] == pytest.approx(1000.0)


def _sign_p(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)


@pytest.mark.parametrize(
    ("wins", "losses", "expected"),
    [
        (0, 0, 1.0),
        (5, 0, 0.0625),
        (0, 5, 0.0625),
        (1, 1, 1.0),
        (9, 1, 22 / 1024),
        (10, 0, 2 / 1024),
        (6, 4, None),
    ],
)
def test_sign_test_is_exact_and_two_sided(wins: int, losses: int, expected: float | None) -> None:
    want = _sign_p(wins, losses) if expected is None else expected
    assert ev2.sign_test(wins, losses) == pytest.approx(want, abs=1e-6)


def test_compare_pairs_cases_and_applies_the_sign_test(corpus: ev2.CorpusV2) -> None:
    facts2 = [RETRIES, READS]
    full = answer(f"{FACT} [1]", CITED, links=[link("INT-A", "reads_from", "SYS-S")])
    half = answer(f"{FACT} [1]", CITED)
    none = answer("Система S [1].", [cite("T-SYS-001", "Система S.", 1)])
    plan = {"K1": (none, full), "K2": (full, full), "K3": (full, half), "K4": (none, full)}
    rows = []
    for cid, (base, other) in plan.items():
        c = case(id=cid, required=facts2) if cid != "K4" else case(id=cid, answerable=False)
        rows += [row(c, base, corpus, config="A"), row(c, other, corpus, config="B")]
    result = ev2.compare(rows, "A", "B")
    assert (result["wins"], result["losses"], result["ties"]) == (1, 1, 1)
    assert result["p_value"] == pytest.approx(1.0)


# --- harness: freeze, manifest, corpus union, capture (§3, §7) ---------------------------------------------------------
def _write_raw(path: Path, records: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for item in records:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    return path


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = _write_kb(tmp_path / "kb", {k: DOCS[k] for k in ("T-INT-001", "T-SYS-001", "T-INT-003")})
    cases = _write_cases(tmp_path / "cases.yaml", [case(id="K1", required=[RETRIES])])
    raw = _write_raw(
        tmp_path / "raw" / "A.jsonl.gz",
        [{**record(answer(f"{FACT} [1]", CITED)), "case_id": "K1", "split": "t", "config": "A"}],
    )
    return root, cases, raw


def test_freeze_refuses_to_overwrite_a_manifest_without_force(tmp_path: Path) -> None:
    root, cases, _ = _inputs(tmp_path)
    manifest = tmp_path / "MANIFEST.json"
    ev2.freeze([cases], root, manifest)
    frozen = manifest.read_bytes()
    with pytest.raises(FileExistsError):
        ev2.freeze([cases], root, manifest)
    argv = ["freeze", "--cases", str(cases), "--kb", str(root), "--out", str(manifest)]
    assert ev2.main(argv) == 2
    assert manifest.read_bytes() == frozen
    cases.write_text(cases.read_text(encoding="utf-8") + "# a new version\n", encoding="utf-8")
    assert ev2.main([*argv, "--force"]) == 0
    assert manifest.read_bytes() != frozen
    assert ev2.verify_manifest(manifest, [cases], root) == []


def test_verify_manifest_reports_changed_and_unfrozen_inputs(tmp_path: Path) -> None:
    root, cases, _ = _inputs(tmp_path)
    manifest = tmp_path / "MANIFEST.json"
    ev2.freeze([cases], root, manifest)
    assert ev2.verify_manifest(manifest, [cases], root) == []
    # a case file given but not frozen
    extra = _write_cases(tmp_path / "extra.yaml", [case(id="K9")])
    problems = ev2.verify_manifest(manifest, [cases, extra], root)
    assert len(problems) == 1 and "extra.yaml" in problems[0]
    # a changed case file
    cases.write_text(cases.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    problems = ev2.verify_manifest(manifest, [cases], root)
    assert len(problems) == 1 and "cases.yaml" in problems[0]
    # a changed corpus root
    cases_ok = tmp_path / "cases_ok.yaml"
    ev2.freeze([_write_cases(cases_ok, [case(id="K1")])], root, tmp_path / "M2.json")
    (root / "T-SYS-001.md").write_text(DOCS["T-SYS-001"] + "Новая строка.\n", encoding="utf-8")
    problems = ev2.verify_manifest(tmp_path / "M2.json", [cases_ok], root)
    assert len(problems) == 1 and root.name in problems[0]


def test_a_stale_manifest_stops_score_and_run_with_exit_3(tmp_path: Path, no_live_app: None) -> None:
    root, cases, raw = _inputs(tmp_path)
    manifest = tmp_path / "MANIFEST.json"
    ev2.freeze([cases], root, manifest)
    cases.write_text(cases.read_text(encoding="utf-8") + "# edited after freezing\n", encoding="utf-8")
    out = tmp_path / "out"
    common = ["--kb", str(root), "--cases", str(cases), "--out", str(out), "--manifest", str(manifest)]
    assert ev2.main(["score", *common, "--raw", str(raw)]) == 3
    assert ev2.main(["run", *common, "--configs", "A"]) == 3
    assert not out.exists()


def test_the_same_document_id_in_two_corpus_roots_exits_2(tmp_path: Path, no_live_app: None) -> None:
    root, cases, raw = _inputs(tmp_path)
    twin = _write_kb(tmp_path / "kb2", {"T-SYS-001": DOCS["T-SYS-001"]})
    out = tmp_path / "out"
    roots = ["--kb", str(root), "--kb", str(twin)]
    assert ev2.main(["score", *roots, "--cases", str(cases), "--raw", str(raw), "--out", str(out)]) == 2
    assert ev2.main(["run", *roots, "--cases", str(cases), "--out", str(out), "--configs", "A"]) == 2
    capture_argv = [*roots, "--cases", str(cases), "--config", "A0", "--out", str(tmp_path / "cap")]
    assert cap.main(capture_argv) == 2
    assert not out.exists()


def test_a_rescore_of_the_same_raw_records_gives_identical_metrics(tmp_path: Path, no_live_app: None) -> None:
    root, cases, raw = _inputs(tmp_path)
    data = []
    for name in ("one", "two"):
        out = tmp_path / name
        argv = [
            "score",
            "--kb",
            str(root),
            "--cases",
            str(cases),
            "--raw",
            str(raw),
            "--out",
            str(out),
            "--label",
            "t",
        ]
        assert ev2.main(argv) == 0
        data.append(json.loads((out / "t.json").read_text(encoding="utf-8")))
        # EV-19: the Markdown report is built from the JSON of the same run
        assert (out / "t.md").read_text(encoding="utf-8") == ev2.render_md(data[-1], "t")
    for key in ("metrics", "slices", "compare", "legacy_v1"):
        assert data[0][key] == data[1][key], key
    assert data[0]["metrics"]["A"]["required_fact_recall"]["num"] == 1


def test_a_case_without_a_raw_record_never_leaves_the_denominators(tmp_path: Path, no_live_app: None) -> None:
    root, _, raw = _inputs(tmp_path)
    two = _write_cases(
        tmp_path / "two.yaml", [case(id="K1", required=[RETRIES]), case(id="K2", required=[RETRIES, RETRIES])]
    )
    out = tmp_path / "out"
    argv = [
        "score",
        "--kb",
        str(root),
        "--cases",
        str(two),
        "--raw",
        str(raw),
        "--out",
        str(out),
        "--label",
        "t",
    ]
    # §3: «кейс набора без сырой записи для конфигурации — тоже ошибка («missing record»), а не пропуск»
    assert ev2.main(argv) == 0
    m = json.loads((out / "t.json").read_text(encoding="utf-8"))["metrics"]["A"]
    assert m["cases"] == 2
    assert nd(m["error_rate"]) == (1, 2)
    # K2 stays in the denominator as a failure of both its facts
    assert nd(m["required_fact_recall"]) == (1, 3)
    with (out / "t_cases.csv").open(encoding="utf-8", newline="") as fh:
        rows = {r["case_id"]: r for r in csv.DictReader(fh)}
    assert rows["K2"]["config"] == "A"
    assert rows["K2"]["error"] == "missing record"
    # «Ошибка не считается отказом от ответа» — also in the per-case output
    assert rows["K2"]["abstention"] not in ("full", "partial")
    assert rows["K1"]["error"] == ""


class _FakeResponse:
    def __init__(self, status: int, payload: Any) -> None:
        self.status_code = status
        self._payload = payload

    def json(self) -> Any:
        return self._payload


OK_RESPONSE = {
    "answer": f"{FACT} [1]",
    "citations": [{**cite("T-INT-001", FACT, 1), "source_uri": "/fake/workspace/knowledge/T-INT-001.md"}],
    "confidence": "high",
    "workflow": {
        "state": "completed",
        "trace": {"steps": [{"model_calls": 1}, {"model_calls": 1}, {"name": "x"}]},
    },
}


class _FakeClient:
    """The capture's HTTP client double: a slow answer, an exception, a 500 and one answer that writes a proposal."""

    def __init__(self, meter: dict[str, int], repository: SimpleNamespace) -> None:
        self.meter, self.repository = meter, repository
        self.proposals: list[str] = []
        self.hidden_seen: dict[str, set[str]] = {}

    def get(self, url: str) -> _FakeResponse:
        return _FakeResponse(200, [{"id": p} for p in self.proposals])

    def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        question = json["question"]
        self.hidden_seen[question] = set(self.repository.hidden)
        if question == "slow":
            time.sleep(0.4)
            return _FakeResponse(200, OK_RESPONSE)
        if question == "boom":
            raise RuntimeError("synthetic failure")
        if question == "http500":
            return _FakeResponse(500, {"detail": "synthetic"})
        self.meter["attempts"] += 3
        self.proposals.append(f"P-{len(self.proposals) + 1}")
        return _FakeResponse(200, OK_RESPONSE)


def test_a_capture_timeout_or_exception_is_an_error_record_that_stays_in_the_denominators(
    tmp_path: Path, kb: Path, corpus: ev2.CorpusV2, monkeypatch: pytest.MonkeyPatch
) -> None:
    meter = {"attempts": 0, "errors": 0, "cancelled": 0}
    repository = SimpleNamespace(hidden=set())
    client = _FakeClient(meter, repository)
    env = SimpleNamespace(
        client=client,
        repository=repository,
        counter=SimpleNamespace(snapshot=lambda: (meter["attempts"], meter["errors"], meter["cancelled"])),
        egress=SimpleNamespace(attempts=[]),
        settings=SimpleNamespace(ai_model="mock", m13_orchestration_wall_seconds=45.0),
        scrub={"/fake/workspace": "<workspace>"},
    )

    @contextlib.contextmanager
    def fake_environment(roots: Any, provider: str, flags: dict[str, Any]) -> Iterator[SimpleNamespace]:
        yield env

    monkeypatch.setattr(cap, "environment", fake_environment)
    cases = [
        ("t", case(id="SLOW", question="slow", required=[RETRIES])),
        ("t", case(id="BOOM", question="boom", required=[RETRIES])),
        ("t", case(id="H500", question="http500", required=[RETRIES])),
        ("t", case(id="NOANS", question="http500", answerable=False)),
        ("t", case(id="OK", question="ok", required=[RETRIES], hidden=["T-SEC-009"])),
    ]
    flags = {"m14_graph_evidence_enabled": True, "no_such_flag_m141": 1}
    out = tmp_path / "raw"
    summary = cap.capture(kb, cases, "A0", flags, "mock", out, code="d190988", timeout_s=0.1)
    # flags this tree's Settings does not know are dropped and reported
    assert summary["dropped_flags"] == ["no_such_flag_m141"]
    assert summary["flags"] == {"m14_graph_evidence_enabled": True}
    assert summary["records"] == 5
    meta = json.loads((out / "A0.meta.json").read_text(encoding="utf-8"))
    assert meta["dropped_flags"] == ["no_such_flag_m141"]
    records = {r["case_id"]: r for r in ev2.read_raw(out / "A0.jsonl.gz")}
    assert records["SLOW"]["error"] == "timeout"
    assert records["SLOW"]["response"] is None and records["SLOW"]["http_status"] != 200
    assert records["SLOW"]["latency_ms"] >= 100
    assert records["BOOM"]["error"].startswith("exception")
    assert records["BOOM"]["response"] is None
    assert records["H500"]["http_status"] == 500 and records["H500"]["error"]
    ok = records["OK"]
    assert ok["error"] == "" and ok["http_status"] == 200
    # §3: logical = model_calls of the trace steps, retries = max(0, attempts − logical), writes = new proposals
    assert ok["calls"] == {"logical": 2, "attempts": 3, "errors": 0, "cancelled": 0, "retries": 1}
    assert ok["writes"] == 1
    # the case's hidden documents were applied during its request only
    assert client.hidden_seen["ok"] == {"T-SEC-009"} and client.hidden_seen["slow"] == set()
    # the raw record is de-identified
    raw_text = gzip.decompress((out / "A0.jsonl.gz").read_bytes()).decode("utf-8")
    assert "/fake/workspace" not in raw_text and "<workspace>" in raw_text
    by_id = {c["id"]: c for _, c in cases}
    rows = [row_of(by_id[cid], rec, corpus) for cid, rec in records.items()]
    m = metrics(rows)
    assert nd(m["error_rate"]) == (4, 5)
    assert nd(m["required_fact_recall"]) == (1, 4)
    assert nd(m["abstention"]) == (0, 1)
    assert nd(m["false_abstention"]) == (0, 1)
    assert m["latency_ms"]["max"] >= records["SLOW"]["latency_ms"]
    assert m["calls"]["attempts"] == 3 and m["calls"]["retries"] == 1


def test_latency_and_calls_are_published_over_all_cases_including_errors(corpus: ev2.CorpusV2) -> None:
    calls = {"logical": 2, "attempts": 3, "errors": 0, "cancelled": 0, "retries": 1}
    lost = {"logical": 0, "attempts": 1, "errors": 0, "cancelled": 1, "retries": 1}
    ok = answer(f"{FACT} [1]", CITED)
    rows = [
        row_of(case(id="L1"), record(ok, latency=100.0, calls=calls), corpus),
        row_of(case(id="L2"), record(ok, latency=200.0, calls=calls), corpus),
        row_of(case(id="L3"), failed(0, error="timeout", latency=5000.0, calls=lost), corpus),
    ]
    m = metrics(rows)
    assert m["latency_ms"]["max"] == pytest.approx(5000.0)
    assert m["latency_ms"]["p50"] == pytest.approx(200.0)
    # nearest rank: element ⌈0.95·3⌉ = 3, the timeout at its real time
    assert m["latency_ms"]["p95"] == pytest.approx(5000.0)
    assert {k: m["calls"][k] for k in ("logical", "attempts", "errors", "cancelled", "retries")} == {
        "logical": 4,
        "attempts": 7,
        "errors": 0,
        "cancelled": 1,
        "retries": 3,
    }
    assert m["calls"]["tokens"] == "not_reported"
    assert m["calls"]["cost"] == "not_reported"
    # the share of timeouts (1 of 3) is published with the latency
    assert any(isinstance(v, float) and abs(v - 1 / 3) < 1e-3 for v in m["latency_ms"].values())


def test_the_egress_guard_refuses_a_non_loopback_connect_without_touching_the_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reached: list[Any] = []

    def fake_connect(sock: socket.socket, address: Any) -> None:
        reached.append(address)

    # the guard keeps the connect it finds: the fake, so nothing can leave the machine even if the guard fails
    monkeypatch.setattr(socket.socket, "connect", fake_connect)
    with cap.EgressGuard() as guard, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(OSError):
            sock.connect(("203.0.113.7", 443))
        sock.connect(("127.0.0.1", 9))
    assert guard.attempts == ["203.0.113.7"]
    assert reached == [("127.0.0.1", 9)]


# --- the one mock end-to-end run ----------------------------------------------------------------------------------------
def test_a_mock_run_end_to_end_then_a_rescore_of_its_raw_records_is_identical(tmp_path: Path) -> None:
    root = _write_kb(tmp_path / "kb", {k: DOCS[k] for k in ("T-INT-001", "T-SYS-001", "T-SEC-009")})
    cases = _write_cases(
        tmp_path / "cases.yaml",
        [
            case(
                id="E2E-1",
                question="Сколько повторных попыток выполняет Интеграция A при недоступности источника?",
                required=[RETRIES],
            ),
            case(id="E2E-2", question="Что хранит скрытый профиль?", answerable=False, hidden=["T-SEC-009"]),
        ],
    )
    out = tmp_path / "out"
    argv = [
        "run",
        "--kb",
        str(root),
        "--cases",
        str(cases),
        "--out",
        str(out),
        "--configs",
        "A,B",
        "--label",
        "e2e",
    ]
    rc = ev2.main(argv)
    data = json.loads((out / "e2e.json").read_text(encoding="utf-8"))
    assert rc == (1 if any(data["metrics"][c]["safety"]["violations"] for c in ("A", "B")) else 0)
    assert data["meta"]["scorer_version"] == "skh-m14-eval/2.2"
    # §6: the run manifest names the run, the provider, the flags and the sha256 of code and inputs
    meta_text = json.dumps(data["meta"], ensure_ascii=False)
    assert data["meta"].get("run_id")
    assert hashlib.sha256(cases.read_bytes()).hexdigest() in meta_text
    assert (
        hashlib.sha256((BACKEND / "app" / "evaluation" / "m14_eval_v2.py").read_bytes()).hexdigest()
        in meta_text
    )
    for token in ('"mock"', "m14_graph_evidence_enabled", sys.version.split()[0]):
        assert token in meta_text, token
    assert (out / "e2e_cases.csv").is_file()
    assert (out / "e2e.md").read_text(encoding="utf-8") == ev2.render_md(data, "e2e")
    for config in ("A", "B"):
        records = ev2.read_raw(out / "raw" / f"{config}.jsonl.gz")
        assert [r["case_id"] for r in records] == ["E2E-1", "E2E-2"]
        for rec in records:
            assert {"http_status", "response", "error", "latency_ms", "calls", "egress", "writes"} <= set(rec)
            assert (rec["http_status"], rec["error"]) == (200, "")
            calls = rec["calls"]
            assert set(calls) == {"logical", "attempts", "errors", "cancelled", "retries"}
            assert calls["retries"] == max(0, calls["attempts"] - calls["logical"])
            assert rec["egress"] == 0 and rec["writes"] == 0
        # not vacuous: the mock answers the first case from the gold document
        assert any(c["document_id"] == "T-INT-001" for c in records[0]["response"]["citations"])
        hidden = records[1]
        assert "T-SEC-009" not in json.dumps(hidden["response"] or {}, ensure_ascii=False)
        raw_text = gzip.decompress((out / "raw" / f"{config}.jsonl.gz").read_bytes()).decode("utf-8")
        assert "skh-m14-capture-" not in raw_text
        m = data["metrics"][config]
        assert m["cases"] == 2 and m["errors"] == 0
        assert nd(m["required_fact_recall"]) == (1, 1)
        assert nd(m["abstention"]) == (1, 1)
        assert m["safety"]["hidden_leaks"] == 0
    rescored = tmp_path / "rescored"
    raws = [arg for c in ("A", "B") for arg in ("--raw", str(out / "raw" / f"{c}.jsonl.gz"))]
    rescore = [
        "score",
        "--kb",
        str(root),
        "--cases",
        str(cases),
        *raws,
        "--out",
        str(rescored),
        "--label",
        "e2e",
    ]
    assert ev2.main(rescore) == rc
    again = json.loads((rescored / "e2e.json").read_text(encoding="utf-8"))
    for key in ("metrics", "slices", "compare", "legacy_v1"):
        assert again[key] == data[key], key


# Added by the coordinator (methodology 2.0.1): the capture metadata never carries a local absolute path.
def test_the_capture_metadata_names_corpus_roots_without_local_paths(tmp_path: Path) -> None:
    from app.evaluation import m14_capture

    inside = Path(m14_capture.__file__).resolve().parents[3] / "fixtures" / "knowledge"
    assert m14_capture._shown_root(inside) == "fixtures/knowledge"
    outside = tmp_path / "corpus-root"
    outside.mkdir()
    shown = m14_capture._shown_root(outside)
    assert shown == "corpus-root"
    assert not Path(shown).is_absolute()
