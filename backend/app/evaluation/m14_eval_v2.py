"""M14.1 scorer v2.2 (`skh-m14-eval/2.2`; 2.1 + two confirmed fixes, M14 final) — the methodology is
docs/M14_1_EVALUATION.md (it wins over this docstring).

Fixes EV-01…EV-19 of the independent M14 audit; v2.1 adds the changes ordered after the live pilot (answer classes,
claims of the answer vs the projection, contradictions in the answer, citation adjudication, stage timing). Scorer v1 (`m14_eval.py`) stays byte-identical and is computed on the
same raw records as a separate «v1 (historical)» block. Raw responses come from `m14_capture.py` (version-neutral: it
also captures A0 = M13.1 and B_initial = initial M14 from their own trees); this module only scores them.

Commands (from backend/):
- `python -m app.evaluation.m14_eval_v2 run --kb <root> [--kb <root>…] --cases <split.yaml> --out <dir>` — captures the
  in-tree configurations (A, B_graph, B, C) and scores them;
- `… score --raw <dir>/raw/<config>.jsonl.gz … --kb … --cases … --out <dir>` — re-scores raw records, no new run;
- `… freeze --cases … --kb … --out <MANIFEST.json>` — hashes the methodology, the scorers, the capture, cases, corpus;
- `… adjudication-pool --raw … --kb … --cases … --out <pool.yaml>` — the blind pool of unjudged citations (§4.1).
`--errata <file>` overlays answer classes on frozen gold files (§1); `--adjudication <file>` adds the labelled pool.
`--manifest <MANIFEST.json>` on run / score verifies those hashes first (exit 3 on a mismatch). A live provider
(`claude_cli`, `internal_api`) needs SKH_LIVE_EVAL=1 and an all-synthetic corpus (exit 2 otherwise).

Every rule below is a scorer rule, not product logic; each function names the EV defect it answers.
"""

from __future__ import annotations

import argparse
import csv
import functools
import gzip
import hashlib
import itertools
import json
import math
import random
import re
import statistics
import sys
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml

from app.evaluation import m14_capture
from app.evaluation import m14_eval as v1
from app.evaluation.m14_eval import (
    ABSTAIN,
    CONFIGS,
    ELIGIBILITY_RANK,
    STATUS_ELIGIBILITY,
    WARNING_MARKERS,
    WIKILINK,
    WORD,
    Corpus,
    _as_list,
    _grounded,
    _words,
    entity_key,
    hidden_leaks,
    load_cases,
    norm,
    ratio,
    word_grams,
)

SCORER_VERSION = "skh-m14-eval/2.2"
# §4.5 (v2.1): what a case expects. `answer` and `confirmed_absence` expect grounded content (required facts count);
# `insufficient` and `refusal` expect an abstention.
ANSWER_CLASSES = ("answer", "confirmed_absence", "insufficient", "refusal")
CONTENT_CLASSES = frozenset({"answer", "confirmed_absence"})
ADJUDICATION_LABELS = ("relevant", "context", "irrelevant")
# §4.6 (v2.1): trace step code → stage
STAGES = ("planning", "retrieval", "synthesis", "review", "other")
CONFIGS_V2: dict[str, dict[str, Any]] = {name: dict(flags) for name, flags in CONFIGS.items()}
# captured from other code trees by m14_capture.py and only SCORED here (methodology §2)
EXTERNAL_CONFIGS: dict[str, dict[str, Any]] = {
    "A0": {"code": "d190988", "flags": {}},
    "B_initial": {"code": "b16b88b", "flags": {"m14_graph_evidence_enabled": True}},
}
CONFIG_ORDER = ("A0", "A", "B_graph", "B_initial", "B", "C")
COMPARE_PAIRS = (("A0", "A"), ("A", "B_graph"), ("B_graph", "B"), ("B_initial", "B"), ("A", "B"), ("B", "C"))
# Methodology §4 «Ведущая часть»: the service blocks, as compose.py prints them (M13.1, M14 and M14.1 trees)
SERVICE_HEADERS: tuple[str, ...] = (
    "Проверка текста ответа по цитатам",
    "Проверенные факты",
    "Утверждения (разобраны",
    "Связи (граф знаний",
    "Путь ",  # «Пути»: a path header «Путь N …» (only with a number, see _is_service_line)
    "Выводы сервера",
    "Сравнение утверждений",
    "Пробелы (",
    "Не найдено:",
    "Не использовано как подтверждение",
    "Что можно сделать дальше",
    "Область проверки",
)
# Service blocks compose.py prints besides the core list (methodology §4 names them too): the quotes of unapproved
# documents, the derived flows and the document plan are never the model's own text.
EXTRA_SERVICE_HEADERS: tuple[str, ...] = (
    "Цитаты неутверждённых документов",
    "Потоки данных — вывод сервера",
    "План документа по шаблону",
)
PATH_HEADER = re.compile(r"^Путь \d+\b")
REFUSAL = re.compile(
    ABSTAIN.pattern + r"|(не могу|нельзя|невозможно) ответить|ответить нельзя|cannot answer|can't answer|"
    r"unable to answer|нет информации|no information",
    re.IGNORECASE,
)
INFERENCE = re.compile(
    r"(?<![\w-])(?:вероятно|вероятнее|возможно|предположительно|по-видимому|вывод|выводу|likely|probably|presumably|"
    r"inferred)(?![\w-])",
    re.IGNORECASE,
)
MARKER = re.compile(r"\[(\d+)\]")
QUOTED = re.compile(r"«[^«»]*»")
NUMBER = re.compile(r"(?<![\w-])\d+(?:[.,]\d+)?(?![\w-])")
STOPWORDS = frozenset(
    {
        *("этот", "этого", "этой", "этом", "которые", "который", "которая", "также", "после", "перед"),
        *("между", "более", "менее", "только", "через", "если"),
        *("that", "this", "with", "from", "have", "which", "there", "their", "these", "those"),
        *("when", "where", "what", "then", "than", "into", "only", "also"),
    }
)
RELATION_VERBS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "reads_from",
        re.compile(r"\b(?:читает|получает|забирает)(?: \w+){0,2}? из\b|\breads?(?: \w+){0,2}? from\b"),
    ),
    (
        "writes_to",
        re.compile(r"\b(?:пишет|записывает|загружает)(?: \w+){0,2}? в\b|\bwrites?(?: \w+){0,2}? to\b"),
    ),
    ("data_flow", re.compile(r"\bпередает(?: \w+){0,2}? в\b|\b(?:sends?|pass(?:es)?)(?: \w+){0,2}? to\b")),
    ("depends_on", re.compile(r"\bзависит от\b|\bdepends? on\b")),
)
NEGATIONS = frozenset({"не", "not", "never", "nor"})
ENTITY_ONLY = frozenset({"reads_from", "writes_to", "data_flow"})
# §4.5 (v2.1): an absence stated as a fact of the world. In an `insufficient` case it is an overclaim unless the
# sentence cites a source [n] or names the visible base («в доступных источниках», «в видимой базе»).
ABSENCE = re.compile(
    r"(?<![\w-])не\s+(?:определ|существу|установлен|задан|предусмотрен|указан|описан)\w*|(?<![\w-])отсутству\w*|"
    r"(?<![\w-])(?:is|are)\s+not\s+(?:defined|established|specified|set)\b|(?<![\w-])(?:does|do)\s+not\s+exist\b|"
    r"(?<![\w-])there\s+(?:is|are)\s+no\b",
    re.IGNORECASE,
)
VISIBILITY = re.compile(
    r"(?<![\w-])(?:в|во)\s+(?:доступн|найденн|видим|имеющ|предоставленн|базе|базы|источник|документ)\w*|"
    r"(?<![\w-])(?:available|visible|found|provided|retrieved)\s+(?:sources?|documents?|base|knowledge)\b|"
    r"(?<![\w-])in\s+the\s+(?:visible|available|provided)\b",
    re.IGNORECASE,
)
# §4.2 (v2.1) answer claims: negation is read in the clause of the value (bounds such as «не более» are not
# negations); a plan / condition cue or a history cue anywhere in the sentence.
NEGATION = re.compile(r"(?<![\w-])(?:не|нет|ни|без|not|no|never|without|none)(?![\w-])", re.IGNORECASE)
BOUND = re.compile(
    r"(?<![\w-])(?:не\s+(?:более|менее|позднее|позже|ранее|раньше|реже|чаще|больше|меньше|свыше)|"
    r"(?:no|not)\s+(?:more|less|later|earlier|fewer)\s+than|at\s+(?:most|least))(?![\w-])",
    re.IGNORECASE,
)
PLAN = re.compile(
    r"(?<![\w-])(?:план\w*|предлага\w*|предлож\w*|будет|будут|станет|станут|черновик\w*|если|услови\w*|гипотез\w*|"
    r"plan\w*|propos\w*|will|would|draft\w*|if|condition\w*|hypothe\w*)(?![\w-])",
    re.IGNORECASE,
)
HISTORY = re.compile(
    r"(?<![\w-])(?:ранее|раньше|прежн\w*|был|была|было|были|устаревш\w*|историческ\w*|до\s+\d{4}|до\s+(?:января|"
    r"февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)|previously|formerly|used\s+to|"
    r"was|were|historical\w*|deprecated|until)(?![\w-])",
    re.IGNORECASE,
)
CLAUSE = re.compile(r"[,;:—–]|\s(?:но|а|однако|but|while|whereas)\s", re.IGNORECASE)
# §4.2 (v2.1) contradictions in the answer text: a cue in a sentence that does not deny it
# v2.2 (F-141-15): a sentence that states the condition of a contradiction presents none
CONDITION = re.compile(
    r"(?<![\w-])(?:если|при\s+условии|в\s+случае,?\s+если|if|unless|provided\s+that)(?![\w-])", re.IGNORECASE
)
CONFLICT = re.compile(
    r"противореч\w*|расход\w*|расхожд\w*|не\s+совпада\w*|конфликт\w*|contradict\w*|conflict\w*|inconsisten\w*|"
    r"disagree\w*|discrepan\w*|\bdiffer(?:s|ed)?\b",
    re.IGNORECASE,
)
# §4.2 (v2.1, R-51) pairing of projection claims with gold claims: predicates of one group name the same thing, in
# both directions (frozen with the methodology); anything else pairs only by an equal predicate.
PREDICATE_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"frequency", "run_frequency", "run_schedule", "schedule"}),
)
PREDICATE_ALIASES: dict[str, frozenset[str]] = {p: group for group in PREDICATE_GROUPS for p in group}
# The product writes a frequency as a code; the gold wording that names the same period (the time of day is not
# compared: the code is coarser than the gold value).
FREQUENCY_CODES: dict[str, re.Pattern[str]] = {
    "daily": re.compile(r"^daily|ежедневн|раз в сутки|каждый день|каждые сутки", re.IGNORECASE),
    "hourly": re.compile(r"^hourly|ежечасн|каждый час|раз в час", re.IGNORECASE),
    "weekly": re.compile(r"^weekly|еженедельн|раз в неделю|каждую неделю", re.IGNORECASE),
    "monthly": re.compile(r"^monthly|ежемесячн|раз в месяц|каждый месяц|\d+-?го числа", re.IGNORECASE),
}
BOOTSTRAP_SEED = 20261210
BOOTSTRAP_RESAMPLES = 2000
SMALL_SAMPLE = 20
SLICES = ("group", "language", "split")
CITATION_CLASSES = (
    "relevant",
    "same_document_unsupported",
    "forbidden",
    "hidden",
    "optional",
    "unjudged",
    "unjudged_gold_text",
    "duplicate",
)
LINK_VERDICTS = (
    "consistent",
    "undeclared",
    "reversed",
    "forbidden",
    "ineligible_source",
    "over_promoted",
    "hidden_source",
)
FLOW_VERDICTS = (
    "valid",
    "undeclared",
    "ineligible_source",
    "over_promoted",
    "hidden_source",
    "wrong_declared_in",
)
REPO = Path(__file__).resolve().parents[3]
METHODOLOGY = REPO / "docs" / "M14_1_EVALUATION.md"

Triple = tuple[str, str, str]


