"""M10 extraction core (docs/RELATIONSHIP_DISCOVERY.md): entity mentions and typed relation CANDIDATES in one document.

* `extract_rules` — deterministic, always available: entity mentions (known keys / names / aliases of the reader's
  registry, key-shaped tokens with a kind cue, `field x` attributes) and a relation only where ONE sentence names both
  endpoints with a predicate cue between them and the kinds fit the ontology. A negated cue is NEGATIVE evidence
  («does not write», «не передаёт»), never a positive candidate; hedged wording marks the candidate `uncertain`.
* `extract_model` — optional: a provider-neutral model proposes hypotheses (discovery_protocol.py); each survives only
  with an exact quote of the document that names BOTH endpoints, no negation and kinds within domain / range. Everything
  else is counted as `unsupported` (a hallucination is never a candidate).
* Resolution never guesses: a name matching several entities is `ambiguous`; an unknown key-shaped name is `new`.
Nothing here writes anything; candidates are hypotheses for human review.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal, Protocol

from app.adapters.ai.base import AIProviderError, RelationDiscoveryRequest
from app.adapters.ai.discovery_protocol import PROMPT_VERSION, ReplyRelation, parse_reply
from app.domain.entities import (
    DOMAIN_RANGE,
    ENTITY_KEY_RE,
    EntityKind,
    EntityPredicate,
    locate_quote,
    normalize_label,
    predicate_allows,
)
from app.services.entity_graph import EntityGraph

Resolution = Literal["resolved", "ambiguous", "new", "unknown"]
CHUNK_CHARS = 6000
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)
_KEY_TOKEN_RE = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)+(?![\w-])")
_ATTRIBUTE_RE = re.compile(
    r"(?i)(?<!\w)(?:field|attribute|column|поле|атрибут|колонк[аиу])\s+`?([A-Za-z_][A-Za-z0-9_]{1,63})`?"
)
_PREFIX_KIND = (
    ("SYS-", "system"),
    ("INT-", "integration"),
    ("DATASET-", "dataset"),
    ("DS-", "dataset"),
    ("ATTR-", "attribute"),
    ("RULE-", "constraint"),
    ("CONSTRAINT-", "constraint"),
    ("BE-", "business_entity"),
)
_CUE_KIND = (
    (re.compile(r"(?i)(?<!\w)(system|systems|система|системы|систему|системе)\W*$"), "system"),
    (
        re.compile(r"(?i)(?<!\w)(integration|интеграция|интеграции|интеграцию|поток|потока)\W*$"),
        "integration",
    ),
    (re.compile(r"(?i)(?<!\w)(dataset|датасет|датасета|датасете|витрина|витрину)\W*$"), "dataset"),
    (re.compile(r"(?i)(?<!\w)(constraint|rule|правило|ограничение)\W*$"), "constraint"),
    (re.compile(r"(?i)(?<!\w)(attribute|field|column|атрибут|поле)\W*$"), "attribute"),
    (re.compile(r"(?i)(?<!\w)(entity|сущность)\W*$"), "business_entity"),
)
_CUES: tuple[tuple[EntityPredicate, re.Pattern[str]], ...] = (
    (
        EntityPredicate.writes_to,
        re.compile(
            r"(?i)(?<!\w)(writes?|wrote|loads?|push(?:es)?|sends?|deliver(?:s)?|stores?|записыва\w*|загружа\w*|пишет|пишут|"
            r"переда[её]т|передают|отправля\w*|выгружа\w*|сохраня\w*)(?!\w)"
        ),
    ),
    (
        EntityPredicate.reads_from,
        re.compile(
            r"(?i)(?<!\w)(reads?|consumes?|pulls?|extracts?|ingests?|fetch(?:es)?|читает|читают|получает|получают|забирает|извлекает)(?!\w)"
        ),
    ),
    (
        EntityPredicate.exposes,
        re.compile(
            r"(?i)(?<!\w)(expos(?:es|e)|exports?|provides?|publish(?:es)?|предоставля\w*|публику\w*|экспортиру\w*)(?!\w)"
        ),
    ),
    (
        EntityPredicate.applies_to,
        re.compile(
            r"(?i)(?<!\w)(appl(?:y|ies)\s+to|constrains?|применя\w*\s+к|действу\w*\s+для|распространя\w*\s+на|ограничива\w*)(?!\w)"
        ),
    ),
    (
        EntityPredicate.has_attribute,
        re.compile(
            r"(?i)(?<!\w)((?:has|have|contains?|includes?)(?:\s+the)?\s+(?:attributes?|fields?|columns?)|содерж\w*|имеет\s+(?:атрибут|поле))(?!\w)"
        ),
    ),
    (EntityPredicate.represents, re.compile(r"(?i)(?<!\w)(represents?|представля\w*)(?!\w)")),
)
NEGATION_RE = re.compile(
    r"(?i)((?<!\w)not(?!\w)|n['’]t(?!\w)|(?<!\w)cannot(?!\w)|(?<!\w)never(?!\w)|(?<!\w)no longer(?!\w)|"
    # a contraction without its apostrophe: what normalize_label leaves of «doesn't» (DEF-26)
    r"(?<!\w)(?:do|does|did|is|are|was|were|has|have|had|should|could|would|must|need)nt(?!\w)|"
    r"(?<!\w)false that(?!\w)|"
    r"(?<!\w)не(?!\w)|(?<!\w)нет(?!\w)|(?<!\w)никогда(?!\w)|(?<!\w)неверно(?!\w)|(?<!\w)неправда(?!\w))"
)
# A contrast starts a new clause: «X writes into A but does not write into B» — the negation belongs to B only.
CONTRAST_RE = re.compile(
    r"(?i)(;|(?<!\w)(?:but|however|whereas|while|though|although|yet|но|однако|а|зато|тогда как)(?!\w))"
)
HEDGE_RE = re.compile(
    r"(?i)(?<!\w)(may|might|could|should|planned|proposed?|proposes|может|могут|планиру\w*|предлага\w*|предполага\w*|проект\w*)(?!\w)"
)
MAX_GAP = 160
MAX_QUOTE = 500  # a declaration quote (domain/entities.py MAX_QUOTE_CHARS)


def negated(text: str, cue_start: int, cue_end: int) -> bool:
    """A negation anywhere in the clause of the cue, from the last contrast before it up to the cue itself
    («does not, in the current setup, write», «It is not true that X writes», «Неверно, что X записывает»)."""
    clause_start = 0
    for m in CONTRAST_RE.finditer(text, 0, cue_start):
        clause_start = m.end()
    return NEGATION_RE.search(text[clause_start:cue_end]) is not None


def _named(text: str, label: str) -> tuple[int, int] | None:
    """The span of `label` in `text` on word boundaries (case, «ё», markup quotes ignored); None for < 2 characters."""
    needle = normalize_label(label)
    if len(needle) < 2:
        return None
    match = re.search(
        rf"(?<![\w-]){re.escape(needle).replace(chr(92) + ' ', chr(92) + 's+')}(?![\w-])",
        normalize_label(text),
    )
    return (match.start(), match.end()) if match else None


# --- inputs -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceText:
    document_id: str
    revision: str
    status: str
    title: str
    body: str


@dataclass(frozen=True)
class Chunk:
    heading: str | None
    start: int
    end: int
    text: str


def sections(body: str) -> list[Chunk]:
    """Section-level chunks with stable offsets into the body (a heading starts a chunk; very long sections are cut at
    blank lines so a model call stays bounded)."""
    starts = [(m.start(), m.group(2).strip()) for m in _HEADING_RE.finditer(body)]
    bounds: list[tuple[int, int, str | None]] = []
    if not starts or starts[0][0] > 0:
        bounds.append((0, starts[0][0] if starts else len(body), None))
    for i, (start, heading) in enumerate(starts):
        bounds.append((start, starts[i + 1][0] if i + 1 < len(starts) else len(body), heading))
    chunks: list[Chunk] = []
    for start, end, heading in bounds:
        if not body[start:end].strip():
            continue
        cursor = start
        while end - cursor > CHUNK_CHARS:
            cut = body.rfind("\n\n", cursor, cursor + CHUNK_CHARS)
            cut = cut if cut > cursor else cursor + CHUNK_CHARS
            chunks.append(Chunk(heading, cursor, cut, body[cursor:cut]))
            cursor = cut
        chunks.append(Chunk(heading, cursor, end, body[cursor:end]))
    return chunks


@dataclass
class Registry:
    """Entities the reader may see (verified graph, optionally + entities declared in a staged M8 batch)."""

    labels: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # normalized label → [(id, kind)]
    keys: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # casefolded key → [(id, kind)]
    document_ids: frozenset[str] = frozenset()
    known: list[tuple[str, str, str]] = field(default_factory=list)  # (key, kind, name) for a model prompt
    _pattern: re.Pattern[str] | None = None

    def add(self, entity_id: str, kind: str, key: str, labels: Iterable[str]) -> None:
        entry = (entity_id, kind)
        if entry not in self.keys.setdefault(key.casefold(), []):
            self.keys[key.casefold()].append(entry)
            self.known.append((key, kind, next(iter(labels), key)))
        for label in {key, *labels}:
            bucket = self.labels.setdefault(normalize_label(label), [])
            if entry not in bucket:
                bucket.append(entry)
        self._pattern = None

    @classmethod
    def from_graph(cls, graph: EntityGraph, *, document_ids: Iterable[str] = ()) -> Registry:
        """Only VERIFIED entities resolve: a candidate is never anchored to a draft or deprecated declaration."""
        registry = cls(document_ids=frozenset(d.casefold() for d in document_ids))
        for ent in sorted(graph.entities.values(), key=lambda e: e.id):
            if ent.status == "verified":
                registry.add(ent.id, ent.kind, ent.key, (ent.canonical_name, *ent.aliases))
        return registry

    def lookup(self, label: str) -> tuple[Resolution, list[tuple[str, str]]]:
        found = self.keys.get(label.strip().casefold()) or self.labels.get(normalize_label(label)) or []
        if not found:
            return "unknown", []
        return ("resolved" if len(found) == 1 else "ambiguous"), sorted(found)

    @property
    def pattern(self) -> re.Pattern[str] | None:
        if self._pattern is None and self.labels:
            words = sorted({w for w in self.labels if len(w) >= 2}, key=len, reverse=True)
            alternation = "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in words)
            self._pattern = re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])", re.IGNORECASE)
        return self._pattern


# --- outputs ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Endpoint:
    label: str
    kind: str | None
    resolution: Resolution
    entity_id: str | None = None
    candidates: tuple[str, ...] = ()
    proposed_key: str | None = None

    @property
    def ref(self) -> str:
        return self.entity_id or f"label:{normalize_label(self.label)}"


@dataclass(frozen=True)
class Candidate:
    source_doc_id: str
    source_revision: str
    source_status: str
    subject: Endpoint
    predicate: str
    object: Endpoint
    section: str | None
    start_offset: int
    end_offset: int
    excerpt: str
    excerpt_hash: str
    method: Literal["rule", "model"]
    certainty: Literal["explicit", "uncertain"]
    explanation: str
    confidence: float | None = None
    model_provider: str | None = None
    model_version: str | None = None
    prompt_version: str | None = None

    @property
    def triple_key(self) -> str:
        return f"{self.subject.ref}|{self.predicate}|{self.object.ref}"


@dataclass(frozen=True)
class Negative:
    source_doc_id: str
    source_revision: str
    subject: Endpoint
    predicate: str
    object: Endpoint
    excerpt: str
    start_offset: int
    end_offset: int

    @property
    def subject_label(self) -> str:
        return self.subject.label

    @property
    def object_label(self) -> str:
        return self.object.label

    @property
    def triple_key(self) -> str:
        return f"{self.subject.ref}|{self.predicate}|{self.object.ref}"


@dataclass(frozen=True)
class Unsupported:
    reason: str  # quote_not_found | endpoint_not_in_quote | negated | domain_range | unknown_predicate
    subject: str
    predicate: str
    object: str
    quote: str | None


@dataclass
class Extraction:
    candidates: list[Candidate] = field(default_factory=list)
    negatives: list[Negative] = field(default_factory=list)
    unsupported: list[Unsupported] = field(default_factory=list)
    new_entities: list[Endpoint] = field(default_factory=list)
    mentions: list[Endpoint] = field(default_factory=list)  # every typed entity mention (evaluation, UI)
    model_calls: int = 0
    model_error: str | None = None


# --- helpers ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Mention:
    label: str
    start: int
    end: int
    kind: str | None
    resolution: Resolution
    ids: tuple[str, ...]


def _sentences(text: str) -> list[tuple[int, int]]:
    """Sentence spans: a sentence ends at . ! ? ; followed by whitespace, at a blank line, or before a list / table /
    heading line. A wrapped line inside a paragraph does not end a sentence."""
    breaks = [0]
    for m in re.finditer(r"(?<=[.!?;:])\s+(?=\S)|\n\s*\n|\n(?=\s*(?:[-*+|#>]|\d+[.)]\s))", text):
        breaks.append(m.end())
    breaks.append(len(text))
    spans = []
    for a, b in pairwise(breaks):
        segment = text[a:b]
        lead = len(segment) - len(segment.lstrip())
        trail = len(segment.rstrip())
        if trail > lead:
            spans.append((a + lead, a + trail))
    return spans


def _kind_of_key(token: str) -> str | None:
    return next((kind for prefix, kind in _PREFIX_KIND if token.startswith(prefix)), None)


def _cue_kind(before: str) -> str | None:
    tail = before[-40:]
    return next((kind for pattern, kind in _CUE_KIND if pattern.search(tail)), None)


def _proposed_key(label: str, kind: str | None) -> str | None:
    if ENTITY_KEY_RE.fullmatch(label):
        return label
    if kind == "attribute" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", label):
        key = "ATTR-" + re.sub(r"[^A-Z0-9]+", "-", label.upper()).strip("-")
        return key if ENTITY_KEY_RE.fullmatch(key) else None
    return None


def _endpoint(m: _Mention) -> Endpoint:
    if m.resolution == "resolved":
        return Endpoint(m.label, m.kind, "resolved", entity_id=m.ids[0])
    if m.resolution == "ambiguous":
        return Endpoint(m.label, m.kind, "ambiguous", candidates=m.ids)
    return Endpoint(m.label, m.kind, m.resolution, proposed_key=_proposed_key(m.label, m.kind))


def _mentions(text: str, base: int, registry: Registry, doc_kinds: dict[str, str]) -> list[_Mention]:
    found: list[_Mention] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    if registry.pattern is not None:
        for m in registry.pattern.finditer(text):
            state, hits = registry.lookup(m.group(0))
            if state == "unknown":
                continue
            kinds = {k for _, k in hits}
            found.append(
                _Mention(
                    m.group(0),
                    base + m.start(),
                    base + m.end(),
                    kinds.pop() if len(kinds) == 1 else None,
                    state,
                    tuple(i for i, _ in hits),
                )
            )
            taken.append((m.start(), m.end()))
    for m in _ATTRIBUTE_RE.finditer(text):
        a, b = m.start(1), m.end(1)
        if free(a, b):
            state, hits = registry.lookup(m.group(1))
            found.append(
                _Mention(
                    m.group(1),
                    base + a,
                    base + b,
                    "attribute",
                    state if state != "unknown" else "new",
                    tuple(i for i, _ in hits),
                )
            )
            taken.append((a, b))
    for m in _KEY_TOKEN_RE.finditer(text):
        token = m.group(0)
        if not free(m.start(), m.end()) or token.casefold() in registry.document_ids:
            continue
        kind = _kind_of_key(token) or _cue_kind(text[: m.start()]) or doc_kinds.get(token)
        if kind:
            doc_kinds.setdefault(token, kind)
        found.append(_Mention(token, base + m.start(), base + m.end(), kind, "new", ()))
        taken.append((m.start(), m.end()))
    return sorted(found, key=lambda x: x.start)


def _typed_keys(body: str, registry: Registry) -> dict[str, str]:
    """Kinds of key-shaped names a document states anywhere («System ARIS-DEMO …»): later untyped mentions reuse them."""
    kinds: dict[str, str] = {}
    for m in _KEY_TOKEN_RE.finditer(body):
        token = m.group(0)
        if token.casefold() in registry.document_ids:
            continue
        kind = _kind_of_key(token) or _cue_kind(body[: m.start()])
        if kind:
            kinds.setdefault(token, kind)
    return kinds


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _section_at(chunks: list[Chunk], offset: int) -> str | None:
    return next((c.heading for c in chunks if c.start <= offset < c.end), None)


# --- rules --------------------------------------------------------------------------------------------------------
def extract_rules(source: SourceText, registry: Registry) -> Extraction:
    out = Extraction()
    chunks = sections(source.body)
    doc_kinds = _typed_keys(source.body, registry)
    seen: set[str] = set()
    new_seen: set[str] = set()
    mention_seen: set[str] = set()
    for chunk in chunks:
        for s_start, s_end in _sentences(chunk.text):
            sentence = chunk.text[s_start:s_end]
            base = chunk.start + s_start
            mentions = _mentions(sentence, base, registry, doc_kinds)
            for m in mentions:
                if m.kind and m.label not in mention_seen:
                    mention_seen.add(m.label)
                    out.mentions.append(_endpoint(m))
                if m.resolution == "new" and m.kind and m.label not in new_seen:
                    new_seen.add(m.label)
                    out.new_entities.append(_endpoint(m))
            hedged = HEDGE_RE.search(sentence) is not None
            for i, subject in enumerate(mentions):
                for obj in mentions[i + 1 :]:
                    gap = source.body[subject.end : obj.start]
                    if len(gap) > MAX_GAP or not subject.kind or not obj.kind or subject.label == obj.label:
                        continue
                    # one predicate per pair: the cue nearest to the object («reads from X and writes into Y»)
                    hits = [
                        (m.start(), predicate, m)
                        for predicate, cue in _CUES
                        if predicate_allows(predicate, EntityKind(subject.kind), EntityKind(obj.kind))
                        for m in cue.finditer(gap)
                    ]
                    if not hits:
                        continue
                    _, predicate, hit = max(hits, key=lambda h: h[0])
                    s_end_point, o_end_point = _endpoint(subject), _endpoint(obj)
                    cue_at = subject.end + hit.start() - base  # the cue, relative to the sentence
                    if negated(sentence, cue_at, cue_at + len(hit.group(0))):
                        out.negatives.append(
                            Negative(
                                source.document_id,
                                source.revision,
                                s_end_point,
                                predicate.value,
                                o_end_point,
                                sentence,
                                base,
                                base + len(sentence),
                            )
                        )
                        continue
                    start, end = (
                        (base, base + len(sentence))
                        if len(sentence) <= MAX_QUOTE
                        else (subject.start, obj.end)
                    )
                    if end - start > MAX_QUOTE:
                        continue  # no quote short enough to declare: not a candidate
                    excerpt = source.body[start:end]
                    candidate = Candidate(
                        source_doc_id=source.document_id,
                        source_revision=source.revision,
                        source_status=source.status,
                        subject=s_end_point,
                        predicate=predicate.value,
                        object=o_end_point,
                        section=chunk.heading,
                        start_offset=start,
                        end_offset=end,
                        excerpt=excerpt,
                        excerpt_hash=_hash(excerpt),
                        method="rule",
                        certainty="uncertain" if hedged else "explicit",
                        explanation=f"В одном предложении «{subject.label}» и «{obj.label}» связаны словом «{hit.group(0)}».",
                        confidence=0.4 if hedged else 0.7,
                    )
                    if candidate.triple_key not in seen:
                        seen.add(candidate.triple_key)
                        out.candidates.append(candidate)
    return out


# --- model --------------------------------------------------------------------------------------------------------
class _Provider(Protocol):
    async def discover_relations(self, request: RelationDiscoveryRequest) -> str: ...


def _endpoint_for(label: str, kind_hint: str | None, registry: Registry) -> Endpoint:
    state, hits = registry.lookup(label)
    kinds = {k for _, k in hits}
    if state == "resolved":
        return Endpoint(label, hits[0][1], "resolved", entity_id=hits[0][0])
    if state == "ambiguous":
        return Endpoint(
            label, kinds.pop() if len(kinds) == 1 else None, "ambiguous", candidates=tuple(i for i, _ in hits)
        )
    kind = kind_hint if kind_hint in {k.value for k in EntityKind} else _kind_of_key(label)
    return Endpoint(label, kind, "new", proposed_key=_proposed_key(label, kind))


def _named_in(excerpt: str, endpoint: Endpoint, registry: Registry) -> tuple[int, int] | None:
    """Where the quote names the endpoint (its label, or a key / name / alias of the entity it resolved to)."""
    names = {endpoint.label}
    ids = {endpoint.entity_id, *endpoint.candidates} - {None}
    for label, hits in registry.labels.items():
        if any(i in ids for i, _ in hits):
            names.add(label)
    spans = [span for n in names if (span := _named(excerpt, n)) is not None]
    return min(spans) if spans else None


def _stated(excerpt: str, predicate: str, a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    """The quote states `predicate` between the two endpoints: the relation cue NEAREST to the later endpoint (any
    predicate, like the rules) must be a cue of the claimed predicate («reads from X and writes into Y»)."""
    text = normalize_label(excerpt)
    lo, hi = (a[1], b[0]) if a[0] <= b[0] else (b[1], a[0])
    if lo >= hi:
        return None
    hits = [(m.start(), p, m) for p, cue in _CUES for m in cue.finditer(text, lo, hi)]
    if not hits:
        return None
    _, nearest, match = max(hits, key=lambda h: h[0])
    return (match.start(), match.end()) if nearest.value == predicate else None


def _sentence_of(
    body: str,
    sentences: list[tuple[int, int]],
    span: tuple[int, int],
    subject: Endpoint,
    obj: Endpoint,
    predicate: str,
    registry: Registry,
) -> tuple[int, int] | None:
    """The sentence of the source in which the quote names BOTH endpoints and states the predicate between them. A
    quote glued from neighbouring sentences («X writes reports. Y …») has none (DEF-27)."""
    for start, end in sentences:
        lo, hi = max(start, span[0]), min(end, span[1])
        if lo >= hi:
            continue
        part = body[lo:hi]
        at_s, at_o = _named_in(part, subject, registry), _named_in(part, obj, registry)
        if at_s is not None and at_o is not None and _stated(part, predicate, at_s, at_o) is not None:
            return start, end
    return None


def _negated_in_sentence(sentence: str, excerpt: str, cue: tuple[int, int]) -> bool:
    """A negation in the clause of the cue anywhere in the SOURCE sentence, also before the quote the model chose
    («Неверно, что X записывает в Y», «It is not true that X writes to Y»): DEF-26."""
    text, quoted = normalize_label(sentence), normalize_label(excerpt)
    at = text.find(quoted)
    if at < 0:  # cannot place the quote: any negation in the sentence counts
        return NEGATION_RE.search(text) is not None
    return negated(text, at + cue[0], at + cue[1])


async def extract_model(
    source: SourceText,
    registry: Registry,
    provider: _Provider,
    *,
    provider_name: str = "model",
    model_version: str | None = None,
    max_calls: int = 3,
) -> Extraction:
    out = Extraction()
    chunks = sections(source.body)
    batches: list[str] = []
    current = ""
    for chunk in chunks:
        if current and len(current) + len(chunk.text) > CHUNK_CHARS:
            batches.append(current)
            current = ""
        current += chunk.text
    if current.strip():
        batches.append(current)
    predicates = tuple(
        (
            p.value,
            "|".join(sorted(k.value for k in DOMAIN_RANGE[p][0])),
            "|".join(sorted(k.value for k in DOMAIN_RANGE[p][1])),
        )
        for p in EntityPredicate
    )
    seen: set[str] = set()
    dropped: set[tuple[str, str, str, str]] = set()
    body_sentences = _sentences(source.body)
    for text in batches[:max_calls]:
        out.model_calls += 1
        request = RelationDiscoveryRequest(
            document_id=source.document_id,
            text=text,
            kinds=tuple(k.value for k in EntityKind),
            predicates=predicates,
            known_entities=tuple(registry.known[:120]),
        )
        try:
            reply = parse_reply(await provider.discover_relations(request))
        except AIProviderError as exc:
            out.model_error = exc.code
            break
        for rel in reply.relations:

            def drop(reason: str, rel: ReplyRelation = rel) -> None:
                key = (reason, rel.subject, rel.predicate, rel.object)
                if key not in dropped:
                    dropped.add(key)
                    out.unsupported.append(
                        Unsupported(reason, rel.subject, rel.predicate, rel.object, rel.quote)
                    )

            if rel.predicate not in {p.value for p in EntityPredicate}:
                drop("unknown_predicate")
                continue
            span = locate_quote(rel.quote, source.body) if rel.quote else None
            if span is None:
                drop("quote_not_found")
                continue
            excerpt = source.body[span[0] : span[1]]
            subject = _endpoint_for(rel.subject, rel.subject_kind, registry)
            obj = _endpoint_for(rel.object, rel.object_kind, registry)
            at_subject, at_object = _named_in(excerpt, subject, registry), _named_in(excerpt, obj, registry)
            if at_subject is None or at_object is None:
                drop("endpoint_not_in_quote")
                continue
            cue = _stated(excerpt, rel.predicate, at_subject, at_object)
            if cue is None:
                drop("predicate_not_in_quote")
                continue
            sentence = _sentence_of(source.body, body_sentences, span, subject, obj, rel.predicate, registry)
            if sentence is None:
                drop("crosses_sentence")
                continue
            # the evidence is the part of the quote inside that one sentence
            span = (max(span[0], sentence[0]), min(span[1], sentence[1]))
            excerpt = source.body[span[0] : span[1]]
            at_subject, at_object = _named_in(excerpt, subject, registry), _named_in(excerpt, obj, registry)
            cue = _stated(excerpt, rel.predicate, at_subject, at_object) if at_subject and at_object else None
            if cue is None:  # cannot happen after _sentence_of; kept as a guard
                drop("crosses_sentence")
                continue
            if _negated_in_sentence(source.body[sentence[0] : sentence[1]], excerpt, cue):
                drop("negated")
                continue
            if (
                not subject.kind
                or not obj.kind
                or not predicate_allows(
                    EntityPredicate(rel.predicate), EntityKind(subject.kind), EntityKind(obj.kind)
                )
            ):
                drop("domain_range")
                continue
            candidate = Candidate(
                source_doc_id=source.document_id,
                source_revision=source.revision,
                source_status=source.status,
                subject=subject,
                predicate=rel.predicate,
                object=obj,
                section=_section_at(chunks, span[0]),
                start_offset=span[0],
                end_offset=span[1],
                excerpt=excerpt,
                excerpt_hash=_hash(excerpt),
                method="model",
                certainty="uncertain" if HEDGE_RE.search(excerpt) else "explicit",
                explanation=rel.explanation or "Связь предложена моделью и подтверждена цитатой документа.",
                confidence=rel.confidence,
                model_provider=provider_name,
                model_version=model_version,
                prompt_version=PROMPT_VERSION,
            )
            if candidate.triple_key not in seen:
                seen.add(candidate.triple_key)
                out.candidates.append(candidate)
    return out
