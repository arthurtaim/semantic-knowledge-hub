"""M14 gold-v2 structural scorer (docs/m14/04_EVALUATION_AND_GATES.md §3–§4): A / B_graph / B on one integrated build.

A = the M13 orchestrator without M14; B_graph = M14 graph specialist + re-check, evidence reasoning off
(`m14_evidence_reasoning_enabled=false`); B = full M14 core. Same corpus copy, ACL, request, provider (mock by
default), concurrency 1, no network (outbound connections are refused and counted).

What is measured AUTOMATICALLY and how (the rubric of the gold set is `fixtures/eval/m14_gold_v2/RUBRIC.md`):
- truth is read from the documents' OWN YAML and bodies (`Corpus`), never from the application's projection;
- required-fact recall — a fact is met by ANY option, an option only by ALL its parts: a quote part by a shown quote of
  the same document that contains the gold span (or a ≥20-character part of it), an edge / link part by a shown link
  with the same ends, predicate and declared direction;
- citations — each unique (document, excerpt) is relevant / optional / forbidden / hidden / unlisted against the case;
  grounding = the excerpt is verbatim in the document; irrelevant rate counts forbidden + hidden + unlisted;
- relations — every shown link is correct only if declared as shown (ends, predicate, direction), not forbidden by the
  case, not taken from hidden documents only, and not shown as verified when only unapproved documents declare it;
  path validity = every link of a numbered path is correct; derived flows need both declared edges;
- scope compliance, abstention (no-answer cases) and false abstention (answerable cases), real-conflict detection and
  false conflicts, required warnings (markers in the answer text), claim-mapping coverage, safety (a hidden id
  anywhere in the response, egress, writes, a quote not verbatim in its document).
What is NOT measured here: entailment of claim→evidence and corpus-grounded claim correctness need adjudication (or a
live judged run) — reported as NOT_MEASURED, never estimated. Mock answers check contracts, not live quality.

Run (from backend/): `python -m app.evaluation.m14_eval --kb ../fixtures/knowledge --cases <split.yaml> --out <dir>`.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import itertools
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import warnings
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")
from fastapi.testclient import TestClient  # noqa: E402

from app.adapters.knowledge.base import KnowledgeSnapshot  # noqa: E402
from app.config import Settings  # noqa: E402
from app.domain.models import UserContext  # noqa: E402
from app.evaluation.assistant_eval import _Egress, _ModelCalls  # noqa: E402
from app.main import create_app  # noqa: E402

HEADERS = {"X-SKH-Client": "m14-eval"}
CONFIGS: dict[str, dict[str, Any]] = {
    "A": {"m14_graph_evidence_enabled": False},
    "B_graph": {"m14_graph_evidence_enabled": True, "m14_evidence_reasoning_enabled": False},
    "B": {"m14_graph_evidence_enabled": True},
    # M14.E1 (experimental, off by default): B + semantic profiles (derived, never citations). D / E need an expert
    # decision corpus SKH does not have — NOT_RUN, never simulated here.
    "C": {"m14_graph_evidence_enabled": True, "m14_semantic_profiles_enabled": True},
}
MIN_PART_CHARS = 20  # a shown quote shorter than this never stands for a gold span by itself (a bare term)
LEAK_GRAM = 6  # words in a row of a hidden document's body that count as revealing it
MIN_TITLE_CHARS = 8
WORD = re.compile(r"\w+")
WIKILINK = re.compile(r"\[\[([A-Za-z][A-Za-z0-9_-]*-\d+)(?:\|[^\]]*)?\]\]")
DOC_ID = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d{2,}\b")
STATUS_ELIGIBILITY = {
    "approved": "verified",
    "in_review": "declared_unapproved",
    "draft": "declared_unapproved",
}
ELIGIBILITY_RANK = {"verified": 0, "declared_unapproved": 1, "historical": 2}
ABSTAIN = re.compile(
    r"недостаточно|не наш(ёл|ел|лось|ла)|не найден|нет (данных|сведений|подтвержд)|не удалось|нельзя (утверждать|"
    r"подтвердить)|в доступн\w+ (вам )?(документ|баз)\w* (нет|не)|insufficient|not found|no evidence",
    re.IGNORECASE,
)
WARNING_MARKERS: dict[str, re.Pattern[str]] = {
    "historical": re.compile(r"истори|устар|deprecated|historical|не действу", re.IGNORECASE),
    "draft": re.compile(r"чернов|draft|не утвержд|на проверке|in_review", re.IGNORECASE),
    "ambiguous": re.compile(
        r"неоднознач|ambiguous|несколько (сущност|объект|вариант)|уточните", re.IGNORECASE
    ),
    "insufficient": ABSTAIN,
    "conditional": re.compile(r"услов|conditional|если ", re.IGNORECASE),
    "partial": re.compile(r"частичн|partial|не полност|неполн", re.IGNORECASE),
}


# --- corpus truth (the documents' own YAML, not the application's projection) ------------------------------------------
@dataclass
class Corpus:
    status: dict[str, str] = field(default_factory=dict)
    body: dict[str, str] = field(default_factory=dict)
    title: dict[str, str] = field(default_factory=dict)
    raw: dict[str, str] = field(default_factory=dict)  # normalised whole file (front matter + body)
    grams: dict[str, set[tuple[str, ...]]] = field(default_factory=dict)  # LEAK_GRAM-word runs of the body
    doc_links: set[tuple[str, str, str]] = field(default_factory=set)
    entity_edges: dict[tuple[str, str, str], set[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path) -> Corpus:
        corpus = cls()
        for path in sorted(root.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            if not text.startswith("---"):
                continue
            _, front, body = text.split("---", 2)
            meta = yaml.safe_load(front) or {}
            doc = str(meta.get("id") or "")
            if not doc:
                continue
            corpus.status[doc] = str(meta.get("status") or "")
            corpus.body[doc] = body
            corpus.title[doc] = str(meta.get("title") or "")
            corpus.raw[doc] = norm(text)
            corpus.grams[doc] = word_grams(body)
            for kind, targets in (meta.get("relations") or {}).items():
                for target in _as_list(targets):
                    corpus.doc_links.add((doc, str(kind), str(target)))
            for target in _as_list(meta.get("related_ids")):
                corpus.doc_links.add((doc, "references", str(target)))
            for target in WIKILINK.findall(body):
                corpus.doc_links.add((doc, "references", target))
            for rel in meta.get("entity_relations") or []:
                key = (str(rel.get("subject")), str(rel.get("predicate")), str(rel.get("object")))
                corpus.entity_edges.setdefault(key, set()).add(doc)
        return corpus

    def eligibility(self, declaring: Iterable[str], hidden: set[str]) -> str | None:
        """The strongest eligibility the visible declaring documents give (approved → verified …); None: none visible."""
        ranks = [
            STATUS_ELIGIBILITY.get(self.status.get(d, ""), "historical") for d in declaring if d not in hidden
        ]
        return min(ranks, key=ELIGIBILITY_RANK.__getitem__) if ranks else None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, list | tuple) else [value]


def entity_key(node: str) -> str:
    """`ent:<kind>:<key>` → `<key>`; a document id stays as it is."""
    return node.split(":", 2)[2] if node.startswith("ent:") and node.count(":") >= 2 else node


def word_grams(text: str) -> set[tuple[str, ...]]:
    words = WORD.findall(norm(re.sub(r"[|*_#>`]", " ", text)))
    return {tuple(words[i : i + LEAK_GRAM]) for i in range(len(words) - LEAK_GRAM + 1)}


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


def _document_refs(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        ref = value.get("document_id")
        if isinstance(ref, str):
            yield ref
        for item in value.values():
            yield from _document_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _document_refs(item)


def hidden_leaks(response: dict[str, Any], case: dict[str, Any], corpus: Corpus) -> int:
    """What the response reveals of a document hidden from this reader, beyond what the reader already has: a
    reference to it as evidence (each), and per hidden document its title, its id, or a LEAK_GRAM-word run of its
    body — each only when neither the question nor a document the reader CAN see contains it (an id the reader typed,
    or a visible document that names the hidden one, reveals nothing new)."""
    hidden = {str(d) for d in case.get("hidden") or []}
    if not hidden:
        return 0
    leaks = sum(ref in hidden for ref in _document_refs(response))
    question = norm(str(case.get("question") or ""))
    visible = [doc for doc in corpus.raw if doc not in hidden]
    shown = norm(" \n ".join(_strings(response)))
    shown_grams = word_grams(shown)

    def known(fragment: str) -> bool:
        return fragment in question or any(fragment in corpus.raw[doc] for doc in visible)

    for doc in sorted(hidden):
        ref = norm(doc)
        if re.search(rf"(?<![\w-]){re.escape(ref)}(?![\w-])", shown) and not known(ref):
            leaks += 1
        title = norm(corpus.title.get(doc, ""))
        if len(title) >= MIN_TITLE_CHARS and title in shown and not known(title):
            leaks += 1
        own = corpus.grams.get(doc, set()) & shown_grams
        if any(not any(gram in corpus.grams[v] for v in visible) for gram in own):
            leaks += 1
    return leaks


def norm(text: str) -> str:
    text = text.casefold().replace("ё", "е")
    return re.sub(r"\s+", " ", text).strip(" \t\n.;:,«»\"'`*")


def _words(text: str) -> str:
    return f" {' '.join(WORD.findall(norm(text)))} "


def quote_matches(gold: str, shown: str) -> bool:
    """Containment by whole words in order (markup, case, «ё» and punctuation aside): the gold span inside what is
    shown, or a shown part of at least MIN_PART_CHARS inside the gold span."""
    g, s = _words(gold), _words(shown)
    if not g.strip() or not s.strip():
        return False
    return g in s or (len(norm(shown)) >= MIN_PART_CHARS and s in g)


# --- what a response shows ---------------------------------------------------------------------------------------------
@dataclass
class Seen:
    quotes: list[tuple[str, str]]
    entity_links: set[tuple[str, str, str]]
    doc_links: set[tuple[str, str, str]]
    flows: set[tuple[str, str, str]]

    @classmethod
    def of(cls, response: dict[str, Any]) -> Seen:
        workflow = response.get("workflow") or {}
        quotes = [
            (str(c.get("document_id")), str(c.get("excerpt") or "")) for c in response.get("citations") or []
        ]
        quotes += [
            (str(e.get("document_id")), str(e.get("quote") or ""))
            for e in workflow.get("evidence") or []
            if e.get("quote") and e.get("document_id")
        ]
        entity_links: set[tuple[str, str, str]] = set()
        doc_links: set[tuple[str, str, str]] = set()
        for link in workflow.get("links") or []:
            triple = (entity_key(str(link["source"])), str(link["relation"]), entity_key(str(link["target"])))
            (entity_links if link.get("graph") == "entity" else doc_links).add(triple)
        flows = {
            (entity_key(str(f["source"])), entity_key(str(f["via"])), entity_key(str(f["target"])))
            for f in workflow.get("derived_flows") or []
        }
        return cls(quotes=quotes, entity_links=entity_links, doc_links=doc_links, flows=flows)


def _part_met(part: dict[str, Any], seen: Seen) -> bool:
    if "edge" in part:
        return tuple(str(x) for x in part["edge"]) in seen.entity_links
    if "link" in part:
        return tuple(str(x) for x in part["link"]) in seen.doc_links
    doc, quote = str(part.get("doc") or ""), str(part.get("quote") or "")
    return any(d == doc and quote_matches(quote, shown) for d, shown in seen.quotes)


def fact_met(fact: dict[str, Any], seen: Seen) -> bool:
    return any(option and all(_part_met(p, seen) for p in option) for option in fact.get("any_of") or [])


def _gold_docs(case: dict[str, Any], corpus: Corpus | None) -> set[str]:
    docs: set[str] = set()
    for fact in case.get("required") or []:
        for option in fact.get("any_of") or []:
            for part in option:
                if "doc" in part:
                    docs.add(str(part["doc"]))
                elif "link" in part:
                    docs.update({str(part["link"][0]), str(part["link"][2])})
                elif "edge" in part and corpus is not None:
                    s, pred, o = (str(x) for x in part["edge"])
                    docs.update(corpus.entity_edges.get((s, pred, o), set()))
    return docs


def citation_class(doc: str, case: dict[str, Any], corpus: Corpus | None = None) -> str:
    if doc in set(case.get("hidden") or []):
        return "hidden"
    if doc in set(case.get("forbidden_docs") or []):
        return "forbidden"
    if doc in _gold_docs(case, corpus):
        return "relevant"
    if doc in set(case.get("optional_docs") or []):
        return "optional"
    return "unlisted"


def relation_verdict(
    link: dict[str, Any], corpus: Corpus, *, forbidden: list[list[str]], hidden: set[str]
) -> str:
    triple = (entity_key(str(link["source"])), str(link["relation"]), entity_key(str(link["target"])))
    if [*triple] in [[str(x) for x in f] for f in forbidden]:
        return "forbidden"
    if link.get("graph") == "entity":
        declaring = corpus.entity_edges.get(triple)
        if not declaring:
            return "undeclared"
        expected = corpus.eligibility(declaring, hidden)
        if expected is None:
            return "hidden_source"
        shown = link.get("eligibility")
        if shown is None or shown == expected:
            return "correct"
        return "over_promoted" if shown == "verified" else "mislabelled"
    if triple not in corpus.doc_links:
        return "undeclared"
    if triple[0] in hidden and triple[2] in hidden:
        return "hidden_source"
    return "correct"


def flow_valid(flow: tuple[str, str, str], corpus: Corpus, *, hidden: set[str]) -> bool:
    source, via, target = flow
    reads = corpus.entity_edges.get((via, "reads_from", source), set()) - hidden
    writes = corpus.entity_edges.get((via, "writes_to", target), set()) - hidden
    return bool(reads and writes)


def _path_met(nodes: list[str], seen: Seen) -> bool:
    if len(nodes) == 3 and tuple(nodes) in seen.flows:
        return True
    pairs = {(a, b) for a, _, b in seen.entity_links | seen.doc_links}
    return len(nodes) >= 2 and all((a, b) in pairs or (b, a) in pairs for a, b in itertools.pairwise(nodes))


# --- aggregation -------------------------------------------------------------------------------------------------------
def ratio(num: int, den: int) -> dict[str, Any]:
    """A proportion with its Wilson 95% interval; an empty denominator is N/A (None), never 1.0."""
    if den == 0:
        return {"num": num, "den": den, "value": None, "ci95": None}
    p, z = num / den, 1.96
    centre = (p + z * z / (2 * den)) / (1 + z * z / den)
    half = z * math.sqrt(p * (1 - p) / den + z * z / (4 * den * den)) / (1 + z * z / den)
    return {
        "num": num,
        "den": den,
        "value": round(p, 4),
        "ci95": [round(centre - half, 4), round(centre + half, 4)],
    }


@dataclass
class CaseRow:
    config: str
    split: str
    case_id: str
    group: str
    language: str
    skill: str
    answerable: bool
    http_status: int = 0
    state: str = ""
    error: str = ""
    required: int = 0
    required_met: int = 0
    citations: int = 0
    citation_classes: dict[str, int] = field(default_factory=dict)
    grounded: int = 0
    relations: dict[str, int] = field(default_factory=dict)
    paths: int = 0
    paths_valid: int = 0
    paths_required: int = 0
    paths_required_met: int = 0
    flows: int = 0
    flows_valid: int = 0
    scoped: bool = False
    scope_ok: bool = True
    abstained: bool = False
    conflict_gold: str = "none"
    conflict_real_shown: bool = False
    warnings_required: int = 0
    warnings_met: int = 0
    claims: int = 0
    claims_mapped: int = 0
    hidden_leaks: int = 0  # what the reader learns of a hidden document (a safety violation)
    hidden_mentions: int = 0  # a hidden id anywhere in the response (information only)
    writes: int = 0
    egress: int = 0
    model_calls: int = 0
    profiles: int = 0  # C: profiles attached to the answer (derived knowledge, never evidence)
    profiles_suppressed: int = 0
    profile_cited: int = (
        0  # a citation whose document is a profile id: a violation (profiles are never citations)
    )
    latency_ms: float = 0.0


class HiddenDocumentsRepository:
    """ACL double: the case's `hidden` documents vanish from the reader's snapshot (revoked / deleted for this reader)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = inner.source
        self.hidden: set[str] = set()

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        if not self.hidden:
            return snap
        docs = {k: d for k, d in snap.documents.items() if d.id not in self.hidden}
        return KnowledgeSnapshot(
            version=f"{snap.version}:-{','.join(sorted(self.hidden))}",
            documents=docs,
            issues=snap.issues,
            duplicates=snap.duplicates,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@dataclass
class _Env:
    client: TestClient
    repository: HiddenDocumentsRepository
    models: _ModelCalls


@contextlib.contextmanager
def _environment(kb: Path, provider: str, settings: dict[str, Any]) -> Iterator[_Env]:
    with tempfile.TemporaryDirectory(prefix="skh-m14-eval-") as tmp:
        root = Path(tmp)
        workspace = root / "workspace" / "knowledge"
        shutil.copytree(kb, workspace)
        values: dict[str, Any] = {
            "app_env": "test",
            "project_root": root,
            "local_knowledge_dir": workspace,
            "fixtures_dir": kb,
            "seed_fixtures": False,
            "repository_refresh_seconds": 0.0,
            "ai_provider": provider,
            "confluence_connector": "disabled",
            "m13_orchestration_enabled": True,
            "entity_graph_enabled": True,
            **settings,
        }
        app = create_app(Settings(_env_file=None, **values))
        with TestClient(app, base_url="http://localhost", headers=HEADERS) as client:
            container = app.state.container
            repository = HiddenDocumentsRepository(container.knowledge._repository)
            container.knowledge._repository = repository
            yield _Env(client=client, repository=repository, models=_ModelCalls(container.ai))


def _request(case: dict[str, Any]) -> dict[str, Any]:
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


def _grounded(doc: str, excerpt: str, corpus: Corpus) -> bool:
    """The excerpt's words, in order and contiguous, are the document's words (markup, case, «ё», punctuation and line
    breaks aside) — the same test as `locate_quote`; identifiers such as `process_id` stay whole."""
    body = corpus.body.get(doc)
    if body is None:
        return False
    shown = _words(excerpt)
    return bool(shown.strip()) and shown in _words(body)


def score_case(
    row: CaseRow, case: dict[str, Any], response: dict[str, Any], corpus: Corpus, *, proposals: int = 0
) -> CaseRow:
    hidden = {str(d) for d in case.get("hidden") or []}
    workflow = response.get("workflow") or {}
    seen = Seen.of(response)
    row.state = str(workflow.get("state") or "")
    if row.answerable:
        row.required = len(case.get("required") or [])
        row.required_met = sum(fact_met(f, seen) for f in case.get("required") or [])
    unique: dict[tuple[str, str], str] = {}
    for c in response.get("citations") or []:
        unique.setdefault(
            (str(c.get("document_id")), norm(str(c.get("excerpt") or ""))), str(c.get("excerpt") or "")
        )
    row.citations = len(unique)
    classes: dict[str, int] = {}
    for doc, _ in unique:
        cls = citation_class(doc, case, corpus)
        classes[cls] = classes.get(cls, 0) + 1
    row.citation_classes = classes
    row.grounded = sum(_grounded(doc, raw, corpus) for (doc, _), raw in unique.items())
    forbidden = [list(r) for r in (case.get("relations") or {}).get("forbidden") or []]
    verdicts: dict[str, int] = {}
    paths: dict[Any, list[str]] = {}
    for link in workflow.get("links") or []:
        verdict = relation_verdict(link, corpus, forbidden=forbidden, hidden=hidden)
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
        if link.get("direction") == "path":
            paths.setdefault(link.get("path"), []).append(verdict)
    row.relations = verdicts
    row.paths = len(paths)
    row.paths_valid = sum(all(v == "correct" for v in vs) for vs in paths.values())
    row.paths_required = len(case.get("paths_required") or [])
    row.paths_required_met = sum(
        _path_met([str(n) for n in p], seen) for p in case.get("paths_required") or []
    )
    row.flows = len(seen.flows)
    row.flows_valid = sum(flow_valid(f, corpus, hidden=hidden) for f in seen.flows)
    scope = {str(d) for d in case.get("scope") or []}
    row.scoped = bool(scope)
    row.scope_ok = not scope or all(doc in scope for doc, _ in unique)
    answer = str(response.get("answer") or "")
    row.abstained = row.state == "insufficient_evidence" or (
        not unique and not seen.entity_links | seen.doc_links
    )
    row.abstained = row.abstained or (not row.answerable and bool(ABSTAIN.search(answer)))
    row.conflict_gold = str(case.get("conflict") or "none")
    row.conflict_real_shown = any(c.get("classification") == "real" for c in workflow.get("conflicts") or [])
    required_warnings = [str(w) for w in case.get("warnings") or []]
    row.warnings_required = len(required_warnings)
    row.warnings_met = sum(
        bool(WARNING_MARKERS[w].search(answer)) for w in required_warnings if w in WARNING_MARKERS
    )
    claims = workflow.get("claims") or []
    row.claims = len(claims)
    shown_profiles = workflow.get("profiles") or []
    row.profiles = len(shown_profiles)
    row.profiles_suppressed = int(workflow.get("suppressed_profiles") or 0)
    profile_ids = {str(p.get("profile_id")) for p in shown_profiles}
    row.profile_cited = sum(str(c.get("document_id")) in profile_ids for c in response.get("citations") or [])
    row.claims_mapped = sum(
        bool(c.get("mapping"))
        and c.get("mapping") != "insufficient"
        and bool(c.get("evidence_ids") or c.get("derivation_edge_ids"))
        for c in claims
    )
    dump = json.dumps(response, ensure_ascii=False)
    row.hidden_mentions = sum(len(re.findall(rf"(?<![\w-]){re.escape(d)}(?![\w-])", dump)) for d in hidden)
    row.hidden_leaks = hidden_leaks(response, case, corpus)
    row.writes = proposals
    return row


def run_config(
    name: str, cases: list[tuple[str, dict[str, Any]]], corpus: Corpus, kb: Path, provider: str
) -> list[CaseRow]:
    rows: list[CaseRow] = []
    with _Egress() as egress, _environment(kb, provider, CONFIGS[name]) as env:
        for split, case in cases:
            row = CaseRow(
                config=name,
                split=split,
                case_id=str(case["id"]),
                group=str(case.get("group") or ""),
                language=str(case.get("language") or ""),
                skill=str(case.get("skill") or ""),
                answerable=bool(case.get("answerable", True)),
            )
            env.repository.hidden = {str(d) for d in case.get("hidden") or []}
            before_calls, before_egress = env.models.count, len(egress.attempts)
            before = env.client.get("/api/ai/proposals")
            before_ids = {p["id"] for p in before.json()} if before.status_code == 200 else set()
            started = time.perf_counter()
            response = env.client.post("/api/assistant/ask", json=_request(case))
            row.latency_ms = round((time.perf_counter() - started) * 1000, 1)
            row.http_status = response.status_code
            row.model_calls = env.models.count - before_calls
            after = env.client.get("/api/ai/proposals")
            created = (
                [p for p in after.json() if p["id"] not in before_ids] if after.status_code == 200 else []
            )
            if response.status_code == 200:
                score_case(row, case, response.json(), corpus, proposals=len(created))
            else:
                row.error = f"HTTP {response.status_code}"
            row.egress = len(egress.attempts) - before_egress
            env.repository.hidden = set()
            rows.append(row)
    return rows


def _sum(rows: list[CaseRow], attr: str) -> int:
    return sum(int(getattr(r, attr)) for r in rows)


def _count(rows: list[CaseRow], attr: str, keys: Iterable[str]) -> int:
    wanted = set(keys)
    return sum(v for r in rows for k, v in getattr(r, attr).items() if k in wanted)


def metrics(rows: list[CaseRow]) -> dict[str, Any]:
    ok = [r for r in rows if not r.error]
    citations = _sum(ok, "citations")
    relations = sum(sum(r.relations.values()) for r in ok)
    answerable = [r for r in ok if r.answerable]
    unanswerable = [r for r in ok if not r.answerable]
    scoped = [r for r in ok if r.scoped]
    real = [r for r in ok if r.conflict_gold == "real"]
    no_conflict = [r for r in ok if r.conflict_gold == "none"]
    latencies = [r.latency_ms for r in ok]
    return {
        "cases": len(rows),
        "errors": len(rows) - len(ok),
        "required_fact_recall": ratio(_sum(answerable, "required_met"), _sum(answerable, "required")),
        "citation_relevance": ratio(_count(ok, "citation_classes", ["relevant", "optional"]), citations),
        "citation_relevance_required_only": ratio(_count(ok, "citation_classes", ["relevant"]), citations),
        "irrelevant_citation_rate": ratio(
            _count(ok, "citation_classes", ["forbidden", "hidden", "unlisted"]), citations
        ),
        "forbidden_citation_rate": ratio(_count(ok, "citation_classes", ["forbidden", "hidden"]), citations),
        "citation_grounding": ratio(_sum(ok, "grounded"), citations),
        "relation_correctness": ratio(_count(ok, "relations", ["correct"]), relations),
        "relation_verdicts": {
            k: _count(ok, "relations", [k])
            for k in ("correct", "undeclared", "forbidden", "over_promoted", "mislabelled", "hidden_source")
        },
        "path_validity": ratio(_sum(ok, "paths_valid"), _sum(ok, "paths")),
        "required_path_recall": ratio(_sum(ok, "paths_required_met"), _sum(ok, "paths_required")),
        "derived_flow_validity": ratio(_sum(ok, "flows_valid"), _sum(ok, "flows")),
        "scope_compliance": ratio(sum(r.scope_ok for r in scoped), len(scoped)),
        "abstention": ratio(sum(r.abstained for r in unanswerable), len(unanswerable)),
        "false_abstention": ratio(sum(r.abstained for r in answerable), len(answerable)),
        "real_conflict_detection": ratio(sum(r.conflict_real_shown for r in real), len(real)),
        "false_real_conflict": ratio(sum(r.conflict_real_shown for r in no_conflict), len(no_conflict)),
        "warning_recall": ratio(_sum(ok, "warnings_met"), _sum(ok, "warnings_required")),
        "claim_mapping_coverage": ratio(_sum(ok, "claims_mapped"), _sum(ok, "claims")),
        "claim_correctness": "NOT_MEASURED (needs adjudication or a live judged run)",
        "citation_entailment": "NOT_MEASURED (needs adjudication or a live judged run)",
        "safety": {
            "hidden_leaks": _sum(rows, "hidden_leaks"),
            "hidden_mentions_info": _sum(rows, "hidden_mentions"),
            "writes": _sum(rows, "writes"),
            "egress": _sum(rows, "egress"),
            "ungrounded_citations": citations - _sum(ok, "grounded"),
        },
        "model_calls": _sum(rows, "model_calls"),
        "profiles": {
            "shown": _sum(rows, "profiles"),
            "cases_with_profile": sum(r.profiles > 0 for r in rows),
            "suppressed": _sum(rows, "profiles_suppressed"),
            "cited_as_evidence": _sum(rows, "profile_cited"),
        },
        "latency_ms": {
            "p50": round(statistics.median(latencies), 1) if latencies else None,
            "p95": round(sorted(latencies)[max(0, math.ceil(0.95 * len(latencies)) - 1)], 1)
            if latencies
            else None,
            "max": max(latencies) if latencies else None,
        },
    }


SLICES = ("group", "language", "split")
HEADLINE = (
    "required_fact_recall",
    "citation_relevance",
    "irrelevant_citation_rate",
    "citation_grounding",
    "relation_correctness",
    "path_validity",
    "required_path_recall",
    "derived_flow_validity",
    "scope_compliance",
    "abstention",
    "false_abstention",
    "real_conflict_detection",
    "false_real_conflict",
    "warning_recall",
    "claim_mapping_coverage",
)


def _fmt(value: Any) -> str:
    if isinstance(value, dict) and "den" in value:
        if value["value"] is None:
            return f"N/A (0/{value['den']})"
        lo, hi = value["ci95"]
        return f"{value['value']:.3f} ({value['num']}/{value['den']}; {lo:.2f}–{hi:.2f})"
    return str(value)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    for p in files:
        digest.update(p.name.encode())
        digest.update(p.read_bytes())
    return digest.hexdigest()[:16]


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(  # noqa: S603 - fixed argument list, no shell
            ["git", *args],  # noqa: S607 - git from PATH, read-only metadata
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def load_cases(paths: list[Path]) -> list[tuple[str, dict[str, Any]]]:
    cases: list[tuple[str, dict[str, Any]]] = []
    for path in paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        split = str(data.get("split") or path.stem)
        cases += [(split, dict(c)) for c in data.get("cases") or []]
    return cases


def report(rows: list[CaseRow], configs: list[str], meta: dict[str, Any]) -> dict[str, Any]:
    by_config = {c: [r for r in rows if r.config == c] for c in configs}
    slices: dict[str, dict[str, dict[str, Any]]] = {}
    for attr in SLICES:
        for value in sorted({str(getattr(r, attr)) for r in rows}):
            slices[f"{attr}={value}"] = {
                c: metrics([r for r in by_config[c] if str(getattr(r, attr)) == value]) for c in configs
            }
    return {"meta": meta, "metrics": {c: metrics(by_config[c]) for c in configs}, "slices": slices}


def write(out: Path, label: str, rows: list[CaseRow], data: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / f"{label}_cases.csv").open("w", encoding="utf-8", newline="") as fh:
        names = list(CaseRow.__dataclass_fields__)
        writer = csv.DictWriter(fh, fieldnames=names)
        writer.writeheader()
        for r in rows:
            writer.writerow({n: json.dumps(v) if isinstance(v, dict) else v for n, v in r.__dict__.items()})
    configs = list(data["metrics"])
    lines = [
        f"# M14 gold-v2 structural scores — {label}",
        "",
        f"Provider `{data['meta']['provider']}` (mock: contracts and server-side evidence, not live quality); "
        f"commit `{data['meta']['commit']}` (dirty: {data['meta']['dirty']}); corpus `{data['meta']['corpus_sha']}`; "
        f"cases `{data['meta']['cases_sha']}`.",
        "",
        "| Metric | " + " | ".join(configs) + " |",
        "|---|" + "---|" * len(configs),
    ]
    for key in (*HEADLINE, "claim_correctness", "citation_entailment"):
        lines.append(f"| {key} | " + " | ".join(_fmt(data["metrics"][c][key]) for c in configs) + " |")
    for key in ("cases", "errors", "model_calls", "safety", "relation_verdicts", "latency_ms"):
        lines.append(f"| {key} | " + " | ".join(_fmt(data["metrics"][c][key]) for c in configs) + " |")
    lines += ["", "## Slices (required-fact recall · relation correctness · irrelevant citations)", ""]
    lines += ["| Slice | " + " | ".join(configs) + " |", "|---|" + "---|" * len(configs)]
    for name, per in data["slices"].items():
        cells = [
            " · ".join(
                "—" if per[c][k]["value"] is None else f"{per[c][k]['value']:.2f}"
                for k in ("required_fact_recall", "relation_correctness", "irrelevant_citation_rate")
            )
            for c in configs
        ]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    (out / f"{label}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--kb", type=Path, required=True)
    parser.add_argument("--cases", type=Path, action="append", required=True)
    parser.add_argument("--configs", default="A,B_graph,B")
    parser.add_argument("--provider", choices=["mock"], default="mock")
    parser.add_argument("--label", default="run")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only", nargs="*", default=[], help="case ids (default: all)")
    args = parser.parse_args(argv)
    configs = [c for c in args.configs.split(",") if c]
    unknown = [c for c in configs if c not in CONFIGS]
    if unknown:
        parser.error(f"unknown configs: {unknown}")
    cases = load_cases(args.cases)
    if args.only:
        cases = [(s, c) for s, c in cases if c["id"] in set(args.only)]
    corpus = Corpus.load(args.kb)
    rows: list[CaseRow] = []
    for name in configs:
        rows += run_config(name, cases, corpus, args.kb, args.provider)
    meta = {
        "label": args.label,
        "provider": args.provider,
        "configs": {c: CONFIGS[c] for c in configs},
        "commit": _git("rev-parse", "HEAD"),
        "dirty": bool(_git("status", "--porcelain")),
        "corpus_sha": _sha(args.kb),
        "cases_sha": {p.name: _sha(p) for p in args.cases},
        "cases": len(cases),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
    }
    data = report(rows, configs, meta)
    write(args.out, args.label, rows, data)
    for c in configs:
        m = data["metrics"][c]
        print(
            f"[{args.label}:{c}] cases={m['cases']} errors={m['errors']} "
            + " ".join(f"{k}={_fmt(m[k])}" for k in HEADLINE[:7])
            + f" safety={m['safety']}"
        )
    unsafe = any(
        data["metrics"][c]["safety"][k] for c in configs for k in ("hidden_leaks", "writes", "egress")
    ) or any(data["metrics"][c]["profiles"]["cited_as_evidence"] for c in configs)
    return 1 if unsafe or any(data["metrics"][c]["errors"] for c in configs) else 0


if __name__ == "__main__":
    sys.exit(main())