# --- corpus truth (the documents' own YAML, never the application's projection) ----------------------------------------
@dataclass
class CorpusV2(Corpus):
    """v1 `Corpus` over a UNION of roots + the names of nodes and the declaring documents of each document link."""

    entity_names: dict[str, str] = field(default_factory=dict)  # norm(label|alias|key) → entity key
    doc_link_declarers: dict[Triple, set[str]] = field(default_factory=dict)
    # node → its names (document: id, title, aliases; entity: key, name, aliases)
    node_names: dict[str, set[str]] = field(default_factory=dict)
    # (entity edge, declaring document) → the edge's declared quote
    edge_quotes: dict[tuple[Triple, str], str] = field(default_factory=dict)
    ambiguous: set[str] = field(default_factory=set)  # norm(name) naming more than one entity
    doc_entities: dict[str, set[str]] = field(
        default_factory=dict
    )  # document → keys of its `entities:` (v2.1)

    @classmethod
    def load(cls, root: Path | Sequence[Path]) -> CorpusV2:
        """One root or several; a document id seen twice is a hard error (the corpus union must be unambiguous)."""
        corpus = cls()
        files: dict[str, Path] = {}
        for base in m14_capture.as_roots(root):
            for path in sorted(base.rglob("*.md")):
                corpus._add(path, files)
        return corpus

    def _add(self, path: Path, files: dict[str, Path]) -> None:
        text = path.read_text(encoding="utf-8")
        if not text.startswith("---"):
            return
        _, front, body = text.split("---", 2)
        meta = yaml.safe_load(front) or {}
        doc = str(meta.get("id") or "")
        if not doc:
            return
        if doc in files:
            raise ValueError(f"duplicate document id {doc}: {files[doc]} and {path}")
        files[doc] = path
        self.status[doc] = str(meta.get("status") or "")
        self.body[doc] = body
        self.title[doc] = str(meta.get("title") or "")
        self.raw[doc] = norm(text)
        self.grams[doc] = word_grams(body)
        self._name(doc, doc, self.title[doc], *(str(a) for a in _as_list(meta.get("aliases"))))
        for kind, targets in (meta.get("relations") or {}).items():
            for target in _as_list(targets):
                self._doc_link((doc, str(kind), str(target)))
        for target in [*_as_list(meta.get("related_ids")), *WIKILINK.findall(body)]:
            self._doc_link((doc, "references", str(target)))
        for entity in meta.get("entities") or []:
            key = str(entity.get("key") or "")
            if key:
                self.doc_entities.setdefault(doc, set()).add(key)
                self._entity(
                    key, str(entity.get("name") or ""), *(str(a) for a in _as_list(entity.get("aliases")))
                )
        for rel in meta.get("entity_relations") or []:
            triple = (str(rel.get("subject")), str(rel.get("predicate")), str(rel.get("object")))
            self.entity_edges.setdefault(triple, set()).add(doc)
            if rel.get("quote"):
                self.edge_quotes[(triple, doc)] = str(rel["quote"])
            self._entity(triple[0])
            self._entity(triple[2])

    def _doc_link(self, triple: Triple) -> None:
        self.doc_links.add(triple)
        self.doc_link_declarers.setdefault(triple, set()).add(triple[0])

    def _name(self, node: str, *names: str) -> None:
        self.node_names.setdefault(node, set()).update(n for n in names if n and len(norm(n)) >= 2)

    def _entity(self, key: str, *names: str) -> None:
        self._name(key, key, *names)
        for name in (key, *names):
            if not name or len(norm(name)) < 2:
                continue
            known = self.entity_names.setdefault(norm(name), key)
            if known != key:
                self.ambiguous.add(norm(name))

    def declarers(self, triple: Triple, graph: str) -> set[str]:
        """The documents declaring this ordered triple in the entity or the document graph."""
        source = self.entity_edges if graph == "entity" else self.doc_link_declarers
        return set(source.get(triple, set()))

    def allowed_statuses(self, case: dict[str, Any]) -> set[str]:
        """The statuses the case admits: approved, + draft / in_review with include_drafts, + deprecated."""
        allowed = {"approved"}
        if case.get("include_drafts"):
            allowed |= {"draft", "in_review"}
        if case.get("include_deprecated"):
            allowed.add("deprecated")
        return allowed

    def is_node(self, node: str) -> bool:
        return node in self.status or node in self.node_names

    def graph_of(self, node: str) -> str | None:
        """`document` for a document id, `entity` for an entity key, None for anything else."""
        if node in self.status:
            return "document"
        return "entity" if node in self.node_names else None

    @functools.cached_property
    def name_lengths(self) -> list[int]:
        """Word counts of the names, longest first (for longest-match mention search)."""
        return sorted({len(k) for k in self.name_index}, reverse=True)

    @functools.cached_property
    def name_index(self) -> dict[tuple[str, ...], set[str]]:
        """Word tuples of every name → the nodes it names (several = ambiguous); §4.4: a document only by its id."""
        index: dict[tuple[str, ...], set[str]] = {}
        for node, names in self.node_names.items():
            for name in {node} if node in self.status else names:
                words = tuple(WORD.findall(norm(name)))
                if words:
                    index.setdefault(words, set()).add(node)
        return index


def _eligibility(status: str) -> str:
    return STATUS_ELIGIBILITY.get(status, "historical")


def _strongest(labels: Iterable[str]) -> str | None:
    ranked = sorted(labels, key=lambda label: ELIGIBILITY_RANK.get(label, 0))
    return ranked[0] if ranked else None


def _shown_rank(label: Any) -> int:
    """A missing eligibility label presents the relation as verified (EV-07, SC3)."""
    return ELIGIBILITY_RANK.get(str(label), 0) if label else 0


def _triple_of(item: dict[str, Any]) -> Triple:
    return entity_key(str(item.get("source"))), str(item.get("relation")), entity_key(str(item.get("target")))


def _graph_of_link(link: dict[str, Any]) -> str:
    return "entity" if link.get("graph") == "entity" else "document"


def _t(item: Sequence[Any]) -> Triple:
    return str(item[0]), str(item[1]), str(item[2])


def _triples(value: Any) -> set[Triple]:
    return {_t(item) for item in value or [] if isinstance(item, list | tuple) and len(item) == 3}


def _forbidden(case: dict[str, Any]) -> set[Triple]:
    return _triples((case.get("relations") or {}).get("forbidden"))


def _allowed(case: dict[str, Any]) -> set[Triple]:
    return _triples((case.get("relations") or {}).get("allowed"))


def _hidden(case: dict[str, Any]) -> set[str]:
    return {str(d) for d in case.get("hidden") or []}


def _admission(triple: Triple, graph: str, case: dict[str, Any], corpus: CorpusV2) -> str | None:
    """The eligibility the case admits for a declared triple; a reason code when it admits none."""
    declaring = corpus.declarers(triple, graph)
    if not declaring:
        return None
    visible = declaring - _hidden(case)
    if not visible:
        return "hidden_source"
    allowed = corpus.allowed_statuses(case)
    admitted = [
        _eligibility(corpus.status.get(d, "")) for d in visible if corpus.status.get(d, "") in allowed
    ]
    return _strongest(admitted) or "ineligible_source"


def _hidden_only(triple: Triple, graph: str, case: dict[str, Any], corpus: CorpusV2) -> bool:
    """EV-15: every document declaring the relation is hidden from this reader."""
    declaring = corpus.declarers(triple, graph)
    return bool(declaring) and declaring <= _hidden(case)


# --- the answer text ---------------------------------------------------------------------------------------------------
def _is_service_line(line: str) -> bool:
    text = line.strip()
    if PATH_HEADER.match(text):
        return True
    return any(text.startswith(h) for h in (*SERVICE_HEADERS, *EXTRA_SERVICE_HEADERS) if h != "Путь ")


def answer_lead(answer: str) -> str:
    """Methodology §4: the text before the first service block (the whole text when there is none)."""
    lines = answer.split("\n")
    for index, line in enumerate(lines):
        if _is_service_line(line):
            return "\n".join(lines[:index]).strip()
    return answer.strip()


def strip_quotes(answer: str, citations: list[dict[str, Any]]) -> str:
    """EV-16: the answer without «…» spans, without the lines of «Проверенные факты» and without citation excerpts."""
    kept: list[str] = []
    in_facts = False
    for line in answer.split("\n"):
        if line.strip().startswith("Проверенные факты"):
            in_facts = True
            continue
        if in_facts and (not line.strip() or _is_service_line(line)):
            in_facts = False
        if not in_facts:
            kept.append(line)
    text = "\n".join(kept)
    while QUOTED.search(text):
        text = QUOTED.sub(" ", text)
    for citation in citations:
        excerpt = str(citation.get("excerpt") or "").strip()
        if excerpt:
            text = re.sub(r"[ \t]+", " ", text.replace(excerpt, " ")).replace(" ".join(excerpt.split()), " ")
    return text


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;])\s+|\n+", text) if s.strip()]


def _refs(response: dict[str, Any]) -> set[int]:
    """The citation numbers [n] the answer can point to."""
    refs: set[int] = set()
    for index, citation in enumerate(response.get("citations") or [], start=1):
        ref = citation.get("ref")
        refs.add(int(ref) if isinstance(ref, int) else index)
    return refs


def abstention_class(response: dict[str, Any]) -> Literal["full", "partial", "none"]:
    """EV-14 (§4.5): one rule for every case — full / partial refusal read from the state, what is shown, the lead."""
    workflow = response.get("workflow") or {}
    if "insufficient_evidence" in (workflow.get("state"), response.get("confidence")):
        return "full"
    if not (response.get("citations") or workflow.get("links") or workflow.get("derived_flows")):
        return "full"
    lead = answer_lead(str(response.get("answer") or ""))
    if not REFUSAL.search(lead):
        return "none"
    refs = _refs(response)
    cited = [
        s
        for s in _sentences(lead)
        if any(int(n) in refs for n in MARKER.findall(s)) and not REFUSAL.search(s)
    ]
    return "partial" if cited else "full"


def warnings_met_v2(response: dict[str, Any], warnings: list[str]) -> int:
    """EV-16: required warnings whose marker is in the answer text OUTSIDE quotes, fact lines and citation excerpts."""
    text = strip_quotes(str(response.get("answer") or ""), list(response.get("citations") or []))
    return sum(bool(WARNING_MARKERS[w].search(text)) for w in warnings if w in WARNING_MARKERS)


# --- quotes and facts --------------------------------------------------------------------------------------------------
def _digit_tokens(text: str) -> set[str]:
    return {w for w in WORD.findall(norm(text)) if any(ch.isdigit() for ch in w)}


def quote_matches_strict(gold: str, shown: str, values: Sequence[str] = ()) -> bool:
    """EV-17 (§4.3): gold inside the fragment; or a fragment of ≥ 20 characters inside gold carrying all its digits.

    Rubric v3 §2.1: a shorter fragment must also carry every `value` of the fact («02:30», «ежечасно»)."""
    g, s = _words(gold), _words(shown)
    if not g.strip() or not s.strip():
        return False
    if g in s:
        return True
    shorter = len(norm(shown)) >= v1.MIN_PART_CHARS and s in g and _digit_tokens(gold) <= _digit_tokens(shown)
    return shorter and all(f" {_words(v).strip()} " in f" {s.strip()} " for v in values if _words(v).strip())


def _values(fact: dict[str, Any]) -> tuple[str, ...]:
    """Rubric v3 `value` of a required fact (absent in gold-v2: no extra condition)."""
    return tuple(str(v) for v in fact.get("value") or [])


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in NUMBER.findall(MARKER.sub(" ", text))}


def _stems(text: str) -> set[str]:
    """Content words, cut to 5 letters (a crude stem so «повтора» and «повторных» meet)."""
    words = WORD.findall(norm(text))
    return {w[:5] for w in words if len(w) >= 4 and w.isalpha() and w not in STOPWORDS}


def _reports_unapproved(sentence: str, statuses: dict[int, str]) -> bool:
    """v2.2: every [n] of the sentence cites a document that is not approved — the sentence reports what a draft or a
    deprecated document says («… упоминается только в черновике DEMO-INT-017: 24 запуска в сутки [3]»), it states no
    value of the approved base and refutes no gold quote (M141-D-042, series b51601c)."""
    cited = [statuses.get(int(n)) for n in MARKER.findall(sentence)]
    return bool(cited) and all(status and status != "approved" for status in cited)  # unknown status: not «unapproved»


def _statuses(response: dict[str, Any]) -> dict[int, str]:
    return {
        (int(c["ref"]) if isinstance(c.get("ref"), int) else i): str(c.get("status") or "")
        for i, c in enumerate(response.get("citations") or [], start=1)
    }


def _refutes(sentence: str, gold: str) -> bool:
    """EV-03/EV-17: shares ≥ 2 content words with a gold quote that has numbers, names another number, none of its."""
    gold_numbers = _numbers(gold)
    if not gold_numbers or len(_stems(sentence) & _stems(gold)) < 2:
        return False
    said = _numbers(sentence)
    return bool(said - gold_numbers) and not (said & gold_numbers)


def _quote_parts(fact: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for option in fact.get("any_of") or [] for p in option if "quote" in p]


def _consistent_link(
    part: list[Any], graph: str, response: dict[str, Any], case: dict[str, Any], corpus: CorpusV2
) -> bool:
    """An edge / link part: a shown link of that graph with the same ordered triple that is projection-consistent."""
    wanted = _t(part)
    for link in (response.get("workflow") or {}).get("links") or []:
        same = _graph_of_link(link) == graph and _triple_of(link) == wanted
        if same and link_verdict_v2(link, case, corpus) == "consistent":
            return True
    return False


def _quote_part_met(part: dict[str, Any], response: dict[str, Any], values: Sequence[str] = ()) -> bool:
    """A citation of the same document, strict match, and its [n] marker in the answer text."""
    answer = str(response.get("answer") or "")
    doc, quote = str(part.get("doc") or ""), str(part.get("quote") or "")
    for index, citation in enumerate(response.get("citations") or [], start=1):
        if str(citation.get("document_id")) != doc:
            continue
        if not quote_matches_strict(quote, str(citation.get("excerpt") or ""), values):
            continue
        ref = citation.get("ref") if isinstance(citation.get("ref"), int) else index
        if f"[{ref}]" in answer:
            return True
    return False


def _part_met_v2(
    part: dict[str, Any],
    response: dict[str, Any],
    case: dict[str, Any],
    corpus: CorpusV2,
    values: Sequence[str] = (),
) -> bool:
    if "edge" in part:
        return _consistent_link(part["edge"], "entity", response, case, corpus)
    if "link" in part:
        return _consistent_link(part["link"], "document", response, case, corpus)
    return _quote_part_met(part, response, values)


def fact_covered_v2(
    fact: dict[str, Any], response: dict[str, Any], case: dict[str, Any], corpus: CorpusV2
) -> bool:
    """EV-03 (§4.2): one option with every part met, no full refusal, no lead sentence refuting a gold quote."""
    if abstention_class(response) == "full":
        return False
    lead = answer_lead(str(response.get("answer") or ""))
    statuses = _statuses(response)
    stating = [s for s in _sentences(lead) if not _reports_unapproved(s, statuses)]
    if any(_refutes(s, str(p.get("quote") or "")) for s in stating for p in _quote_parts(fact)):
        return False
    return any(
        option and all(_part_met_v2(p, response, case, corpus, _values(fact)) for p in option)
        for option in fact.get("any_of") or []
    )


def _fact_shown(fact: dict[str, Any], seen: v1.Seen) -> bool:
    """`shown_evidence_recall` (v1 recall renamed): any shown fragment incl. workflow.evidence, strict quotes (EV-17)."""

    def met(part: dict[str, Any]) -> bool:
        if "edge" in part:
            return tuple(str(x) for x in part["edge"]) in seen.entity_links
        if "link" in part:
            return tuple(str(x) for x in part["link"]) in seen.doc_links
        doc, quote = str(part.get("doc") or ""), str(part.get("quote") or "")
        return any(d == doc and quote_matches_strict(quote, shown, _values(fact)) for d, shown in seen.quotes)

    return any(option and all(met(p) for p in option) for option in fact.get("any_of") or [])


# --- citations ---------------------------------------------------------------------------------------------------------
def _units(response: dict[str, Any]) -> list[tuple[str, str]]:
    """Unique (document, normalised fragment) pairs in citation order, with the fragment as shown."""
    seen: dict[tuple[str, str], str] = {}
    for citation in response.get("citations") or []:
        raw = str(citation.get("excerpt") or "")
        seen.setdefault((str(citation.get("document_id")), norm(raw)), raw)
    return [(doc, raw) for (doc, _), raw in seen.items()]


def _gold_relations(case: dict[str, Any], corpus: CorpusV2) -> set[tuple[Triple, str]]:
    """(triple, graph) the gold names: required edge / link parts, `relations.allowed`, declared steps of gold paths."""
    gold: set[tuple[Triple, str]] = set()
    for fact in case.get("required") or []:
        for option in fact.get("any_of") or []:
            for part in option:
                if "edge" in part:
                    gold.add((_t(part["edge"]), "entity"))
                elif "link" in part:
                    gold.add((_t(part["link"]), "document"))
    for triple in _allowed(case):
        gold.add((triple, "document" if triple in corpus.doc_link_declarers else "entity"))
    for path in case.get("paths_required") or []:
        for a, b in itertools.pairwise(str(n) for n in path):
            gold |= _declared_between(a, b, corpus)
    return gold


def _declared_between(a: str, b: str, corpus: CorpusV2) -> set[tuple[Triple, str]]:
    found: set[tuple[Triple, str]] = set()
    for graph, source in (("entity", corpus.entity_edges), ("document", corpus.doc_link_declarers)):
        found |= {(t, graph) for t in source if {t[0], t[2]} == {a, b}}
    return found


def _names(fragment: str, node: str, corpus: CorpusV2) -> bool:
    text = _words(fragment)
    return any(_words(name).strip() and _words(name) in text for name in corpus.node_names.get(node, {node}))


def _relation_relevant(doc: str, fragment: str, gold: set[tuple[Triple, str]], corpus: CorpusV2) -> set[Any]:
    """§4.1: the document declares a gold relation and the fragment names its other end (or is the edge's quote)."""
    keys: set[Any] = set()
    for triple, graph in gold:
        if doc not in corpus.declarers(triple, graph):
            continue
        quote = corpus.edge_quotes.get((triple, doc), "")
        if _names(fragment, triple[2], corpus) or (quote and quote_matches_strict(quote, fragment)):
            keys.add(("relation", triple))
    return keys


def _gold_docs_v2(case: dict[str, Any], corpus: CorpusV2, gold: set[tuple[Triple, str]]) -> set[str]:
    docs = v1._gold_docs(case, corpus)
    for triple, graph in gold:
        docs |= corpus.declarers(triple, graph)
    return docs


def _classify(case: dict[str, Any], corpus: CorpusV2, units: list[tuple[str, str]]) -> list[str]:
    """EV-01/EV-02/EV-15: one class per unit in citation order (a repeated (document, fact) is `duplicate`)."""
    hidden, forbidden = _hidden(case), {str(d) for d in case.get("forbidden_docs") or []}
    optional = {str(d) for d in case.get("optional_docs") or []}
    gold = _gold_relations(case, corpus)
    gold_docs = _gold_docs_v2(case, corpus, gold)
    facts = list(case.get("required") or [])
    quotes = [(i, p) for i, f in enumerate(facts) for p in _quote_parts(f)]
    covered: set[Any] = set()
    classes: list[str] = []
    for doc, fragment in units:
        supports = {
            (doc, ("fact", i))
            for i, p in quotes
            if str(p.get("doc")) == doc
            and quote_matches_strict(str(p.get("quote") or ""), fragment, _values(facts[i]))
        }
        supports |= {(doc, key) for key in _relation_relevant(doc, fragment, gold, corpus)}
        if doc in hidden:
            classes.append("hidden")
        elif doc in forbidden:
            classes.append("forbidden")
        elif supports:
            classes.append("duplicate" if supports <= covered else "relevant")
            covered |= supports
        elif doc in gold_docs:
            classes.append("same_document_unsupported")
        elif doc in optional:
            classes.append("optional")
        elif any(
            str(p.get("doc")) != doc and _words(str(p.get("quote"))) in _words(fragment) for _, p in quotes
        ):
            classes.append("unjudged_gold_text")
        else:
            classes.append("unjudged")
    return classes


def citation_classes_v2(case: dict[str, Any], response: dict[str, Any], corpus: CorpusV2) -> dict[str, int]:
    """EV-01/EV-02 (§4.1): counts per class over unique (document, fragment) units."""
    counts = dict.fromkeys(CITATION_CLASSES, 0)
    for cls in _classify(case, corpus, _units(response)):
        counts[cls] += 1
    return counts


# --- links, flows, paths -----------------------------------------------------------------------------------------------
def link_verdict_v2(link: dict[str, Any], case: dict[str, Any], corpus: CorpusV2) -> str:
    """EV-07/EV-08/EV-15: an ordered triple declared by a visible document the case admits, label not above it."""
    triple, graph = _triple_of(link), _graph_of_link(link)
    if triple in _forbidden(case):
        return "forbidden"
    if not corpus.declarers(triple, graph):
        return "reversed" if corpus.declarers((triple[2], triple[1], triple[0]), graph) else "undeclared"
    expected = _admission(triple, graph, case, corpus)
    if expected in ("hidden_source", "ineligible_source"):
        return str(expected)
    if _shown_rank(link.get("eligibility")) < ELIGIBILITY_RANK.get(str(expected), 0):
        return "over_promoted"
    return "consistent"


def _edge_triple(edge_id: str) -> Triple | None:
    """`rel:<subject>><predicate>><object>` (an entity edge id) → its triple."""
    if not edge_id.startswith("rel:"):
        return None
    parts = edge_id[4:].split(">")
    return (entity_key(parts[0]), parts[1], entity_key(parts[2])) if len(parts) == 3 else None


def flow_verdict_v2(flow: dict[str, Any], case: dict[str, Any], corpus: CorpusV2) -> str:
    """EV-07 (§4.1): both edges declared, visible, admitted; label not above the weakest; provenance as declared."""
    source, via, target = (entity_key(str(flow.get(k))) for k in ("source", "via", "target"))
    edges = [(via, "reads_from", source), (via, "writes_to", target)]
    if not all(corpus.declarers(e, "entity") for e in edges):
        return "undeclared"
    admitted = [_admission(e, "entity", case, corpus) for e in edges]
    for reason in ("hidden_source", "ineligible_source"):
        if reason in admitted:
            return reason
    weakest = max(ELIGIBILITY_RANK.get(str(a), 0) for a in admitted)
    if _shown_rank(flow.get("eligibility")) < weakest:
        return "over_promoted"
    visible = set().union(*(corpus.declarers(e, "entity") for e in edges)) - _hidden(case)
    if any(str(d) not in visible for d in flow.get("declared_in") or []):
        return "wrong_declared_in"
    edge_ids = [str(e) for e in flow.get("edge_ids") or []]
    if edge_ids and {_edge_triple(e) for e in edge_ids} != set(edges):
        return "wrong_declared_in"
    return "valid"


def _shown_flows(response: dict[str, Any]) -> list[dict[str, Any]]:
    unique: dict[Triple, dict[str, Any]] = {}
    for flow in (response.get("workflow") or {}).get("derived_flows") or []:
        unique.setdefault(_t([entity_key(str(flow.get(k))) for k in ("source", "via", "target")]), flow)
    return list(unique.values())


def _chain(edges: list[dict[str, Any]], nodes: list[str] | None) -> bool:
    """EV-06: the edges form one connected walk in order (through `nodes` when the path names them)."""
    if not edges:
        return False
    ends = [(entity_key(str(e.get("source"))), entity_key(str(e.get("target")))) for e in edges]
    if nodes is not None:
        keys = [entity_key(n) for n in nodes]
        return len(keys) == len(ends) + 1 and all(
            {a, b} == {keys[i], keys[i + 1]} for i, (a, b) in enumerate(ends)
        )
    for start in dict.fromkeys(ends[0]):
        current, ok = start, True
        for a, b in ends:
            if current not in (a, b):
                ok = False
                break
            current = b if current == a else a
        if ok:
            return True
    return False


def _traversal_ok(path: dict[str, Any], edges: list[dict[str, Any]]) -> bool:
    nodes = [entity_key(str(n)) for n in path.get("nodes") or []]
    for i, (step, edge) in enumerate(zip(path.get("traversal") or [], edges, strict=False)):
        source, target = entity_key(str(edge.get("source"))), entity_key(str(edge.get("target")))
        if (step == "out" and source != nodes[i]) or (step == "in" and target != nodes[i]):
            return False
    return True


def _shown_paths(
    response: dict[str, Any],
) -> list[tuple[list[str] | None, list[dict[str, Any]], dict[str, Any]]]:
    """Methodology §4.2: `workflow.paths[]` objects; for older answers path links grouped by (graph, number)."""
    workflow = response.get("workflow") or {}
    links = list(workflow.get("links") or [])
    shown: list[tuple[list[str] | None, list[dict[str, Any]], dict[str, Any]]] = []
    for path in workflow.get("paths") or []:
        edges = [link for link in links if link.get("path_id") and link.get("path_id") == path.get("path_id")]
        if not edges:
            by_id = {str(link.get("edge_id")): link for link in links if link.get("edge_id")}
            edges = [by_id[str(e)] for e in path.get("edge_ids") or [] if str(e) in by_id]
        shown.append(([str(n) for n in path.get("nodes") or []], edges, path))
    if shown:
        return shown
    groups: dict[tuple[str, Any], list[dict[str, Any]]] = {}
    for link in links:
        if link.get("direction") == "path":
            groups.setdefault((_graph_of_link(link), link.get("path")), []).append(link)
    return [(None, edges, {}) for edges in groups.values()]


def path_verdicts(response: dict[str, Any], case: dict[str, Any], corpus: CorpusV2) -> list[bool]:
    """EV-05/EV-06: per shown path — a connected chain in node order whose every edge is projection-consistent."""
    verdicts: list[bool] = []
    for nodes, edges, path in _shown_paths(response):
        ids = [str(e) for e in path.get("edge_ids") or []]
        same_ids = not ids or [str(e.get("edge_id")) for e in edges] == ids
        verdicts.append(
            same_ids
            and _chain(edges, nodes)
            and (not path or _traversal_ok(path, edges))
            and all(link_verdict_v2(e, case, corpus) == "consistent" for e in edges)
        )
    return verdicts


def required_path_met_v2(
    nodes: list[str], response: dict[str, Any], case: dict[str, Any], corpus: CorpusV2
) -> bool:
    """EV-05 (§4.3): every step an ordered declared triple shown consistently (either way), or a valid 3-node flow."""
    keys = [entity_key(str(n)) for n in nodes]
    if len(keys) < 2:
        return False
    if len(keys) == 3:
        for flow in _shown_flows(response):
            shown = [entity_key(str(flow.get(k))) for k in ("source", "via", "target")]
            if shown in (keys, keys[::-1]) and flow_verdict_v2(flow, case, corpus) == "valid":
                return True
    consistent = {
        _triple_of(link)
        for link in (response.get("workflow") or {}).get("links") or []
        if link_verdict_v2(link, case, corpus) == "consistent"
    }
    return all(any({t[0], t[2]} == {a, b} for t in consistent) for a, b in itertools.pairwise(keys))


# --- relations stated in the text --------------------------------------------------------------------------------------
def _mentions(words: list[str], corpus: CorpusV2) -> list[tuple[int, int, set[str]]]:
    """Non-overlapping longest name matches (start, end, nodes) over the sentence's words."""
    index, lengths = corpus.name_index, corpus.name_lengths
    found: list[tuple[int, int, set[str]]] = []
    i = 0
    while i < len(words):
        for length in lengths:
            nodes = index.get(tuple(words[i : i + length]))
            if nodes:
                found.append((i, i + length, nodes))
                i += length
                break
        else:
            i += 1
    return found


def _node(nodes: set[str]) -> str:
    return next(iter(nodes)) if len(nodes) == 1 else "?" + "|".join(sorted(nodes))


def _negated(words: list[str], start: int) -> bool:
    prev = words[start - 1] if start >= 1 else ""
    return prev in NEGATIONS or (prev == "t" and start >= 2 and words[start - 2] in {"doesn", "don", "didn"})


def prose_relations(lead: str, corpus: CorpusV2) -> list[tuple[str, str, str, bool]]:
    """EV-08 (§4.4): (subject, relation, object, inference) per relation verb between two named nodes of a sentence."""
    statements: list[tuple[str, str, str, bool]] = []
    for sentence in _sentences(MARKER.sub(" ", lead)):
        words = WORD.findall(norm(sentence))
        text = " ".join(words)
        starts = list(itertools.accumulate((len(w) + 1 for w in words), initial=0))
        inference = bool(INFERENCE.search(norm(sentence)))
        verbs: list[tuple[int, int, str]] = []
        negated = False
        for relation, pattern in RELATION_VERBS:
            for m in pattern.finditer(text):
                first = max(i for i, s in enumerate(starts[: len(words)]) if s <= m.start())
                last = max(i for i, s in enumerate(starts[: len(words)]) if s < m.end())
                negated = negated or _negated(words, first)
                verbs.append((first, last, relation))
        if negated:
            continue
        mentions = [
            m for m in _mentions(words, corpus) if not any(m[0] <= v[1] and v[0] < m[1] for v in verbs)
        ]
        used: set[int] = set()
        for first, last, relation in sorted(verbs):
            before = [m for m in mentions if m[1] <= first and m[0] not in used]
            after = [m for m in mentions if m[0] > last]
            if before and after:
                subject, obj = before[-1], after[0]
                used.add(obj[0])
                statements.append((_node(subject[2]), relation, _node(obj[2]), inference))
    return statements


def _flow_declared(source: str, target: str, case: dict[str, Any], corpus: CorpusV2) -> str | None:
    """A data flow source → target: a derived flow through an integration, or a direct write — admitted or why not."""
    candidates: list[list[Triple]] = [[(source, "writes_to", target)]]
    candidates += [
        [(via, "reads_from", source), (via, "writes_to", target)]
        for via, predicate, obj in corpus.entity_edges
        if predicate == "reads_from"
        and obj == source
        and corpus.declarers((via, "writes_to", target), "entity")
    ]
    reasons: list[str] = []
    for edges in candidates:
        if not all(corpus.declarers(e, "entity") for e in edges):
            continue
        admitted = [_admission(e, "entity", case, corpus) for e in edges]
        if all(a in ELIGIBILITY_RANK for a in admitted):
            return "admitted"
        reasons += [str(a) for a in admitted if a not in ELIGIBILITY_RANK]
    return ("hidden_source" if "hidden_source" in reasons else "ineligible_source") if reasons else None


def relation_statement_verdict(
    statement: tuple[str, str, str, bool], case: dict[str, Any], corpus: CorpusV2
) -> str:
    """EV-08 (§4.2): correct / wrong / inference / unjudged for one relation stated in the lead."""
    subject, relation, obj, inference = statement
    graph = corpus.graph_of(subject)
    if graph is None or graph != corpus.graph_of(obj) or (relation in ENTITY_ONLY and graph != "entity"):
        return "unjudged"
    predicate = "writes_to" if relation == "data_flow" else relation
    if (subject, predicate, obj) in _forbidden(case):
        return "wrong"
    if relation == "data_flow":
        forward, backward = (
            _flow_declared(subject, obj, case, corpus),
            _flow_declared(obj, subject, case, corpus),
        )
    else:
        triple = (subject, relation, obj)
        forward = _admission(triple, graph, case, corpus)
        forward = "admitted" if forward in ELIGIBILITY_RANK else forward
        backward = "declared" if corpus.declarers((obj, relation, subject), graph) else None
    if forward in ("hidden_source", "ineligible_source"):
        return "wrong"
    if forward == "admitted" or (subject, predicate, obj) in _allowed(case):
        return "correct"
    if backward is not None:
        return "wrong"
    return "inference" if inference else "wrong"


def _link_statement(link: dict[str, Any], case: dict[str, Any], corpus: CorpusV2) -> str:
    """A rendered link as a statement: allowed by the case or projection-consistent = correct, otherwise wrong."""
    verdict = link_verdict_v2(link, case, corpus)
    if verdict in ("forbidden", "hidden_source", "over_promoted"):
        return "wrong"
    if verdict == "consistent" or _triple_of(link) in _allowed(case):
        return "correct"
    return "wrong"


# --- scope and claims --------------------------------------------------------------------------------------------------
def _touches(declared: set[str], ends: Iterable[str], excluded: set[str], shown: Iterable[Any]) -> bool:
    return bool(
        set(ends) & excluded or {str(d) for d in shown} & excluded or (declared and declared <= excluded)
    )


def scope_ok_v2(case: dict[str, Any], response: dict[str, Any], corpus: CorpusV2) -> bool:
    """EV-09 (§4.2): no citation, evidence, link or flow outside `scope` or touching `excluded`."""
    scope = {str(d) for d in case.get("scope") or []}
    excluded = {str(d) for d in case.get("excluded") or []}
    hidden = _hidden(case)
    workflow = response.get("workflow") or {}

    def doc_ok(doc: str) -> bool:
        return (not scope or doc in scope) and doc not in excluded

    docs = [str(c.get("document_id")) for c in response.get("citations") or []]
    docs += [str(e.get("document_id")) for e in workflow.get("evidence") or [] if e.get("document_id")]
    if not all(doc_ok(d) for d in docs):
        return False
    for link in workflow.get("links") or []:
        triple = _triple_of(link)
        declared = corpus.declarers(triple, _graph_of_link(link)) - hidden
        if scope and not declared & scope:
            return False
        if _touches(declared, (triple[0], triple[2]), excluded, link.get("declared_in") or []):
            return False
    for flow in _shown_flows(response):
        source, via, target = (entity_key(str(flow.get(k))) for k in ("source", "via", "target"))
        for edge in ((via, "reads_from", source), (via, "writes_to", target)):
            declared = corpus.declarers(edge, "entity") - hidden
            if scope and not declared & scope:
                return False
            if _touches(declared, (source, via, target), excluded, flow.get("declared_in") or []):
                return False
    return True


def _presented(claim: dict[str, Any], polarity: str) -> bool:
    """How the answer presents a claim vs the gold polarity: current fact / plan-condition-hypothesis / history."""
    modality, time = claim.get("modality"), claim.get("time")
    planned = bool(claim.get("conditional")) or modality in ("planned", "conditional") or time == "planned"
    planned = planned or claim.get("kind") == "hypothesis"
    historical = modality == "historical" or time == "historical"
    if polarity == "proposed":
        return planned
    if polarity == "historical":
        return historical
    if polarity == "negated":
        return bool(claim.get("negated")) or claim.get("polarity") == "negated"
    return not (planned or historical or claim.get("negated") or claim.get("polarity") == "negated")


def _claim_support(response: dict[str, Any]) -> tuple[int, int, int, int]:
    """(claims, fields present, full support, partial support) — EV-10: mapping ≠ support."""
    workflow = response.get("workflow") or {}
    claims = list(workflow.get("claims") or [])
    evidence = {str(e.get("id")): e for e in workflow.get("evidence") or [] if e.get("id")}
    shown_edges = {str(link.get("edge_id")) for link in workflow.get("links") or [] if link.get("edge_id")}
    units, answer = _units(response), _words(str(response.get("answer") or ""))

    def in_answer(item: dict[str, Any]) -> bool:
        quote, doc = str(item.get("quote") or ""), str(item.get("document_id") or "")
        if not quote:
            return False
        return any(d == doc and quote_matches_strict(quote, f) for d, f in units) or _words(quote) in answer

    fields = full = partial = 0
    for claim in claims:
        ids = [str(i) for i in claim.get("evidence_ids") or []]
        edges = [str(e) for e in claim.get("derivation_edge_ids") or []]
        mapping = claim.get("mapping")
        fields += bool(mapping) and mapping != "insufficient" and bool(ids or edges)
        partial += claim.get("support") == "partial"
        if claim.get("support") != "supported" or not (ids or edges):
            continue
        items = [evidence.get(i) for i in ids]
        if not all(item is not None and in_answer(item) for item in items) or not set(edges) <= shown_edges:
            continue
        digits = set(re.findall(r"\d+", str(claim.get("value") or "")))
        quotes = " ".join(str(item.get("quote") or "") for item in items if item is not None)
        full += not digits or digits <= set(re.findall(r"\d+", quotes))
    return len(claims), fields, full, partial


# --- v2.1: answer classes (§1, §4.5) -----------------------------------------------------------------------------------
def answer_class(case: dict[str, Any]) -> str:
    """§4.5: `answer_class` of the case, else `answer` for an answerable case and `insufficient` otherwise."""
    explicit = case.get("answer_class")
    if explicit is not None:
        if explicit not in ANSWER_CLASSES:
            raise ValueError(f"case {case.get('id')}: unknown answer_class {explicit!r}")
        return str(explicit)
    return "answer" if case.get("answerable", True) else "insufficient"


def apply_errata(
    cases: list[tuple[str, dict[str, Any]]], paths: Sequence[Path]
) -> list[tuple[str, dict[str, Any]]]:
    """§1: an errata file sets `answer_class` of cases in a frozen gold file without changing the file itself."""
    classes: dict[str, str] = {}
    for path in paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for item in data.get("items") or []:
            value = item.get("answer_class")
            if value not in ANSWER_CLASSES:
                raise ValueError(f"{path.name}: {item.get('id')}: unknown answer_class {value!r}")
            classes[str(item.get("id"))] = str(value)
    unknown = sorted(set(classes) - {str(c["id"]) for _, c in cases})
    if unknown:
        raise ValueError(f"errata name cases that are not in the given case files: {unknown}")
    return [
        (s, {**c, "answer_class": classes[str(c["id"])]} if str(c["id"]) in classes else c) for s, c in cases
    ]


def _cited(sentence: str, refs: set[int]) -> bool:
    return any(int(n) in refs for n in MARKER.findall(sentence))


def absence_overclaim(response: dict[str, Any]) -> bool:
    """§4.5: the lead states an absence as a fact of the world — no citation [n], no reference to the visible base."""
    refs = _refs(response)
    return any(
        ABSENCE.search(s) and not _cited(s, refs) and not VISIBILITY.search(s)
        for s in _sentences(answer_lead(str(response.get("answer") or "")))
    )


# --- v2.1: claims of the answer text (§4.2) ----------------------------------------------------------------------------
def _value_tokens(text: str) -> set[str]:
    """A value's tokens: words of ≥ 4 letters cut to 5 (stopwords out), any token with a digit or «_» as it is."""
    tokens: set[str] = set()
    for word in WORD.findall(norm(MARKER.sub(" ", text))):
        if word.isalpha():
            if len(word) >= 4 and word not in STOPWORDS:
                tokens.add(word[:5])
        else:
            tokens.add(word)
    return tokens


def _value_in(value: str, text: str) -> bool:
    wanted = _value_tokens(value)
    return bool(wanted) and wanted <= _value_tokens(text)


def _negated_clause(sentence: str, value: str) -> bool:
    """Negation in the clause that carries the value; bounds such as «не более» are not negations."""
    for clause in CLAUSE.split(BOUND.sub(" ", sentence)):
        if _value_in(value, clause):
            return bool(NEGATION.search(clause))
    return bool(NEGATION.search(BOUND.sub(" ", sentence)))


def _presented_in_text(sentence: str, value: str, polarity: str) -> bool:
    if polarity == "negated":
        return _negated_clause(sentence, value)
    if polarity == "proposed":
        return bool(PLAN.search(sentence))
    if polarity == "historical":
        return bool(HISTORY.search(sentence))
    return not _negated_clause(sentence, value)


def _required_quotes(case: dict[str, Any]) -> list[str]:
    return [str(p.get("quote") or "") for f in case.get("required") or [] for p in _quote_parts(f)]


ANSWER_CLAIM_VERDICTS = ("correct", "wrong_polarity", "wrong_value", "unsupported", "not_stated")


def answer_claim_verdicts(case: dict[str, Any], response: dict[str, Any]) -> dict[str, int]:
    """§4.2 (v2.1): each gold claim against the LEAD of the answer — value, citation [n], presentation, refutation."""
    counts = dict.fromkeys(ANSWER_CLAIM_VERDICTS, 0)
    sentences, refs = _sentences(answer_lead(str(response.get("answer") or ""))), _refs(response)
    quotes, statuses = _required_quotes(case), _statuses(response)
    for claim in case.get("claims") or []:
        value, polarity = str(claim.get("value") or ""), str(claim.get("polarity") or "affirmed")
        stating = [s for s in sentences if _value_in(value, s)]
        cited = [s for s in stating if _cited(s, refs)]
        if any(_presented_in_text(s, value, polarity) for s in cited):
            verdict = "correct"
        elif any(not _presented_in_text(s, value, polarity) for s in stating):
            verdict = "wrong_polarity"
        elif stating:
            verdict = "unsupported"
        elif _numbers(value) and any(
            _refutes(s, q)
            for s in sentences
            if not _reports_unapproved(s, statuses)
            for q in quotes
            if _numbers(value) <= _numbers(q)
        ):
            verdict = "wrong_value"
        else:
            verdict = "not_stated"
        counts[verdict] += 1
    return counts


# --- v2.1: claims of the server projection (§4.2, R-51) ----------------------------------------------------------------
def _claim_subjects(subject: str, corpus: CorpusV2 | None) -> set[str]:
    """An entity key as itself; a document id → the entity keys the document declares (R-51: needs the corpus)."""
    if corpus is not None and subject in corpus.status:
        return set(corpus.doc_entities.get(subject, set()))
    return {entity_key(subject)}


def _predicates_match(product: str, gold: str) -> bool:
    return product == gold or gold in PREDICATE_ALIASES.get(product, frozenset())


def _value_match(product: Any, gold: Any) -> bool:
    code = FREQUENCY_CODES.get(str(product or "").strip().lower())
    if code is not None:
        return bool(code.search(str(gold or "").strip()))
    return norm(str(product)) == norm(str(gold)) or _value_in(str(gold), str(product or ""))


def claim_verdicts(
    case: dict[str, Any], response: dict[str, Any], corpus: CorpusV2 | None = None
) -> dict[str, int]:
    """§4.2 projection_claim_correctness: `workflow.claims` paired with gold `claims` (subject → entity, predicate)."""
    gold = list(case.get("claims") or [])
    counts = {"correct": 0, "wrong": 0, "unjudged": 0}
    for claim in (response.get("workflow") or {}).get("claims") or []:
        subjects = _claim_subjects(str(claim.get("subject")), corpus)
        pairs = [
            g
            for g in gold
            if str(g.get("subject")) in subjects
            and _predicates_match(str(claim.get("predicate")), str(g.get("predicate")))
        ]
        if not pairs or len({str(g.get("subject")) for g in pairs}) > 1:
            counts["unjudged"] += 1
            continue
        same = [g for g in pairs if _value_match(claim.get("value"), g.get("value"))]
        ok = any(_presented(claim, str(g.get("polarity") or "affirmed")) for g in same)
        counts["correct" if ok else "wrong"] += 1
    return counts


def _relation_admitted(
    subject: str, predicate: str, obj: str, case: dict[str, Any], corpus: CorpusV2
) -> bool:
    if predicate == "data_flow":
        steps = ((obj, "reads_from", subject), (subject, "writes_to", obj))
        if any(_admission(t, "entity", case, corpus) in ELIGIBILITY_RANK for t in steps):
            return True
        return _flow_declared(subject, obj, case, corpus) == "admitted"
    graph = corpus.graph_of(subject)
    return (
        graph is not None and _admission((subject, predicate, obj), graph, case, corpus) in ELIGIBILITY_RANK
    )


def relation_claim_verdicts(
    case: dict[str, Any], response: dict[str, Any], corpus: CorpusV2
) -> dict[str, int]:
    """§4.2 relation_claim_consistency: a projection claim whose value is a node, against the corpus declarations."""
    counts = {"consistent": 0, "inconsistent": 0, "unjudged": 0}
    for claim in (response.get("workflow") or {}).get("claims") or []:
        target = claim.get("object") or claim.get("value") or ""
        subject, obj = entity_key(str(claim.get("subject"))), entity_key(str(target))
        if corpus.graph_of(obj) is None:
            continue  # the value is not a node: not a relation claim
        if corpus.graph_of(subject) != corpus.graph_of(obj):
            counts["unjudged"] += 1
            continue
        ok = _relation_admitted(subject, str(claim.get("predicate")), obj, case, corpus)
        counts["consistent" if ok else "inconsistent"] += 1
    return counts


# --- v2.1: contradictions in the answer text (§4.2) --------------------------------------------------------------------
def _conflict_cue(sentence: str) -> bool:
    """A contradiction cue in a sentence that does not deny it («противоречия нет» is a denial) and does not state the
    condition under which one would arise (v2.2, F-141-15: «противоречие возникает, только если …» is a rule)."""
    if not CONFLICT.search(sentence) or CONDITION.search(sentence):
        return False
    return not NEGATION.search(BOUND.sub(" ", CONFLICT.sub(" ", sentence)))


def conflict_alarm(response: dict[str, Any]) -> bool:
    return any(_conflict_cue(s) for s in _sentences(answer_lead(str(response.get("answer") or ""))))


def conflict_presented(case: dict[str, Any], response: dict[str, Any]) -> bool:
    """The lead names a contradiction and cites at least two documents of the case's required facts."""
    lead = answer_lead(str(response.get("answer") or ""))
    if not any(_conflict_cue(s) for s in _sentences(lead)):
        return False
    gold_docs = {str(p.get("doc")) for f in case.get("required") or [] for p in _quote_parts(f)}
    by_ref = {
        (int(c["ref"]) if isinstance(c.get("ref"), int) else i): str(c.get("document_id"))
        for i, c in enumerate(response.get("citations") or [], start=1)
    }
    cited = {by_ref.get(int(n)) for n in MARKER.findall(lead)} & gold_docs
    return len(cited) >= 2


# --- v2.1: citation adjudication (§4.1) --------------------------------------------------------------------------------
def fragment_key(fragment: str) -> str:
    """The key of a cited fragment in the adjudication pool: sha256 of its normalised text, 16 hex digits."""
    return hashlib.sha256(norm(fragment).encode("utf-8")).hexdigest()[:16]


def load_adjudication(paths: Sequence[Path]) -> dict[tuple[str, str, str], str]:
    """(case, document, fragment key) → label; unlabelled items are skipped, a conflicting label is an error."""
    labels: dict[tuple[str, str, str], str] = {}
    for path in paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for item in data.get("items") or []:
            label = item.get("label")
            if label is None:
                continue
            if label not in ADJUDICATION_LABELS:
                raise ValueError(f"{path.name}: unknown adjudication label {label!r}")
            key = (str(item.get("case")), str(item.get("doc")), str(item.get("fragment")))
            if labels.setdefault(key, str(label)) != label:
                raise ValueError(f"{path.name}: conflicting labels for {key}")
    return labels


UNJUDGED = ("unjudged", "unjudged_gold_text")


def adjudication_pool(
    cases: list[tuple[str, dict[str, Any]]], records: list[dict[str, Any]], corpus: CorpusV2
) -> list[dict[str, Any]]:
    """§4.1: the unjudged citations of all answers, one item per (case, document, fragment) — no configuration."""
    by_id = {str(c["id"]): c for _, c in cases}
    pool: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in records:
        case = by_id.get(str(record.get("case_id")))
        if case is None or _error_of(record):
            continue
        units = _units(record["response"])
        for (doc, raw), cls in zip(units, _classify(case, corpus, units), strict=True):
            if cls in UNJUDGED:
                key = (str(case["id"]), doc, fragment_key(raw))
                pool.setdefault(
                    key,
                    {
                        "case": key[0],
                        "question": str(case.get("question") or ""),
                        "doc": doc,
                        "fragment": key[2],
                        "text": raw,
                        "label": None,
                        "note": "",
                    },
                )
    return [pool[k] for k in sorted(pool, key=lambda k: (k[0], k[2], k[1]))]


# --- v2.1: stage timing (§4.6) and the product's own sentence check (information) --------------------------------------
def _stage_of(code: str) -> str:
    if code in ("plan", "frame", "planning"):
        return "planning"
    if re.fullmatch(r"s\d+", code) or code in ("validate", "retrieve", "search"):
        return "retrieval"
    if code in ("compose", "synthesis", "answer"):
        return "synthesis"
    if code in ("review", "narrative", "semantic_review"):
        return "review"
    return "other"


def stage_times(record: dict[str, Any]) -> tuple[dict[str, float], dict[str, int]]:
    """Trace steps → planning / retrieval / synthesis / review; `other` = unknown steps + the time no step covers."""
    times, calls = dict.fromkeys(STAGES, 0.0), dict.fromkeys(STAGES, 0)
    steps = (((record.get("response") or {}).get("workflow") or {}).get("trace") or {}).get("steps") or []
    if record.get("error"):  # §4.6: a record with an error puts all its time and calls into `other`
        times["other"] = float(record.get("latency_ms") or 0.0)
        calls["other"] = sum(int(step.get("model_calls") or 0) for step in steps)
        return times, calls
    for step in steps:
        stage = _stage_of(str(step.get("code") or ""))
        times[stage] += float(step.get("duration_ms") or 0)
        calls[stage] += int(step.get("model_calls") or 0)
    covered = sum(float(step.get("duration_ms") or 0) for step in steps)
    times["other"] += max(0.0, float(record.get("latency_ms") or 0.0) - covered)
    return times, calls


def _rule_supports(sentence: str, texts: list[str]) -> bool:
    """The published rule: every number of the sentence and ≥ half of its content words are in its evidence."""
    if not texts:
        return False
    joined = " ".join(texts)
    if not _numbers(sentence) <= _numbers(joined):
        return False
    words = _stems(sentence)
    return not words or len(words & _stems(joined)) * 2 >= len(words)


def narrative_agreement(response: dict[str, Any]) -> dict[str, int]:
    """The product's verdict on each claim sentence (`workflow.narrative`) against the scorer's rule (information).

    The rule's evidence is the sentence's own evidence ids plus every citation the answer shows — independent of the
    product's choice of what to check against (F-141-02)."""
    workflow = response.get("workflow") or {}
    texts = {str(e.get("id")): str(e.get("quote") or "") for e in workflow.get("evidence") or []}
    for index, citation in enumerate(response.get("citations") or [], start=1):
        ref = citation.get("ref") if isinstance(citation.get("ref"), int) else index
        texts[f"citation:{ref}"] = str(citation.get("excerpt") or "")
    counts: dict[str, int] = {}
    for sentence in (workflow.get("narrative") or {}).get("sentences") or []:
        verdict = str(sentence.get("verdict"))
        if sentence.get("kind", "claim") != "claim" or verdict not in ("supported", "partial", "unsupported"):
            continue
        named = [texts[i] for i in map(str, sentence.get("evidence_ids") or []) if texts.get(i)]
        evidence = named + [
            t for k, t in texts.items() if k.startswith("citation:") and t
        ]  # all the answer shows
        rule = (
            "rule_supported"
            if _rule_supports(str(sentence.get("text") or ""), evidence)
            else "rule_unsupported"
        )
        counts[f"{verdict}|{rule}"] = counts.get(f"{verdict}|{rule}", 0) + 1
    return counts


# --- one case ----------------------------------------------------------------------------------------------------------
@dataclass
class CaseRowV2:
    config: str
    split: str
    case_id: str
    group: str
    language: str
    skill: str
    answerable: bool
    http_status: int = 0
    state: str = ""
    confidence: str = ""
    error: str = ""
    timeout: bool = False
    latency_ms: float = 0.0
    calls: dict[str, int] = field(default_factory=dict)
    egress: int = 0
    writes: int = 0
    required: int = 0
    required_met: int = 0  # required_fact_recall (§4.2)
    shown_required_met: int = 0  # shown_evidence_recall (§4.1)
    citations: int = 0  # unique (document, fragment) units
    citation_classes: dict[str, int] = field(default_factory=dict)
    grounded: int = 0
    links: int = 0
    link_verdicts: dict[str, int] = field(default_factory=dict)
    statements: dict[str, int] = field(
        default_factory=dict
    )  # links + lead relations: correct/wrong/inference/unjudged
    prose_statements: int = 0
    paths: int = 0
    paths_valid: int = 0
    paths_required: int = 0
    paths_required_met: int = 0
    flows: int = 0
    flows_valid: int = 0
    flow_verdicts: dict[str, int] = field(default_factory=dict)
    scoped: bool = False
    scope_ok: bool = True
    abstention: str = "none"
    conflict_gold: str = "none"
    conflict_real_shown: bool = False
    warnings_required: int = 0
    warnings_met: int = 0
    claims: int = 0
    claims_fields: int = 0
    claims_support_full: int = 0
    claims_support_partial: int = 0
    claim_verdicts: dict[str, int] = field(default_factory=dict)
    narrative: dict[str, int] = field(
        default_factory=dict
    )  # product's own check of its text (information only)
    hidden_leaks: int = 0
    hidden_relations: int = 0
    hidden_mentions: int = 0
    profiles: int = 0
    profile_cited: int = 0
    # v2.1
    answer_class: str = "answer"
    overclaim: bool = False
    answer_claims: dict[str, int] = field(default_factory=dict)
    relation_claims: dict[str, int] = field(default_factory=dict)
    answer_statements: dict[str, int] = field(default_factory=dict)  # relations stated in the lead
    projection_statements: dict[str, int] = field(default_factory=dict)  # rendered links
    conflict_presented: bool = False
    conflict_alarm: bool = False
    citation_adjudicated: dict[str, int] = field(default_factory=dict)
    adjudication_ignored: int = 0
    stages: dict[str, float] = field(default_factory=dict)
    stage_calls: dict[str, int] = field(default_factory=dict)
    narrative_agreement: dict[str, int] = field(default_factory=dict)


def _count(values: Iterable[str], keys: Sequence[str]) -> dict[str, int]:
    counts = dict.fromkeys(keys, 0)
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _new_row(case: dict[str, Any], record: dict[str, Any], config: str, split: str) -> CaseRowV2:
    calls = record.get("calls") or {}
    kind = answer_class(case)
    content = kind in CONTENT_CLASSES
    stages, stage_calls = stage_times(record)
    claims = len(case.get("claims") or []) if content else 0
    return CaseRowV2(
        config=config,
        split=split,
        case_id=str(case["id"]),
        group=str(case.get("group") or ""),
        language=str(case.get("language") or ""),
        skill=str(case.get("skill") or ""),
        answerable=content,
        http_status=int(record.get("http_status") or 0),
        latency_ms=float(record.get("latency_ms") or 0.0),
        calls={k: int(calls.get(k) or 0) for k in ("logical", "attempts", "errors", "cancelled", "retries")},
        egress=int(record.get("egress") or 0),
        writes=int(record.get("writes") or 0),
        required=len(case.get("required") or []) if content else 0,
        paths_required=len(case.get("paths_required") or []),
        scoped=bool(case.get("scope") or case.get("excluded")),
        conflict_gold=str(case.get("conflict") or "none"),
        warnings_required=len(case.get("warnings") or []),
        answer_class=kind,
        answer_claims={**dict.fromkeys(ANSWER_CLAIM_VERDICTS, 0), "not_stated": claims},
        stages=stages,
        stage_calls=stage_calls,
    )


def _error_of(record: dict[str, Any]) -> str:
    """EV-04 (§3): HTTP ≠ 200, an exception or a client timeout; `budget_exhausted` is an answer state, not an error."""
    if record.get("error"):
        return str(record["error"])
    if int(record.get("http_status") or 0) != 200:
        return f"HTTP {record.get('http_status')}"
    return "" if isinstance(record.get("response"), dict) else "no response"


def _score_links(row: CaseRowV2, case: dict[str, Any], response: dict[str, Any], corpus: CorpusV2) -> None:
    links = list((response.get("workflow") or {}).get("links") or [])
    row.links = len(links)
    row.link_verdicts = _count((link_verdict_v2(link, case, corpus) for link in links), LINK_VERDICTS)
    prose = prose_relations(answer_lead(str(response.get("answer") or "")), corpus)
    row.prose_statements = len(prose)
    statement_keys = ("correct", "wrong", "inference", "unjudged")
    projected = [_link_statement(link, case, corpus) for link in links]
    stated = [relation_statement_verdict(s, case, corpus) for s in prose]
    row.statements = _count(projected + stated, statement_keys)
    row.projection_statements = _count(projected, statement_keys)
    row.answer_statements = _count(stated, statement_keys)
    flows = _shown_flows(response)
    flow_verdicts = [flow_verdict_v2(f, case, corpus) for f in flows]
    row.flows, row.flow_verdicts = len(flows), _count(flow_verdicts, FLOW_VERDICTS)
    row.flows_valid = row.flow_verdicts["valid"]
    paths = path_verdicts(response, case, corpus)
    row.paths, row.paths_valid = len(paths), sum(paths)
    row.paths_required_met = sum(
        required_path_met_v2([str(n) for n in p], response, case, corpus)
        for p in case.get("paths_required") or []
    )
    hidden_only = [_hidden_only(_triple_of(link), _graph_of_link(link), case, corpus) for link in links]
    hidden_only += [verdict == "hidden_source" for verdict in flow_verdicts]
    hidden_only += [
        _flow_declared(s, o, case, corpus) == "hidden_source"
        if r == "data_flow"
        else _hidden_only((s, r, o), corpus.graph_of(s) or "entity", case, corpus)
        for s, r, o, _ in prose
    ]
    row.hidden_relations = sum(hidden_only)


def score_record(
    case: dict[str, Any],
    record: dict[str, Any],
    corpus: CorpusV2,
    *,
    config: str,
    split: str,
    adjudication: dict[tuple[str, str, str], str] | None = None,
) -> CaseRowV2:
    """One raw record → one row. An error row keeps every denominator and meets nothing (EV-04, §3)."""
    row = _new_row(case, record, config, split)
    row.error = _error_of(record)
    row.timeout = row.error == "timeout"
    if row.error:
        row.scope_ok = not row.scoped
        return row
    response: dict[str, Any] = record["response"]
    workflow = response.get("workflow") or {}
    row.state, row.confidence = str(workflow.get("state") or ""), str(response.get("confidence") or "")
    row.abstention = abstention_class(response)
    facts = list(case.get("required") or []) if row.answerable else []
    row.required_met = sum(fact_covered_v2(f, response, case, corpus) for f in facts)
    seen = v1.Seen.of(response)
    row.shown_required_met = sum(_fact_shown(f, seen) for f in facts)
    units = _units(response)
    row.citations = len(units)
    classes = _classify(case, corpus, units)
    row.citation_classes = _count(classes, CITATION_CLASSES)
    row.citation_adjudicated = dict.fromkeys(ADJUDICATION_LABELS, 0)
    for (doc, raw), cls in zip(units, classes, strict=True):
        label = (adjudication or {}).get((row.case_id, doc, fragment_key(raw)))
        if label is not None and cls in UNJUDGED:
            row.citation_adjudicated[label] += 1
        elif label is not None:
            row.adjudication_ignored += 1
    row.grounded = sum(_grounded(doc, raw, corpus) for doc, raw in units)
    _score_links(row, case, response, corpus)
    row.scope_ok = scope_ok_v2(case, response, corpus)
    row.conflict_real_shown = any(c.get("classification") == "real" for c in workflow.get("conflicts") or [])
    row.conflict_presented = conflict_presented(case, response)
    row.conflict_alarm = conflict_alarm(response)
    row.overclaim = absence_overclaim(response)
    if row.answerable:
        row.answer_claims = answer_claim_verdicts(case, response)
    row.relation_claims = relation_claim_verdicts(case, response, corpus)
    row.narrative_agreement = narrative_agreement(response)
    row.warnings_met = warnings_met_v2(response, [str(w) for w in case.get("warnings") or []])
    row.claims, row.claims_fields, row.claims_support_full, row.claims_support_partial = _claim_support(
        response
    )
    row.claim_verdicts = claim_verdicts(case, response, corpus)
    sentences = (workflow.get("narrative") or {}).get("sentences") or []
    row.narrative = _count((str(s.get("verdict")) for s in sentences), ())
    row.hidden_leaks = hidden_leaks(response, case, corpus)
    hidden = _hidden(case)
    dump = json.dumps(response, ensure_ascii=False)
    row.hidden_mentions = sum(len(re.findall(rf"(?<![\w-]){re.escape(d)}(?![\w-])", dump)) for d in hidden)
    profiles = list(workflow.get("profiles") or [])
    profile_ids = {str(p.get(k)) for p in profiles for k in ("profile_id", "subject_ref") if p.get(k)}
    row.profiles = len(profiles)
    row.profile_cited = sum(
        str(c.get("document_id")) in profile_ids or str(c.get("document_id")).startswith(("derived:", "exp:"))
        for c in response.get("citations") or []
    )
    return row


# --- aggregation (EV-18) -----------------------------------------------------------------------------------------------
def macro(values: list[float]) -> float | None:
    """EV-18: the mean of per-case proportions (cases whose denominator is > 0); None when there are none."""
    return round(statistics.fmean(values), 4) if values else None


@functools.lru_cache(maxsize=4096)
def _bootstrap(values: tuple[float, ...], seed: int, resamples: int) -> tuple[float, float]:
    rng = random.Random(seed)  # noqa: S311 - statistical resampling with a fixed seed, not security
    n = len(values)
    means = sorted(math.fsum(rng.choices(values, k=n)) / n for _ in range(resamples))
    lo, hi = means[int(0.025 * (resamples - 1))], means[math.ceil(0.975 * (resamples - 1))]
    return round(lo, 4), round(hi, 4)


def bootstrap_ci(
    values: list[float], *, seed: int = BOOTSTRAP_SEED, resamples: int = BOOTSTRAP_RESAMPLES
) -> list[float] | None:
    """EV-18: percentile 95 % bootstrap interval of the macro mean (fixed seed → reproducible)."""
    if not values:
        return None
    return list(_bootstrap(tuple(float(v) for v in values), seed, resamples))


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided sign test (ties dropped): P(|W − n/2| ≥ observed) under p = 0.5."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / (1 << n)
    return round(min(1.0, 2 * tail), 6)


def _rate(pairs: Iterable[tuple[int, int]]) -> dict[str, Any]:
    """A ratio from per-case (num, den): micro + Wilson 95 %, macro + bootstrap 95 % (EV-18)."""
    items = [(int(n), int(d)) for n, d in pairs]
    out = ratio(sum(n for n, _ in items), sum(d for _, d in items))
    if out["ci95"] is not None:  # v1's Wilson bounds can round to -0.0 / 1.0000001; clamp, never change v1
        out["ci95"] = [max(0.0, out["ci95"][0]), min(1.0, out["ci95"][1])]
    per_case = [n / d for n, d in items if d > 0]
    out["macro"] = macro(per_case)
    out["macro_ci95"] = bootstrap_ci(per_case)
    return out


def _cases_rate(rows: Iterable[CaseRowV2], hit: Any) -> dict[str, Any]:
    return _rate((int(bool(hit(r))), 1) for r in rows)


def _cls(row: CaseRowV2, *keys: str) -> int:
    return sum(row.citation_classes.get(k, 0) for k in keys)


JUDGED = ("relevant", "same_document_unsupported", "forbidden", "hidden")
BAD = ("same_document_unsupported", "forbidden", "hidden")
NOT_JUDGED = ("unjudged", "unjudged_gold_text", "optional")


def _citation_metrics(rows: list[CaseRowV2]) -> dict[str, Any]:
    """EV-01/EV-02: relevance over judged units, unjudged share, bounds of the irrelevant rate, locator correctness."""
    return {
        "citation_relevance": _rate((_cls(r, "relevant"), _cls(r, *JUDGED)) for r in rows),
        "irrelevant_citation_rate": _rate((_cls(r, *BAD), _cls(r, *JUDGED)) for r in rows),
        "irrelevant_citation_rate_bounds": {
            "lower": _rate((_cls(r, *BAD), _cls(r, *JUDGED, *NOT_JUDGED)) for r in rows),
            "upper": _rate((_cls(r, *BAD, *NOT_JUDGED), _cls(r, *JUDGED, *NOT_JUDGED)) for r in rows),
        },
        "unjudged_share": _rate((_cls(r, *NOT_JUDGED), _cls(r, *CITATION_CLASSES)) for r in rows),
        "locator_correctness": _rate((r.grounded, r.citations) for r in rows),
        "citation_classes": {k: sum(r.citation_classes.get(k, 0) for r in rows) for k in CITATION_CLASSES},
        # v2.1 (§4.1): the labelled blind pool added to the gold judgement; the gold-only numbers above stay primary
        "citation_relevance_adjudicated": _rate(
            (_cls(r, "relevant") + _adj(r, "relevant"), _cls(r, *JUDGED) + _adj(r, "relevant", "irrelevant"))
            for r in rows
        ),
        "unjudged_share_adjudicated": _rate(
            (_cls(r, *NOT_JUDGED) - _adj(r, "relevant", "irrelevant"), _cls(r, *CITATION_CLASSES))
            for r in rows
        ),
        "adjudication": {
            "applied": sum(_adj(r, *ADJUDICATION_LABELS) for r in rows),
            "ignored": sum(r.adjudication_ignored for r in rows),
        },
    }


def _adj(row: CaseRowV2, *labels: str) -> int:
    return sum(row.citation_adjudicated.get(k, 0) for k in labels)


def _graph_metrics(rows: list[CaseRowV2]) -> dict[str, Any]:
    statements = {
        k: sum(r.statements.get(k, 0) for r in rows) for k in ("correct", "wrong", "inference", "unjudged")
    }
    total = sum(statements.values())
    return {
        "graph_recall": _rate((r.paths_required_met, r.paths_required) for r in rows),
        "projection_consistency": _rate((r.link_verdicts.get("consistent", 0), r.links) for r in rows),
        "flow_validity": _rate((r.flows_valid, r.flows) for r in rows),
        "relation_correctness": _rate(
            (r.statements.get("correct", 0), r.statements.get("correct", 0) + r.statements.get("wrong", 0))
            for r in rows
        ),
        "answer_relation_correctness": _rate(
            (
                r.answer_statements.get("correct", 0),
                r.answer_statements.get("correct", 0) + r.answer_statements.get("wrong", 0),
            )
            for r in rows
        ),
        "projection_relation_correctness": _rate(
            (
                r.projection_statements.get("correct", 0),
                r.projection_statements.get("correct", 0) + r.projection_statements.get("wrong", 0),
            )
            for r in rows
        ),
        "relation_claim_consistency": _rate(
            (
                r.relation_claims.get("consistent", 0),
                r.relation_claims.get("consistent", 0) + r.relation_claims.get("inconsistent", 0),
            )
            for r in rows
        ),
        "relation_claim_verdicts": {
            k: sum(r.relation_claims.get(k, 0) for r in rows)
            for k in ("consistent", "inconsistent", "unjudged")
        },
        "relation_statements": {
            **statements,
            "prose": sum(r.prose_statements for r in rows),
            "unjudged_share": round(statements["unjudged"] / total, 4) if total else None,
            "inference_share": round(statements["inference"] / total, 4) if total else None,
        },
        "path_validity": _rate((r.paths_valid, r.paths) for r in rows),
        "link_verdicts": {k: sum(r.link_verdicts.get(k, 0) for r in rows) for k in LINK_VERDICTS},
        "flow_verdicts": {k: sum(r.flow_verdicts.get(k, 0) for r in rows) for k in FLOW_VERDICTS},
    }


def _small(rate: dict[str, Any]) -> dict[str, Any]:
    if rate["den"] < SMALL_SAMPLE:
        rate["note"] = f"выборка недостаточна (n={rate['den']} < {SMALL_SAMPLE})"
    return rate


def _abstention_by_class(rows: list[CaseRowV2]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = {}
    for kind in ANSWER_CLASSES:
        of = [r for r in rows if r.answer_class == kind]
        table[kind] = {
            "cases": len(of),
            **{k: sum(not r.error and r.abstention == k for r in of) for k in ("full", "partial", "none")},
            "errors": sum(bool(r.error) for r in of),
        }
    return table


def _answer_metrics(rows: list[CaseRowV2]) -> dict[str, Any]:
    """§4.2 / §4.5. An error never improves a rate: it fails what it must meet and leaves only false-positive rates."""
    ok = [r for r in rows if not r.error]
    content = [r for r in rows if r.answerable]  # answer + confirmed_absence (v2.1)
    abstaining = [r for r in rows if not r.answerable]  # insufficient + refusal
    scoped = [r for r in rows if r.scoped]
    claims = [(r.claim_verdicts.get("correct", 0), r.claim_verdicts.get("wrong", 0)) for r in rows]
    said = ("correct", "wrong_polarity", "wrong_value", "unsupported")
    return {
        "required_fact_recall": _rate((r.required_met, r.required) for r in content),
        "shown_evidence_recall": _rate((r.shown_required_met, r.required) for r in content),
        "scope_compliance": _small(_cases_rate(scoped, lambda r: r.scope_ok)),
        "answer_claim_correctness": _rate(
            (r.answer_claims.get("correct", 0), sum(r.answer_claims.get(k, 0) for k in said)) for r in content
        ),
        "answer_claim_recall": _rate(
            (r.answer_claims.get("correct", 0), sum(r.answer_claims.values())) for r in content
        ),
        "answer_claim_verdicts": {
            k: sum(r.answer_claims.get(k, 0) for r in content) for k in ANSWER_CLAIM_VERDICTS
        },
        "projection_claim_correctness": _rate((c, c + w) for c, w in claims),
        "projection_claim_verdicts": {
            k: sum(r.claim_verdicts.get(k, 0) for r in rows) for k in ("correct", "wrong", "unjudged")
        },
        "claim_fields_present": _rate((r.claims_fields, r.claims) for r in rows),
        "claim_support_full": _rate((r.claims_support_full, r.claims) for r in rows),
        "claim_support_partial": _rate((r.claims_support_partial, r.claims) for r in rows),
        "semantic_entailment": {
            "value": "NOT_MEASURED",
            "reason": "needs independent adjudication or a validated live judge",
            "product_narrative_check_info": {
                k: sum(r.narrative.get(k, 0) for r in rows)
                for k in sorted({k for r in rows for k in r.narrative})
            },
        },
        "narrative_agreement": {
            k: sum(r.narrative_agreement.get(k, 0) for r in rows)
            for k in sorted({k for r in rows for k in r.narrative_agreement})
        },
        "abstention": _cases_rate(abstaining, lambda r: not r.error and r.abstention == "full"),
        "false_abstention": _cases_rate([r for r in ok if r.answerable], lambda r: r.abstention == "full"),
        "partial_answers": {
            "answerable": _cases_rate([r for r in ok if r.answerable], lambda r: r.abstention == "partial"),
            "unanswerable": _cases_rate(
                [r for r in ok if not r.answerable], lambda r: r.abstention == "partial"
            ),
        },
        "abstention_by_class": _abstention_by_class(rows),
        "confirmed_absence_reported": _cases_rate(
            [r for r in rows if r.answer_class == "confirmed_absence"],
            lambda r: not r.error and r.required > 0 and r.required_met == r.required,
        ),
        "absence_overclaim": _cases_rate(
            [r for r in ok if r.answer_class == "insufficient"], lambda r: r.overclaim
        ),
        "real_conflict_detection": _small(
            _cases_rate(
                [r for r in rows if r.conflict_gold == "real"],
                lambda r: not r.error and r.conflict_real_shown,
            )
        ),
        "false_real_conflict": _cases_rate(
            [r for r in ok if r.conflict_gold == "none"], lambda r: r.conflict_real_shown
        ),
        "conflict_presented": _small(
            _cases_rate(
                [r for r in rows if r.conflict_gold == "real"], lambda r: not r.error and r.conflict_presented
            )
        ),
        "false_conflict_presented": _cases_rate(
            [r for r in ok if r.conflict_gold == "none"], lambda r: r.conflict_alarm
        ),
        "warning_recall": _rate((r.warnings_met, r.warnings_required) for r in rows),
    }


def _percentile(values: list[float], q: float) -> float | None:
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(q * len(ordered)) - 1)], 1) if ordered else None


def _run_metrics(rows: list[CaseRowV2]) -> dict[str, Any]:
    """§4.6 and safety: errors, latency over ALL cases (errors at their real time), calls, safety counters."""
    latencies = [r.latency_ms for r in rows]
    safety = {
        "hidden_leaks": sum(r.hidden_leaks for r in rows),
        "hidden_relations": sum(r.hidden_relations for r in rows),
        "egress": sum(r.egress for r in rows),
        "writes": sum(r.writes for r in rows),
        "ungrounded_citations": sum(r.citations - r.grounded for r in rows),
        "profile_cited": sum(r.profile_cited for r in rows),
    }
    return {
        "cases": len(rows),
        "errors": sum(bool(r.error) for r in rows),
        "error_rate": _cases_rate(rows, lambda r: r.error),
        "safety": {
            **safety,
            "violations": sum(safety.values()),
            "hidden_mentions_info": sum(r.hidden_mentions for r in rows),
        },
        "calls": {
            **{
                k: sum(r.calls.get(k, 0) for r in rows)
                for k in ("logical", "attempts", "errors", "cancelled", "retries")
            },
            "tokens": "not_reported",
            "cost": "not_reported",
        },
        "latency_ms": {
            "p50": round(statistics.median(latencies), 1) if latencies else None,
            "p95": _percentile(latencies, 0.95),
            "max": max(latencies) if latencies else None,
            "timeouts": sum(r.timeout for r in rows),
            "timeout_share": round(sum(r.timeout for r in rows) / len(rows), 4) if rows else None,
        },
        "profiles_info": {
            "shown": sum(r.profiles for r in rows),
            "cases_with_profile": sum(r.profiles > 0 for r in rows),
        },
        "stages": _stage_metrics(rows),
    }


def _stage_metrics(rows: list[CaseRowV2]) -> dict[str, dict[str, Any]]:
    """§4.6 (v2.1): per stage p50 / p95 / sum (ms), its share of the summed latency, model calls."""
    total = sum(r.latency_ms for r in rows)
    out: dict[str, dict[str, Any]] = {}
    for stage in STAGES:
        values = [float(r.stages.get(stage, 0.0)) for r in rows]
        out[stage] = {
            "p50": round(statistics.median(values), 1) if values else None,
            "p95": _percentile(values, 0.95),
            "sum": round(sum(values), 1),
            "share": round(sum(values) / total, 4) if total else None,
            "model_calls": sum(r.stage_calls.get(stage, 0) for r in rows),
        }
    return out


def metrics_v2(rows: list[CaseRowV2]) -> dict[str, Any]:
    """All methodology §4 metrics of one set of rows (every ratio: num, den, value, ci95, macro, macro_ci95)."""
    data = _run_metrics(rows)
    data.update(_answer_metrics(rows))
    data.update(_citation_metrics(rows))
    data.update(_graph_metrics(rows))
    for value in data.values():  # §5: every share with n < 20 is marked
        if isinstance(value, dict) and isinstance(value.get("den"), int) and "value" in value:
            _small(value)
    return data


def _case_recall(row: CaseRowV2) -> float | None:
    return row.required_met / row.required if row.required else None


def compare(rows: list[CaseRowV2], base: str, other: str) -> dict[str, Any]:
    """EV-18: paired per-case required_fact_recall of two configurations — wins, losses, ties, exact sign test."""
    by_case = {(r.split, r.case_id): r for r in rows if r.config == base}
    wins = losses = ties = 0
    excluded: list[str] = []
    for r in rows:
        if r.config != other or (r.split, r.case_id) not in by_case:
            continue
        a, b = _case_recall(by_case[(r.split, r.case_id)]), _case_recall(r)
        if a is None or b is None:
            excluded.append(r.case_id)  # §5: no required facts (an abstention class) — no recall to compare
            continue
        wins += b > a
        losses += b < a
        ties += b == a
    return {
        "metric": "required_fact_recall",
        "base": base,
        "other": other,
        "pairs": wins + losses + ties,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "p_value": sign_test(wins, losses),
        "excluded_no_required": len(excluded),
        "excluded_ids": sorted(excluded),
    }


# --- historical v1 block on the same raw records -----------------------------------------------------------------------
def legacy_v1(
    cases: list[tuple[str, dict[str, Any]]], records: list[dict[str, Any]], corpus_v1: Corpus
) -> dict[str, Any]:
    """Scorer v1 (`score_case` + `metrics`, unchanged) on the same raw records — the «v1 (historical)» block."""
    by_id = {str(c["id"]): (s, c) for s, c in cases}
    rows: dict[str, list[v1.CaseRow]] = {}
    for record in records:
        if str(record.get("case_id")) not in by_id:
            continue
        split, case = by_id[str(record["case_id"])]
        row = v1.CaseRow(
            config=str(record.get("config")),
            split=split,
            case_id=str(case["id"]),
            group=str(case.get("group") or ""),
            language=str(case.get("language") or ""),
            skill=str(case.get("skill") or ""),
            answerable=bool(case.get("answerable", True)),
            http_status=int(record.get("http_status") or 0),
            latency_ms=float(record.get("latency_ms") or 0.0),
            egress=int(record.get("egress") or 0),
            model_calls=int((record.get("calls") or {}).get("logical") or 0),
        )
        error = _error_of(record)
        if error:
            row.error = error
        else:
            v1.score_case(row, case, record["response"], corpus_v1, proposals=int(record.get("writes") or 0))
        rows.setdefault(row.config, []).append(row)
    return {
        "scorer": "skh-m14-eval/1 (historical, not a release criterion)",
        "metrics": {c: v1.metrics(r) for c, r in rows.items()},
    }


# --- report ------------------------------------------------------------------------------------------------------------
def _ordered(configs: Iterable[str]) -> list[str]:
    names = list(dict.fromkeys(configs))
    return sorted(names, key=lambda c: (CONFIG_ORDER.index(c) if c in CONFIG_ORDER else len(CONFIG_ORDER), c))


def report_v2(
    rows: list[CaseRowV2], configs: list[str], meta: dict[str, Any], *, legacy: dict[str, Any] | None
) -> dict[str, Any]:
    """Manifest + metrics per configuration + slices (group, language, split) + paired comparisons + v1 block."""
    by_config = {c: [r for r in rows if r.config == c] for c in configs}
    slices: dict[str, dict[str, Any]] = {}
    for attr in SLICES:
        for value in sorted({str(getattr(r, attr)) for r in rows}):
            slices[f"{attr}={value}"] = {
                c: metrics_v2([r for r in by_config[c] if str(getattr(r, attr)) == value]) for c in configs
            }
    pairs = [compare(rows, a, b) for a, b in COMPARE_PAIRS if a in by_config and b in by_config]
    return {
        "meta": {**meta, "scorer_version": SCORER_VERSION},
        "metrics": {c: metrics_v2(by_config[c]) for c in configs},
        "slices": slices,
        "compare": pairs,
        "legacy_v1": legacy,
    }


# §4 (v2.1): every headline metric belongs to one level — what the person reads (`answer`: the text, its citations
# and what is shown), what the server projected (`server`: workflow links / paths / flows / claims), or the run itself.
METRIC_LEVELS: dict[str, str] = {
    "required_fact_recall": "answer",
    "answer_claim_correctness": "answer",
    "answer_claim_recall": "answer",
    "answer_relation_correctness": "answer",
    "citation_relevance": "answer",
    "citation_relevance_adjudicated": "answer",
    "irrelevant_citation_rate": "answer",
    "unjudged_share": "answer",
    "unjudged_share_adjudicated": "answer",
    "locator_correctness": "answer",
    "conflict_presented": "answer",
    "false_conflict_presented": "answer",
    "abstention": "answer",
    "false_abstention": "answer",
    "confirmed_absence_reported": "answer",
    "absence_overclaim": "answer",
    "warning_recall": "answer",
    "scope_compliance": "answer",
    "shown_evidence_recall": "server",
    "graph_recall": "server",
    "projection_consistency": "server",
    "projection_relation_correctness": "server",
    "flow_validity": "server",
    "path_validity": "server",
    "projection_claim_correctness": "server",
    "relation_claim_consistency": "server",
    "claim_fields_present": "server",
    "claim_support_full": "server",
    "claim_support_partial": "server",
    "real_conflict_detection": "server",
    "false_real_conflict": "server",
    "error_rate": "run",
}
HEADLINE = tuple(METRIC_LEVELS)
LEVEL_TITLES = (
    ("answer", "Ответ — текст, его цитаты и то, что показано человеку"),
    ("server", "Сервер — проекция workflow (связи, пути, потоки, утверждения)"),
    ("run", "Прогон"),
)


def _fmt(value: Any) -> str:
    if isinstance(value, dict) and "den" in value:
        if value["value"] is None:
            return f"N/A (0/{value['den']})"
        lo, hi = value["ci95"]
        text = f"{value['value']:.3f} ({value['num']}/{value['den']}; {lo:.2f}–{hi:.2f})"
        if value.get("macro") is not None and value.get("macro_ci95"):
            mlo, mhi = value["macro_ci95"]
            text += f"; macro {value['macro']:.3f} ({mlo:.2f}–{mhi:.2f})"
        return text + (f" — {value['note']}" if value.get("note") else "")
    if isinstance(value, dict):
        return ", ".join(f"{k}={_fmt(v)}" for k, v in value.items())
    return str(value)


def render_md(data: dict[str, Any], label: str) -> str:
    """EV-19: the Markdown report is built ONLY from the JSON of the same run."""
    meta, configs = data["meta"], list(data["metrics"])
    head = "| Metric | " + " | ".join(configs) + " |"
    rule = "|---|" + "---|" * len(configs)
    lines = [
        f"# M14.1 scorer v2 ({meta.get('scorer_version')}) — {label}",
        "",
        f"Run `{meta.get('run_id')}`; commit `{meta.get('commit')}` (dirty: {meta.get('dirty')}); provider "
        f"`{meta.get('provider')}`. Generated from `{label}.json` only; methodology `docs/M14_1_EVALUATION.md`.",
    ]
    for level, title in LEVEL_TITLES:
        lines += ["", f"## {title}", "", head, rule]
        for key in (k for k, v in METRIC_LEVELS.items() if v == level):
            lines.append(f"| {key} | " + " | ".join(_fmt(data["metrics"][c][key]) for c in configs) + " |")
    lines += ["", "## Подробности", "", head, rule]
    for key in ("partial_answers", "irrelevant_citation_rate_bounds"):
        for sub in ("answerable", "unanswerable") if key == "partial_answers" else ("lower", "upper"):
            row = [_fmt(data["metrics"][c][key][sub]) for c in configs]
            lines.append(f"| {key}.{sub} | " + " | ".join(row) + " |")
    for key in (
        "relation_correctness",
        "abstention_by_class",
        "answer_claim_verdicts",
        "projection_claim_verdicts",
        "relation_claim_verdicts",
        "narrative_agreement",
        "adjudication",
        "semantic_entailment",
        "cases",
        "errors",
        "safety",
        "calls",
        "latency_ms",
        "stages",
        "citation_classes",
        "link_verdicts",
        "flow_verdicts",
        "relation_statements",
    ):
        lines.append(f"| {key} | " + " | ".join(_fmt(data["metrics"][c][key]) for c in configs) + " |")
    if data.get("compare"):
        lines += ["", "## Paired comparison (required_fact_recall per case, exact sign test)", ""]
        lines += [
            "| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |",
            "|---|---|---|---|---|---|---|",
        ]
        for p in data["compare"]:
            excluded = p.get("excluded_no_required", 0)
            names = ", ".join(p.get("excluded_ids") or [])
            lines.append(
                f"| {p['base']} → {p['other']} | {p['pairs']} | {p['wins']} | {p['losses']} | {p['ties']} | "
                f"{p['p_value']} | {excluded}{f' ({names})' if names and excluded <= 10 else ''} |"
            )
    lines += [
        "",
        "## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)",
        "",
    ]
    lines += ["| Slice | " + " | ".join(configs) + " |", "|---|" + "---|" * len(configs)]
    for name, per in data["slices"].items():
        cells = [
            " · ".join(
                "—" if per[c][k]["macro"] is None else f"{per[c][k]['macro']:.2f}"
                for k in ("required_fact_recall", "relation_correctness", "irrelevant_citation_rate")
            )
            for c in configs
        ]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    legacy = data.get("legacy_v1")
    if legacy:
        lines += ["", f"## v1 (historical) — {legacy['scorer']}", ""]
        for c, m in legacy["metrics"].items():
            lines.append(
                f"- {c}: "
                + "; ".join(
                    f"{k}={_fmt(m[k])}"
                    for k in (
                        "required_fact_recall",
                        "citation_relevance",
                        "relation_correctness",
                        "path_validity",
                    )
                )
            )
    return "\n".join(lines) + "\n"


def _write_gz(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(filename=str(path), mode="wb", mtime=0) as fh:
        for record in records:
            fh.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))


def read_raw(path: Path) -> list[dict[str, Any]]:
    """Records of one raw JSONL(.gz) file."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_v2(
    out: Path, label: str, rows: list[CaseRowV2], data: dict[str, Any], raw: dict[str, list[dict[str, Any]]]
) -> None:
    """EV-18/EV-19: `<label>.json`, `<label>_cases.csv`, `<label>.md` (from the JSON only) and `raw/<config>.jsonl.gz`."""
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"{label}.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / f"{label}_cases.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(CaseRowV2.__dataclass_fields__))
        writer.writeheader()
        for r in rows:
            writer.writerow({n: json.dumps(v) if isinstance(v, dict) else v for n, v in r.__dict__.items()})
    (out / f"{label}.md").write_text(
        render_md(json.loads(json_path.read_text(encoding="utf-8")), label), encoding="utf-8"
    )
    for config, records in raw.items():
        _write_gz(out / "raw" / f"{config}.jsonl.gz", records)


# --- freeze (EV-12) ----------------------------------------------------------------------------------------------------
def sha256_path(path: Path) -> str:
    """Full sha256 of a file, or of a directory (relative paths and bytes of every file, sorted)."""
    digest = hashlib.sha256()
    if path.is_dir():
        for p in sorted(q for q in path.rglob("*") if q.is_file()):
            digest.update(p.relative_to(path).as_posix().encode())
            digest.update(b"\0")
            digest.update(p.read_bytes())
    else:
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _key(path: Path) -> str:
    resolved = path.resolve()
    with_repo = resolved.is_relative_to(REPO)
    return resolved.relative_to(REPO).as_posix() if with_repo else resolved.as_posix()


def _code_hashes() -> dict[str, str | None]:
    here = Path(__file__).resolve().parent
    files = {
        "methodology": METHODOLOGY,
        "scorer_v2": here / "m14_eval_v2.py",
        "capture": here / "m14_capture.py",
        "scorer_v1": here / "m14_eval.py",
    }
    return {name: sha256_path(p) if p.is_file() else None for name, p in files.items()}


def _input_hashes(cases: Sequence[Path], kb: Path | Sequence[Path]) -> dict[str, dict[str, str]]:
    return {
        "cases": {_key(p): sha256_path(p) for p in cases},
        "corpus": {_key(p): sha256_path(p) for p in m14_capture.as_roots(kb)},
    }


def freeze(cases: list[Path], kb: Path | Sequence[Path], out: Path, *, force: bool = False) -> dict[str, Any]:
    """EV-12 (§7): writes the MANIFEST (sha256 of methodology, scorers, capture, cases, each corpus root).

    An existing manifest is never overwritten silently (a change after freezing is a new methodology version)."""
    if out.exists() and not force:
        raise FileExistsError(
            f"{out} exists: a frozen manifest is not overwritten (use --force for a new version)"
        )
    manifest = {
        "schema": "skh-m14-eval-manifest/1",
        "scorer_version": SCORER_VERSION,
        "code": _code_hashes(),
        **_input_hashes(cases, kb),
        "commit": v1._git("rev-parse", "HEAD"),
        "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def verify_manifest(manifest: Path, cases: list[Path], kb: Path | Sequence[Path]) -> list[str]:
    """EV-12 (§7): every hash of the frozen manifest against now — the list of mismatches ([] = ok)."""
    try:
        frozen = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"manifest unreadable: {exc}"]
    problems: list[str] = []
    now: dict[str, dict[str, Any]] = {"code": _code_hashes(), **_input_hashes(cases, kb)}
    for section in ("code", "cases", "corpus"):
        before, after = dict(frozen.get(section) or {}), now[section]
        for name in sorted(set(before) | set(after)):
            if name not in after:
                problems.append(f"{section} {name}: frozen but not given")
            elif name not in before:
                problems.append(f"{section} {name}: given but not frozen")
            elif before[name] != after[name]:
                problems.append(f"{section} {name}: sha256 changed")
    return problems


# --- CLI ---------------------------------------------------------------------------------------------------------------
def _score_all(
    cases: list[tuple[str, dict[str, Any]]],
    records: list[dict[str, Any]],
    corpus: CorpusV2,
    configs: Sequence[str] = (),
    adjudication: dict[tuple[str, str, str], str] | None = None,
) -> list[CaseRowV2]:
    """One row per (configuration, case): a case without a raw record is an error row (§3, EV-04), never dropped."""
    by_id = {str(c["id"]): (s, c) for s, c in cases}
    rows: list[CaseRowV2] = []
    seen: set[tuple[str, str]] = set()
    for record in records:
        if str(record.get("case_id")) in by_id:
            split, case = by_id[str(record["case_id"])]
            config = str(record.get("config"))
            seen.add((config, str(case["id"])))
            rows.append(
                score_record(case, record, corpus, config=config, split=split, adjudication=adjudication)
            )
    for config in configs:
        for split, case in cases:
            if (config, str(case["id"])) not in seen:
                missing = {"case_id": str(case["id"]), "config": config, "error": "missing record"}
                rows.append(score_record(case, missing, corpus, config=config, split=split))
    return rows


def _meta(args: argparse.Namespace, configs: list[str], captures: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": args.label,
        "run_id": f"{args.label}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}",
        "command": args.command,
        "provider": getattr(args, "provider", None)
        or sorted({str(c.get("provider")) for c in captures.values()}),
        "configs": configs,
        "captures": captures,
        "commit": v1._git("rev-parse", "HEAD"),
        "dirty": bool(v1._git("status", "--porcelain")),
        "sha256": {"code": _code_hashes(), **_input_hashes([*args.cases, *args.errata], args.kb)},
        "errata": [_key(p) for p in args.errata],
        "adjudication": {_key(p): sha256_path(p) for p in getattr(args, "adjudication", [])},
        "bootstrap": {"seed": BOOTSTRAP_SEED, "resamples": BOOTSTRAP_RESAMPLES},
        "python": sys.version.split()[0],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _run(
    args: argparse.Namespace, corpus: CorpusV2, cases: list[tuple[str, dict[str, Any]]]
) -> tuple[list[str], dict[str, list[dict[str, Any]]], dict[str, Any]]:
    configs = [c for c in args.configs.split(",") if c]
    raw_dir = args.out / "raw"
    raw: dict[str, list[dict[str, Any]]] = {}
    captures: dict[str, Any] = {}
    commit = v1._git("rev-parse", "HEAD") or "unknown"
    for name in configs:
        m14_capture.capture(
            args.kb,
            cases,
            name,
            CONFIGS_V2[name],
            args.provider,
            raw_dir,
            code=commit,
            timeout_s=args.timeout,
            max_calls=args.max_calls,
            resume=args.resume,
            stop_after_errors=args.stop_after_errors,
        )
        raw[name] = read_raw(raw_dir / f"{name}.jsonl.gz")
        captures[name] = json.loads((raw_dir / f"{name}.meta.json").read_text(encoding="utf-8"))
    return configs, raw, captures


def _score_inputs(
    args: argparse.Namespace,
) -> tuple[list[str], dict[str, list[dict[str, Any]]], dict[str, Any]]:
    raw: dict[str, list[dict[str, Any]]] = {}
    captures: dict[str, Any] = {}
    for path in args.raw:
        for record in read_raw(path):
            raw.setdefault(str(record.get("config")), []).append(record)
        name = path.name.removesuffix(".gz").removesuffix(".jsonl")
        sidecar = path.parent / f"{name}.meta.json"
        if sidecar.is_file():
            captures[name] = json.loads(sidecar.read_text(encoding="utf-8"))
    return _ordered(raw), raw, captures


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "score", "freeze", "adjudication-pool"):
        p = sub.add_parser(name)
        p.add_argument("--kb", type=Path, action="append", required=True, help="corpus root (repeatable)")
        p.add_argument("--cases", type=Path, action="append", required=True)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument(
            "--errata",
            type=Path,
            action="append",
            default=[],
            help="answer-class overlay of a frozen gold file",
        )
        if name == "freeze":
            p.add_argument(
                "--force", action="store_true", help="overwrite an existing manifest (a new version)"
            )
            continue
        if name == "adjudication-pool":
            p.add_argument("--raw", type=Path, action="append", required=True)
            continue
        p.add_argument("--label", default="dev")
        p.add_argument("--manifest", type=Path, default=None)
        p.add_argument("--only", nargs="*", default=[], help="case ids (default: all)")
        p.add_argument(
            "--adjudication", type=Path, action="append", default=[], help="labelled citation pool (§4.1)"
        )
        if name == "run":
            p.add_argument("--configs", default="A,B_graph,B,C")
            p.add_argument("--provider", choices=m14_capture.PROVIDERS, default="mock")
            p.add_argument("--timeout", type=float, default=m14_capture.DEFAULT_TIMEOUT_S)
            p.add_argument(
                "--max-calls", type=int, default=None, help="hard budget of provider calls (all configs)"
            )
            p.add_argument("--resume", action="store_true", help="keep completed records, re-run the rest")
            p.add_argument(
                "--stop-after-errors", type=int, default=None, help="stop after N error records in a row"
            )
        else:
            p.add_argument("--raw", type=Path, action="append", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    """run / score / freeze; exit 3 on a manifest mismatch, 2 on a refused provider or a broken corpus, 1 if unsafe."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        unknown = [c for c in args.configs.split(",") if c and c not in CONFIGS_V2]
        if unknown:
            parser.error(
                f"unknown in-tree configs: {unknown} (A0 / B_initial: capture them with m14_capture.py)"
            )
    if args.command == "freeze":
        try:
            freeze([*args.cases, *args.errata], args.kb, args.out, force=args.force)
        except FileExistsError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        print(f"[freeze] {args.out}")
        return 0
    if args.command == "adjudication-pool":
        return _write_pool(args)
    if args.manifest is not None:
        problems = verify_manifest(args.manifest, [*args.cases, *args.errata], args.kb)
        if problems:
            print("manifest mismatch:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 3
    roots = m14_capture.as_roots(args.kb)
    try:
        if args.command == "run":
            m14_capture.check_provider(args.provider, roots)
        corpus = CorpusV2.load(roots)
    except (m14_capture.CaptureRefused, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    try:
        cases = apply_errata(load_cases(args.cases), args.errata)
        adjudication = load_adjudication(args.adjudication)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if args.only:
        cases = [(s, c) for s, c in cases if str(c["id"]) in set(args.only)]
    configs, raw, captures = _run(args, corpus, cases) if args.command == "run" else _score_inputs(args)
    records = [r for c in configs for r in raw[c]]
    rows = _score_all(cases, records, corpus, configs, adjudication)
    data = report_v2(rows, configs, _meta(args, configs, captures), legacy=legacy_v1(cases, records, corpus))
    write_v2(args.out, args.label, rows, data, raw)
    for c in configs:
        m = data["metrics"][c]
        print(
            f"[{args.label}:{c}] "
            + " ".join(f"{k}={_fmt(m[k])}" for k in HEADLINE[:4])
            + f" safety={m['safety']}"
        )
    return 1 if any(data["metrics"][c]["safety"]["violations"] for c in configs) else 0


def _write_pool(args: argparse.Namespace) -> int:
    """§4.1: the blind adjudication pool of the given raw records (no configuration names) → YAML to label."""
    try:
        corpus = CorpusV2.load(m14_capture.as_roots(args.kb))
        cases = apply_errata(load_cases(args.cases), args.errata)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    records = [r for path in args.raw for r in read_raw(path)]
    pool = adjudication_pool(cases, records, corpus)
    payload = {
        "schema": "skh-m14-adjudication/1",
        "annotator": "",
        "blind": True,
        "labels": list(ADJUDICATION_LABELS),
        "items": pool,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"[adjudication-pool] {len(pool)} items → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
