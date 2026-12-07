"""M10 extraction core (docs/RELATIONSHIP_DISCOVERY.md): entity mentions and typed relation CANDIDATES in one document.

* `extract_rules` — deterministic, always available: entity mentions (known keys / names / aliases of the reader's
  registry, key-shaped tokens with a kind cue, `field x` attributes) and a relation only where ONE sentence names both
  endpoints with a predicate cue between them, the cue reaches the object inside its own clause and the kinds fit the
  ontology. A negated or refuted cue is NEGATIVE evidence («does not write», «не передаёт», «neither … nor …»,
  «Утверждение, что …, ошибочно», «It is wrong to say that …»), never a positive candidate; hedged or hypothetical
  wording («may», «planned», «if», «если», a question) marks the candidate `uncertain`. Names are masked before any of
  these word checks: «NOT» in RULE-NOT-NULL-ID is a name, not a negation (DEF-28).
* `extract_model` — optional: a provider-neutral model proposes hypotheses (discovery_protocol.py); each survives only
  with an exact quote of the document that names BOTH endpoints in ONE sentence with the claimed predicate between them,
  under the same clause, negation and hedge checks as the rules (run over the whole source sentence) and kinds within
  domain / range. Everything else is counted as `unsupported` (a hallucination is never a candidate).
* Resolution never guesses: a name matching several entities is `ambiguous`; an unknown key-shaped name is `new`.
* Bounded (DEF-32): `ExtractionBounds` caps the input, the names paired per sentence and the time per document, and
  says which bound was hit; `extract_rules_async` and the verification of a model reply run on the discovery worker
  (offload.py), never on the event loop.
* Chunks (DEF-49): the rules read whole sections; a long section is cut for a model call only on paragraph, line (table
  row) or sentence boundaries, otherwise at whitespace with a bounded overlap — never inside a name.
Nothing here writes anything; candidates are hypotheses for human review.
"""

from __future__ import annotations

import hashlib
import re
import time
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal, Protocol

from app.adapters.ai.base import AIProviderError, RelationDiscoveryRequest
from app.adapters.ai.discovery_protocol import PROMPT_VERSION, ReplyRelation, parse_reply
from app.domain.attribution import governed
from app.domain.entities import (
    DOMAIN_RANGE,
    ENTITY_KEY_RE,
    EntityKind,
    EntityPredicate,
    locate_quote,
    normalize_label,
    predicate_allows,
)
from app.domain.headings import atx_headings
from app.domain.linear_scan import Scanner, SkipScan
from app.services.entity_graph import EntityGraph
from app.services.relationship_discovery.offload import run_off_loop

Resolution = Literal["resolved", "ambiguous", "new", "unknown"]
CHUNK_CHARS = 6000
# Only a sentence longer than a chunk is cut at whitespace; the next chunk then repeats ≤ CHUNK_OVERLAP chars (DEF-49).
CHUNK_OVERLAP = 400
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
# A grammar word is a whole word, never a segment of a hyphenated name (RULE-NOT-NULL-ID, INT-YET-FEED): DEF-28. Names
# are also masked before these patterns run (`_masked`), so a registered name such as «Not Null Check» is never grammar.
_B, _E = r"(?<![\w-])", r"(?![\w-])"
# PRE-02 (round 5): spaces and an optional comma between a frame word and «that» / «что» are read ONCE (`\s*+`, `\s++`).
# The old `\s*,?\s*` tried every split of a run of spaces between its two `\s*` — and `\s*(?:о\s+том)?\s*,?\s*` in
# CLAIM_FRAME_RE every split between three: «…, ошибочно» + 16 000 spaces held the GIL for 27 s on every draft check
# that reads relations (M8 import, quality review, impact). What follows each run is a letter or a comma, never a space,
# so a possessive run accepts exactly the same texts with the same spans (differential tests).
NEGATION_RE = re.compile(
    r"(?i)("
    # «not only / just / merely», «не только» add, they do not deny
    rf"{_B}not{_E}(?!\s+(?:only|just|merely){_E})|n['’]t(?!\w)|{_B}cannot{_E}|{_B}never{_E}|{_B}no\s+longer{_E}|"
    # a cessation before a verb: «stopped writing», «ceased to write», «has stopped loading» (post-audit R-5)
    rf"{_B}(?:stop(?:s|ped)?|ceas(?:e|es|ed)|quit(?:s)?|discontinu(?:e|es|ed))(?=\s+(?:\w+ing{_E}|to\s+\w))|"
    # «перестал писать», «перестала загружать», «прекратил выгрузку», «прекращает загрузку» (post-audit R-5)
    rf"{_B}(?:перест(?:ал|ала|ало|али|аёт|ает|ают|анет|анут|ать)|прекрат(?:ил|ила|ило|или|ит|ят|ить)|"
    rf"прекраща(?:ет|ют|л|ла|ло|ли|ть)){_E}|"
    # a contraction without its apostrophe: what normalize_label leaves of «doesn't» (DEF-26)
    rf"{_B}(?:do|does|did|is|are|was|were|has|have|had|should|could|would|must|need)nt{_E}|"
    # «neither … nor …» (DEF-29)
    rf"{_B}(?:neither|nor){_E}|"
    # a refuting frame before the claim: «It is false / wrong / a myth that …», «It is wrong to say that …» (DEF-29)
    rf"{_B}(?:false|wrong|incorrect|untrue|mistaken|inaccurate|a\s+myth|a\s+misconception)(?:\s*+,)?\s++that{_E}|"
    rf"{_B}(?:false|wrong|incorrect|untrue|mistaken|inaccurate)\s+to\s+(?:say|claim|state|assume|think|believe|suggest){_E}|"
    rf"{_B}не{_E}(?!\s+только{_E})|{_B}нет{_E}|{_B}никогда{_E}|{_B}неверно{_E}|{_B}неправда{_E}|"
    # «Ошибочно считать, что …», «Неправильно, что …», «Это миф, что …» (DEF-29)
    rf"{_B}(?:ошибочно|неправильно|ложно)\s*+(?:,\s*+)?(?:считать|полагать|утверждать|думать|говорить|писать|что){_E}|"
    rf"{_B}миф\w*\s*+(?:,\s*+)?(?:что|будто){_E}"
    r")"
)
_REFUTED = (
    r"(?:ошибочно|неверно|неправильно|ложно|неправда|ошибка|миф|не\s+так|не\s+соответствует\s+действительности|"
    r"не\s+подтвердил\w*|не\s+подтверждается|опровергнут\w*|"
    r"wrong|incorrect|false|untrue|mistaken|inaccurate|not\s+true|not\s+correct|not\s+the\s+case|a\s+mistake|a\s+myth|"
    r"refuted|disproved|disproven)"
)
# A refutation that ENDS the claim's clause: «Утверждение, что X записывает в Y, ошибочно.», «X writes to Y — this is
# not true.» (DEF-29). It must close the clause, so «…, false positives are dropped» is not a refutation.
REFUTED_TAIL_RE = re.compile(
    rf"(?i)(?:,|—|–|\s-)\s*(?:(?:это|this\s+is|that\s+is|this\s+was)\s+)?{_REFUTED}(?=\s*(?:[.!;:)]|$))"
)
# A framed claim («The claim that …», «Утверждение о том, что …», a sentence opening with «That …») is refuted by a
# predicate after it: «… is false», «… ошибочно», «… не подтвердилось».
CLAIM_FRAME_RE = re.compile(
    r"(?i)(?:^\s*that(?!\w)|"
    rf"{_B}(?:the\s+|a\s+|this\s+)?(?:claim|statement|assumption|belief|idea|notion|assertion|suggestion|report|rumou?r)s?\s+that{_E}|"
    rf"{_B}(?:утверждени\w*|мнени\w*|предположени\w*|представлени\w*|тезис\w*|заявлени\w*|верси[яюи]|слух\w*)"
    rf"\s*+(?:о\s++том\s*+)?(?:,\s*+)?(?:что|будто){_E})"
)
_FRAME_VERB = r"(?:is|are|was|were|been|be|proved|proven|seems|appears)"
_FRAME_QUALIFIER = r"(?:to\s+be|entirely|completely|clearly|simply|also)"
_FRAME_REFUTED_PATTERN = re.compile(
    r"(?i)("
    rf"{_B}{_FRAME_VERB}\s+(?:{_FRAME_QUALIFIER}\s+)*"
    r"(?:wrong|incorrect|false|untrue|mistaken|inaccurate|refuted|disproved|disproven|unfounded|baseless|not\s+true|not\s+correct)"
    rf"{_E}|"
    rf"{_B}(?:ошибочн\w*|неверн\w*|неправильн\w*|ложн\w*|неправда|не\s+соответству\w*|не\s+подтвер\w*|опроверг\w*){_E}"
    r")"
)
# PRE-02 (round 5): «is to be to be to be …» made `re` start at the «be» of every «to be», read all the qualifiers after
# it and fail at the end: O(n²) (64 000 characters → 7.8 s). When an attempt at an English verb fails, so does every
# start inside its chain of qualifiers: the only verb that can start there is the «be» of a «to be», and from it the chain
# runs to the same end and meets the same word — and no qualifier begins like a refuting word, so a shorter chain never
# helps. `SkipScan` jumps to the end of that chain (Russian words cannot start inside an English chain).
_FRAME_START_RE = re.compile(
    rf"(?i){_B}(?:{_FRAME_VERB}|ошибочн|неверн|неправильн|ложн|неправда|не|опроверг)"
)
_FRAME_CHAIN_RE = re.compile(rf"(?i){_FRAME_VERB}\s++(?:{_FRAME_QUALIFIER}\s++)*+")


def _frame_chain_end(text: str, at: int) -> int:
    chain = _FRAME_CHAIN_RE.match(text, at)
    return chain.end() if chain else at + 1


FRAME_REFUTED_RE = SkipScan(_FRAME_REFUTED_PATTERN, start=_FRAME_START_RE, reach=_frame_chain_end)
# A contrast starts a new clause: «X writes into A but does not write into B» — the negation belongs to B only.
CONTRAST_RE = re.compile(
    r"(?i)(;|(?<!\w)(?:but|however|whereas|while|though|although|yet|но|однако|а|зато|тогда как)(?!\w))"
)
# A cue does not reach past a strong contrast into another clause: «A записывает в B, а C обслуживает …» states nothing
# about A and C. Additive forms keep the clause: «а также», «but also», «но и».
REACH_BREAK_RE = re.compile(
    r"(?i)(;|"
    rf"{_B}(?:but(?!\s+also{_E})|however|whereas|но(?!\s+и{_E})|однако|зато|тогда\s+как){_E}|"
    # «, while» after a comma is a contrast («A may write into B, while C writes into D»), M13.1-CLAIM-ATTRIBUTION
    rf",\s*while{_E}|"
    rf"{_B}а{_E}(?!\s+(?:также|затем|потом|ещё|еще|именно){_E}))"
)
# Hedged or hypothetical wording: the candidate is `uncertain`, never an ordinary (explicit) one. A question too.
HEDGE_RE = re.compile(
    r"(?i)(?<![\w-])(may|might|could|should|would|planned|proposed?|proposes|if|unless|whether|"
    r"может|могут|планиру\w*|предлага\w*|предполага\w*|проект\w*|если|ли|бы|будто)(?![\w-])"
)
# Loose stems of each predicate: also the forms the cues leave out — gerund, participle, passive, infinitive, noun («is
# not writing», «is not written by», «is not applied to», «перестал писать», «прекратил выгрузку», «не применяется»).
# They never make a candidate: they only tell WHICH predicate a negation governs (`_Clauses.denies`, post-audit R-5).
_PREDICATE_STEMS: tuple[tuple[EntityPredicate, re.Pattern[str]], ...] = tuple(
    (predicate, re.compile(rf"(?i){_B}(?:{stems}){_E}"))
    for predicate, stems in (
        (
            EntityPredicate.writes_to,
            r"writ\w*|wrote|load\w*|push\w*|send\w*|sent|deliver\w*|stor(?:e|es|ed|ing)|"
            r"запис\w*|загру[жз]\w*|пи(?:ш|са)\w*|переда\w*|отправ\w*|выгру[жз]\w*|сохран\w*",
        ),
        (
            EntityPredicate.reads_from,
            r"read(?:s|ing)?|consum\w*|pull\w*|extract\w*|ingest\w*|fetch\w*|"
            r"чита\w*|прочит\w*|получа(?:ет|ют|ть|л|ла|ли|ло)|получ(?:ит|ил|ен)\w*|забира\w*|забра\w*|извлек\w*|извлеч\w*",
        ),
        (
            EntityPredicate.exposes,
            r"expos\w*|export\w*|provid\w*|publish\w*|предостав\w*|публику\w*|опубликов\w*|экспорт\w*",
        ),
        (
            EntityPredicate.applies_to,
            r"appl(?:y|ies|ied|ying)|constrain(?:s|ed|ing)?|примен\w*|действу\w*|действова\w*|распростран\w*|"
            r"ограничива\w*|ограничен\w*",
        ),
        (
            EntityPredicate.has_attribute,
            r"(?:has|have|had|having|contain\w*|includ\w*)(?:\s+(?:the|an?))?\s+(?:attributes?|fields?|columns?)|"
            r"содерж\w*|име\w*\s+(?:атрибут\w*|пол[еяю])",
        ),
        (EntityPredicate.represents, r"represent\w*|представля\w*|представлен\w*"),
    )
)
# What may stand between a negation and the name it negates: at most two short words («not into the DATASET-B», «а не
# в DATASET-B», «not INT-OLD-FEED»).
_SHORT_GAP_RE = re.compile(r"(?:\W*\w{1,5}){0,2}\W*")
# Punctuation that opens a subordinate part after a name: a negation behind it is not about the pair («DATASET-B,
# which is not public»).
_SUBCLAUSE_RE = re.compile(r"[,;(—–]")
MAX_GAP = 160
MAX_QUOTE = 500  # a declaration quote (domain/entities.py MAX_QUOTE_CHARS)


class _Spans:
    """Non-overlapping matches of one pattern in one text, in order (bisect queries instead of rescanning per pair)."""

    def __init__(self, pattern: Scanner, text: str) -> None:
        found = [(m.start(), m.end()) for m in pattern.finditer(text)]
        self.starts = [a for a, _ in found]
        self.ends = [b for _, b in found]

    def within(self, lo: int, hi: int) -> bool:
        """A match lies entirely inside [lo, hi)."""
        i = bisect_left(self.starts, lo)
        return i < len(self.starts) and self.ends[i] <= hi

    def last_within(self, lo: int, hi: int) -> int | None:
        """The end of the last match entirely inside [lo, hi)."""
        i = bisect_right(self.ends, hi)
        return self.ends[i - 1] if i and self.starts[i - 1] >= lo else None

    def last_end(self, at: int) -> int:
        i = bisect_right(self.ends, at)
        return self.ends[i - 1] if i else 0

    def first_start(self, at: int, default: int) -> int:
        i = bisect_left(self.starts, at)
        return self.starts[i] if i < len(self.starts) else default

    def inside(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Every match entirely inside [lo, hi), in order."""
        found = []
        i = bisect_left(self.starts, lo)
        while i < len(self.starts) and self.starts[i] < hi:
            if self.ends[i] <= hi:
                found.append((self.starts[i], self.ends[i]))
            i += 1
        return found


class _Clauses:
    """The clause structure of ONE sentence whose names are masked (`_masked`): what negates or refutes a cue, where a
    cue's clause ends, whether the sentence is hedged."""

    def __init__(self, masked: str) -> None:
        self.text = masked
        self._contrast = _Spans(CONTRAST_RE, masked)
        self._negations = _Spans(NEGATION_RE, masked)
        self._tails = _Spans(REFUTED_TAIL_RE, masked)
        self._frames = _Spans(CLAIM_FRAME_RE, masked)
        self._refutations = _Spans(FRAME_REFUTED_RE, masked)
        self._breaks = _Spans(REACH_BREAK_RE, masked)
        self.hedged = HEDGE_RE.search(masked) is not None or masked.rstrip().endswith("?")
        self._words: list[tuple[int, int, str, bool]] | None = None  # predicate words, built on first use
        self._governed_names: tuple[tuple[tuple[int, int], ...], set[int]] | None = None
        self._word_starts: list[int] = []

    def negated(self, cue_start: int, cue_end: int) -> bool:
        """The cue's clause (from the last contrast before it to the next one after it) negates or refutes it: a
        negation before the cue («does not, in the current setup, write», «It is not true that X writes», «Неверно, что
        X записывает», «neither … nor …»), a refutation closing the clause («…, ошибочно.»), or a framed claim refuted
        after the cue («The claim that X writes to Y is false»)."""
        start = self._contrast.last_end(cue_start)
        end = self._contrast.first_start(cue_end, len(self.text))
        if self._negations.within(start, cue_end) or self._tails.within(cue_end, end):
            return True
        if self._frames.last_within(0, cue_start) is None:
            return False
        return self._refutations.within(cue_end, self._frames.first_start(cue_end, len(self.text)))

    def mentions(self, names: Sequence[tuple[int, int]]) -> set[int]:
        """Starts of the names a relation word governs («вместо B», «instead of B», «Unlike Q», «противоречит H»): named,
        but not an end of a statement of this sentence (`app/domain/attribution.py`, M13.1-CLAIM-ATTRIBUTION)."""
        key = tuple(names)
        if self._governed_names is None or self._governed_names[0] != key:
            self._governed_names = (key, governed(self.text, key))
        return self._governed_names[1]

    def broken(self, lo: int, hi: int) -> bool:
        return self._breaks.within(lo, hi)

    def last_break(self, lo: int, hi: int) -> int | None:
        return self._breaks.last_within(lo, hi)

    def _predicate_words(self) -> list[tuple[int, int, str, bool]]:
        """(start, end, predicate, is a cue) of every predicate word of the sentence: the cues and the loose stems."""
        if self._words is None:
            words = {
                (m.start(), m.end(), p.value, True) for p, cue in _CUES for m in cue.finditer(self.text)
            } | {
                (m.start(), m.end(), p.value, False)
                for p, stem in _PREDICATE_STEMS
                for m in stem.finditer(self.text)
            }
            self._words = sorted(words)
            self._word_starts = [w[0] for w in self._words]
        return self._words

    def _governed(self, at: int, hi: int) -> str | None:
        """The predicate of the first predicate word in [at, hi): what a negation ending at `at` denies."""
        words = self._predicate_words()
        i = bisect_left(self._word_starts, at)
        return words[i][2] if i < len(words) and words[i][0] < hi else None

    def _refuted_after(self, lo: int, hi: int, end: int) -> bool:
        """The clause closes with a refutation after `hi` («…, ошибочно.», «— this is not true»), or a framed claim
        opened before `lo` is refuted after `hi` («The claim that … is false»)."""
        if self._tails.within(hi, end):
            return True
        return self._frames.last_within(0, lo) is not None and self._refutations.within(
            hi, self._frames.first_start(hi, len(self.text))
        )

    def denies_span(self, lo: int, hi: int, predicate: str) -> bool:
        """The general check for a span that does not name both ends (a declaration quote whose sentence names one end
        only): a negation in its clause up to `hi` governs a word of `predicate` («Y is not written by it»), or the
        clause is refuted after the span."""
        start = self._contrast.last_end(lo)
        end = self._contrast.first_start(hi, len(self.text))
        if self._refuted_after(lo, hi, end):
            return True
        return any(self._governed(b, end) == predicate for _, b in self._negations.inside(start, hi))

    def denies(
        self, first: tuple[int, int], later: tuple[int, int], predicate: str, names: Sequence[tuple[int, int]]
    ) -> bool:
        """The general negation-in-clause check of a statement «first … later» of `predicate` (spans of the two names,
        sentence offsets; `names` — every name of the sentence, sorted). Not tied to a cue, so the verb forms the cues
        leave out count too (post-audit R-5): «X is not writing into Y», «Y is not written by X», «X stopped writing
        into Y», «X перестал писать в Y», «X is not applied to Y», «К Y правило X не применяется», a table row «| X | Y |
        не применяется |». A negation denies the statement when
        * it stands right before one of the two names («…, not into Y», «а не в Y», «Не X пишет в Y»);
        * it stands in the clause before the later name and governs a word of `predicate` (the first predicate word
          after it); a negation right before ANOTHER name negates that name («X, not Z, writes into Y»), one that
          governs another predicate («X is not reading from Y») is not about `predicate`, and one that governs no
          predicate word is a bound or a property, not a denial («не ниже 98 %», «is not null»);
        * the predicate stands after both names («К Y правило X не применяется») and the negation right after the later
          name (no comma, no other name) governs a word of `predicate`;
        * or the clause is refuted after the later name («…, ошибочно», «The claim that … is false»)."""
        text, size = self.text, len(self.text)
        starts = [a for a, _ in names]
        ends = {first[0], later[0]}

        def next_name(at: int) -> int | None:
            i = bisect_left(starts, at)
            return starts[i] if i < len(starts) and _SHORT_GAP_RE.fullmatch(text, at, starts[i]) else None

        for _, b in self._negations.inside(first[1], later[0]):
            if next_name(b) == later[0]:
                return True  # «…, not into DATASET-B», «а не в DATASET-B»: also across a contrast
        if self.broken(first[1], later[0]):
            return False  # the names stand in different clauses
        start = self._contrast.last_end(first[0])
        end = self._contrast.first_start(later[1], size)
        if self._refuted_after(first[0], later[1], end):
            return True
        for _, b in self._negations.inside(start, later[0]):
            target = next_name(b)
            if target is not None:
                if target in ends:
                    return True
                continue  # «INT-X, not INT-Z, writes …» negates INT-Z
            if self._governed(b, end) == predicate:
                return True
        words = self._predicate_words()
        if any(w[3] and w[2] == predicate and start <= w[0] < later[0] for w in words):
            return False  # the predicate stands between the names; what follows the later name is another statement
        if bisect_left(starts, later[1]) < bisect_left(starts, end):
            return False  # another name follows in the clause: a negation there is about it
        for a, b in self._negations.inside(later[1], end):
            if _SUBCLAUSE_RE.search(text, later[1], a):
                break
            if self._governed(b, end) == predicate:
                return True
        return False


def _masked(text: str, spans: Iterable[tuple[int, int]]) -> str:
    """`text` with every word character inside the given name spans replaced by «x» (same length): «RULE-NOT-NULL-ID»
    → «xxxx-xxx-xxxx-xx», so «not», «but», «may» or «writes» inside a name is never read as grammar (DEF-28)."""
    chars = list(text)
    for a, b in spans:
        for i in range(max(a, 0), min(b, len(chars))):
            if chars[i].isalnum() or chars[i] == "_":
                chars[i] = "x"
    return "".join(chars)


def _clause_reason(
    clauses: _Clauses,
    names: Sequence[tuple[int, int]],
    first: tuple[int, int],
    later: tuple[int, int],
    cue: tuple[int, int],
    predicate: str,
) -> str | None:
    """Why the cue of `predicate` does NOT state a relation between two names of one sentence (spans in sentence
    offsets, the cue between them; `names` — every name of the sentence, sorted), or None when it does.
    `out_of_clause`: a contrast between the cue and the later name («A записывает в B, а C обслуживает …»), or a
    contrast between the first name and the cue followed by another name — the cue has a subject of its own («A reads
    from S, but C writes to D»); `negated`: the cue's clause negates or refutes it, or the general clause check denies
    the statement («A writes reports and is not writing into B», «A writes into C, not into B»; post-audit R-5).
    A name governed by a relation word is a mention, never an end («A writes into C instead of D», «Unlike Q, R writes
    into D»): `out_of_clause` too (M13.1-CLAIM-ATTRIBUTION)."""
    mentioned = clauses.mentions(names)
    if first[0] in mentioned or later[0] in mentioned:
        return "out_of_clause"
    if clauses.broken(cue[1], later[0]):
        return "out_of_clause"
    turn = clauses.last_break(first[1], cue[0])
    if turn is not None:
        name_starts = [a for a, _ in names]
        i = bisect_left(name_starts, turn)
        if i < len(name_starts) and name_starts[i] < cue[0]:
            return "out_of_clause"
    if clauses.negated(*cue) or clauses.denies(first, later, predicate, names):
        return "negated"
    return None


def negated(text: str, cue_start: int, cue_end: int) -> bool:
    """A negation or refutation of the cue's clause in `text` (names should already be masked)."""
    return _Clauses(text).negated(cue_start, cue_end)


def _gap(pair: tuple[tuple[int, int], tuple[int, int]]) -> int:
    (a, b), (c, d) = pair
    return max(a, c) - min(b, d)


def statement_denied(
    sentence: str,
    predicate: str,
    subjects: Sequence[tuple[int, int]],
    objects: Sequence[tuple[int, int]],
    others: Iterable[tuple[int, int]] = (),
    quote: tuple[int, int] | None = None,
) -> bool:
    """Does ONE sentence deny «subject `predicate` object»? `subjects` / `objects` — the spans of every mention of each
    end in the sentence, `others` — other names (masked too, so «NOT» in RULE-NOT-NULL-ID is a name). The same clause
    rules as the M10 candidates (post-audit R-5), for M9:
    * with `quote` (a declaration quote, sentence offsets): every cue of `predicate` inside the quote is negated, or the
      general clause check (`_Clauses.denies`) denies the pair of mentions nearest the quote; a quote without a cue
      whose sentence does not name both ends is judged by the negations of its own clause (`_Clauses.denies_span`);
    * without `quote` (a contradiction): the general clause check denies a pair at most MAX_GAP apart."""
    names = sorted({*subjects, *objects, *others})
    clauses = _Clauses(_masked(sentence, names))
    cue_hits: list[tuple[int, int]] = []
    if quote is not None:
        cue = next(pattern for p, pattern in _CUES if p.value == predicate)
        cue_hits = [m.span() for m in cue.finditer(clauses.text, *quote)]
        if cue_hits and all(clauses.negated(a, b) for a, b in cue_hits):
            return True
    pairs = [(s, o) for s in subjects[:16] for o in objects[:16] if s[1] <= o[0] or o[1] <= s[0]]
    if quote is not None:
        if not pairs:
            return not cue_hits and clauses.denies_span(*quote, predicate)
        lo, hi = quote
        pairs = [min(pairs, key=lambda p: (-sum(lo <= a and b <= hi for a, b in p), _gap(p)))]
    else:
        pairs = [p for p in pairs if _gap(p) <= MAX_GAP]
    return any(clauses.denies(min(s, o), max(s, o), predicate, names) for s, o in pairs)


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


def _heading_sections(body: str) -> list[Chunk]:
    """Whole sections with stable offsets into the body (a heading starts one), never cut: the rules read them."""
    starts = [(start, heading.text) for start, heading in atx_headings(body)]  # linear (PRE-02)
    bounds: list[tuple[int, int, str | None]] = []
    if not starts or starts[0][0] > 0:
        bounds.append((0, starts[0][0] if starts else len(body), None))
    for i, (start, heading) in enumerate(starts):
        bounds.append((start, starts[i + 1][0] if i + 1 < len(starts) else len(body), heading))
    return [Chunk(h, a, b, body[a:b]) for a, b, h in bounds if body[a:b].strip()]


# ONE sentence end for the rules, the model-quote check, M9 declaration quotes and chunk cuts (DEF-27, O-12): terminal
# punctuation or an ellipsis («…»; «...» ends with «.»), then any closing brackets, quotation marks or emphasis marks
# that belong to that sentence («.)», «."», «.»», «?)», «!»», «.**»), then whitespace. A backtick is not a closer, so a
# pattern such as `ACC_.*` does not end a sentence.
_SENTENCE_END = r"[.!?;:…][)\]}»\"'”’“*_]*"
_SENTENCE_END_RE = re.compile(_SENTENCE_END + r"(?=\s)")


def _cut(body: str, lo: int, hi: int) -> tuple[int, bool]:
    """Where a piece of `body` that starts at `lo` and may not pass `hi` ends, preferring the latter half of the
    window: after a paragraph break, else after a line break (a table row, a list item), else after a sentence end —
    clean cuts (True). Otherwise at whitespace, never inside a word (False: the sentence continues in the next piece);
    only a single token longer than half a window is cut hard."""
    floor = lo + max(1, (hi - lo) // 2)
    for sep in ("\n\n", "\n"):
        at = body.rfind(sep, floor, hi)
        if at >= floor:
            return at + len(sep), True
    last = None
    for m in _SENTENCE_END_RE.finditer(body, floor, hi):
        last = m.end()
    if last is not None:
        return last, True
    at = max(body.rfind(" ", floor, hi), body.rfind("\t", floor, hi))
    if at >= floor:
        return at, False
    return hi, False


def sections(body: str) -> list[Chunk]:
    """Pieces of at most CHUNK_CHARS for a model call, with stable offsets into the body: a heading starts a piece; a
    longer section is cut on paragraph, line (table row) or sentence boundaries, and only a sentence longer than a piece
    is cut at whitespace — then the next piece repeats up to CHUNK_OVERLAP characters before the cut. A cut never falls
    inside a word, so a key is never truncated into a phantom entity (DEF-49)."""
    chunks: list[Chunk] = []
    for section in _heading_sections(body):
        cursor, end = section.start, section.end
        while end - cursor > CHUNK_CHARS:
            cut, clean = _cut(body, cursor, cursor + CHUNK_CHARS)
            chunks.append(Chunk(section.heading, cursor, cut, body[cursor:cut]))
            back = cut - CHUNK_OVERLAP
            space = body.find(" ", back, cut) if not clean and back > cursor else -1
            cursor = space + 1 if space >= 0 else cut
        chunks.append(Chunk(section.heading, cursor, end, body[cursor:end]))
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
    reason: str  # unknown_predicate | quote_not_found | endpoint_not_in_quote | predicate_not_in_quote |
    # crosses_sentence | out_of_clause | negated | domain_range
    subject: str
    predicate: str
    object: str
    quote: str | None


@dataclass(frozen=True)
class ExtractionBounds:
    """Bounded work per document (DEF-32): characters read, names paired within one sentence (an enumeration of
    thousands of keys is not a relation statement — pairs are sought among its first names), and a deadline. A bound
    that was hit is reported in `Extraction.limits_hit`; what was found before it is kept."""

    # above the default 512 KB document limit: only a larger configured MAX_DOCUMENT_BYTES can hit it
    max_input_chars: int = 1 << 20
    max_mentions_per_sentence: int = 64
    deadline_seconds: float = 10.0
    clock: Callable[[], float] = time.monotonic


DEFAULT_BOUNDS = ExtractionBounds()


@dataclass
class Extraction:
    candidates: list[Candidate] = field(default_factory=list)
    negatives: list[Negative] = field(default_factory=list)
    unsupported: list[Unsupported] = field(default_factory=list)
    new_entities: list[Endpoint] = field(default_factory=list)
    mentions: list[Endpoint] = field(default_factory=list)  # every typed entity mention (evaluation, UI)
    model_calls: int = 0
    model_error: str | None = None
    limits_hit: list[str] = field(default_factory=list)  # input_size | mentions_per_sentence | deadline

    def hit(self, limit: str) -> None:
        if limit not in self.limits_hit:
            self.limits_hit.append(limit)


# --- helpers ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Mention:
    label: str
    start: int
    end: int
    kind: str | None
    resolution: Resolution
    ids: tuple[str, ...]


_SENTENCE_BREAK_RE = re.compile(_SENTENCE_END + r"\s+(?=\S)|\n\s*\n|\n(?=\s*(?:[-*+|#>]|\d+[.)]\s))")


def _sentences(text: str) -> list[tuple[int, int]]:
    """Sentence spans: a sentence ends at . ! ? ; : or an ellipsis — with the closing brackets / quotation marks right
    after it («.)», «."», «.»», «?)», «!»») — followed by whitespace, at a blank line, or before a list / table /
    heading line. A wrapped line inside a paragraph does not end a sentence. The one splitter of M10 (rules and model
    quotes) and of M9 declaration quotes and contradictions (DEF-27, O-12)."""
    breaks = [0]
    for m in _SENTENCE_BREAK_RE.finditer(text):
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


def _cue_kind(text: str, at: int) -> str | None:
    """The kind cue right before `at` («система ARIS-DEMO»): only the last 40 characters are read (no copy of the whole
    prefix per token — that was quadratic in a long sentence, DEF-32)."""
    tail = text[max(0, at - 40) : at]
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
    occupied = bytearray(len(text))  # linear, not a scan of every earlier mention per token (DEF-32)

    def free(a: int, b: int) -> bool:
        return not any(occupied[a:b])

    def take(a: int, b: int) -> None:
        occupied[a:b] = b"\x01" * (b - a)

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
            take(m.start(), m.end())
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
            take(a, b)
    for m in _KEY_TOKEN_RE.finditer(text):
        token = m.group(0)
        if not free(m.start(), m.end()) or token.casefold() in registry.document_ids:
            continue
        kind = _kind_of_key(token) or _cue_kind(text, m.start()) or doc_kinds.get(token)
        if kind:
            doc_kinds.setdefault(token, kind)
        found.append(_Mention(token, base + m.start(), base + m.end(), kind, "new", ()))
        take(m.start(), m.end())
    return sorted(found, key=lambda x: x.start)


def _key_spans(text: str) -> list[tuple[int, int]]:
    """Every key-shaped token, also a document id (not an entity mention, still a name)."""
    return [(m.start(), m.end()) for m in _KEY_TOKEN_RE.finditer(text)]


def _name_spans(text: str, registry: Registry) -> list[tuple[int, int]]:
    """Every name in `text` (registry names, attributes, key-shaped tokens): what `_masked` hides from grammar checks."""
    return sorted({(m.start, m.end) for m in _mentions(text, 0, registry, {})} | set(_key_spans(text)))


def _typed_keys(body: str, registry: Registry) -> dict[str, str]:
    """Kinds of key-shaped names a document states anywhere («System ARIS-DEMO …»): later untyped mentions reuse them."""
    kinds: dict[str, str] = {}
    for m in _KEY_TOKEN_RE.finditer(body):
        token = m.group(0)
        if token.casefold() in registry.document_ids:
            continue
        kind = _kind_of_key(token) or _cue_kind(body, m.start())
        if kind:
            kinds.setdefault(token, kind)
    return kinds


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _section_at(chunks: list[Chunk], offset: int) -> str | None:
    return next((c.heading for c in chunks if c.start <= offset < c.end), None)


# --- rules --------------------------------------------------------------------------------------------------------
def _readable_input(body: str, limit: int) -> str:
    """The prefix of `body` the rules read: all of it, or up to `limit` characters ending on a boundary (never inside a
    name, which would leave a truncated phantom key)."""
    if len(body) <= limit:
        return body
    return body[: _cut(body, 0, limit)[0]]


def extract_rules(
    source: SourceText, registry: Registry, bounds: ExtractionBounds = DEFAULT_BOUNDS
) -> Extraction:
    out = Extraction()
    deadline = bounds.clock() + bounds.deadline_seconds
    body = _readable_input(source.body, bounds.max_input_chars)
    if len(body) < len(source.body):
        out.hit("input_size")
    chunks = _heading_sections(body)  # whole sections: a sentence is never cut by a chunk boundary (DEF-49)
    doc_kinds = _typed_keys(body, registry)
    seen: set[str] = set()
    new_seen: set[str] = set()
    mention_seen: set[str] = set()
    for chunk in chunks:
        for s_start, s_end in _sentences(chunk.text):
            if bounds.clock() > deadline:
                out.hit("deadline")
                return out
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
            paired = mentions[: bounds.max_mentions_per_sentence]
            if len(paired) < len(mentions):
                out.hit("mentions_per_sentence")
            clauses: _Clauses | None = None  # built for the first pair that needs it
            names: list[tuple[int, int]] = []
            for i, subject in enumerate(paired):
                for obj in paired[i + 1 :]:
                    if obj.start - subject.end > MAX_GAP:
                        break  # mentions are in order: every later object is further away
                    if not subject.kind or not obj.kind or subject.label == obj.label:
                        continue
                    if clauses is None:
                        names = [(m.start - base, m.end - base) for m in mentions]
                        clauses = _Clauses(_masked(sentence, names + _key_spans(sentence)))
                    gap = clauses.text[subject.end - base : obj.start - base]  # names in the gap are masked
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
                    cue_at = subject.end - base + hit.start()  # the cue, relative to the sentence
                    reason = _clause_reason(
                        clauses,
                        names,
                        (subject.start - base, subject.end - base),
                        (obj.start - base, obj.end - base),
                        (cue_at, cue_at + len(hit.group(0))),
                        predicate.value,
                    )
                    if reason == "out_of_clause":
                        continue
                    s_end_point, o_end_point = _endpoint(subject), _endpoint(obj)
                    if reason == "negated":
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
                    hedged = clauses.hedged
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


async def extract_rules_async(
    source: SourceText, registry: Registry, bounds: ExtractionBounds = DEFAULT_BOUNDS
) -> Extraction:
    """`extract_rules` on the bounded discovery worker, never on the event loop (DEF-32)."""
    return await run_off_loop(extract_rules, source, registry, bounds)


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


_MARKUP_QUOTES = frozenset("`«»\"'“”„")


def _normalized_map(text: str) -> tuple[str, list[int]]:
    """`normalize_label(text)` and, for each of its characters, the offset in `text` it comes from — so a span found
    in the normalized form is a span of the source again."""
    chars: list[str] = []
    index: list[int] = []
    space = -1
    for i, ch in enumerate(text):
        if ch in _MARKUP_QUOTES:
            continue
        if ch.isspace():
            if chars and space < 0:
                space = i
            continue
        if space >= 0:
            chars.append(" ")
            index.append(space)
            space = -1
        for c in ch.casefold().replace("ё", "е"):
            chars.append(c)
            index.append(i)
    return "".join(chars), index


def _named_in(excerpt: str, endpoint: Endpoint, registry: Registry) -> tuple[int, int] | None:
    """Where the quote names the endpoint (its label, or a key / name / alias of the entity it resolved to), in
    normalize_label(excerpt) offsets."""
    names = {endpoint.label}
    ids = {endpoint.entity_id, *endpoint.candidates} - {None}
    for label, hits in registry.labels.items():
        if any(i in ids for i, _ in hits):
            names.add(label)
    spans = [span for n in names if (span := _named(excerpt, n)) is not None]
    return min(spans) if spans else None


def _stated(text: str, predicate: str, a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    """`text` (names masked) states `predicate` between the two names: the relation cue NEAREST to the later name (any
    predicate, like the rules) must be a cue of the claimed predicate («reads from X and writes into Y»)."""
    lo, hi = (a[1], b[0]) if a[0] <= b[0] else (b[1], a[0])
    if lo >= hi:
        return None
    hits = [(m.start(), p, m) for p, cue in _CUES for m in cue.finditer(text, lo, hi)]
    if not hits:
        return None
    _, nearest, match = max(hits, key=lambda h: h[0])
    return (match.start(), match.end()) if nearest.value == predicate else None


@dataclass(frozen=True)
class _Evidence:
    subject: tuple[int, int]  # offsets in the body
    object: tuple[int, int]
    cue: tuple[int, int]


def _evidence(
    body: str, lo: int, hi: int, subject: Endpoint, obj: Endpoint, predicate: str, registry: Registry
) -> _Evidence | str:
    """Inside body[lo:hi]: where both endpoints are named and the cue of `predicate` between them, or why this is not
    evidence (`endpoint_not_in_quote` | `predicate_not_in_quote`). A cue inside a name does not count (DEF-28)."""
    part = body[lo:hi]
    at_s, at_o = _named_in(part, subject, registry), _named_in(part, obj, registry)
    if at_s is None or at_o is None:
        return "endpoint_not_in_quote"
    _, index = _normalized_map(part)
    s_raw, o_raw = (index[at_s[0]], index[at_s[1] - 1] + 1), (index[at_o[0]], index[at_o[1] - 1] + 1)
    cue = _stated(_masked(part, _name_spans(part, registry)), predicate, s_raw, o_raw)
    if cue is None:
        return "predicate_not_in_quote"
    return _Evidence(
        (lo + s_raw[0], lo + s_raw[1]), (lo + o_raw[0], lo + o_raw[1]), (lo + cue[0], lo + cue[1])
    )


@dataclass
class _ModelVerifier:
    """Verifies the hypotheses of one document's model replies — CPU work that runs on the discovery worker."""

    source: SourceText
    registry: Registry
    out: Extraction
    chunks: list[Chunk]
    provider_name: str
    model_version: str | None
    seen: set[str] = field(default_factory=set)
    dropped: set[tuple[str, str, str, str]] = field(default_factory=set)
    sentence_spans: list[tuple[int, int]] | None = None
    sentence_starts: list[int] = field(default_factory=list)

    def _sentence_of(
        self, span: tuple[int, int], subject: Endpoint, obj: Endpoint, predicate: str
    ) -> tuple[int, int] | None:
        """The sentence of the source in which the quote names BOTH endpoints and states the predicate between them.
        A quote glued from neighbouring sentences («X writes reports. Y …») has none (DEF-27)."""
        if self.sentence_spans is None:
            self.sentence_spans = _sentences(self.source.body)
            self.sentence_starts = [a for a, _ in self.sentence_spans]
        first = max(0, bisect_right(self.sentence_starts, span[0]) - 1)
        for start, end in self.sentence_spans[first:]:
            if start >= span[1]:
                break
            lo, hi = max(start, span[0]), min(end, span[1])
            if lo < hi and isinstance(
                _evidence(self.source.body, lo, hi, subject, obj, predicate, self.registry), _Evidence
            ):
                return start, end
        return None

    def verify(self, relations: Sequence[ReplyRelation]) -> None:
        body, out = self.source.body, self.out
        for rel in relations:

            def drop(reason: str, rel: ReplyRelation = rel) -> None:
                key = (reason, rel.subject, rel.predicate, rel.object)
                if key not in self.dropped:
                    self.dropped.add(key)
                    out.unsupported.append(
                        Unsupported(reason, rel.subject, rel.predicate, rel.object, rel.quote)
                    )

            if rel.predicate not in {p.value for p in EntityPredicate}:
                drop("unknown_predicate")
                continue
            span = locate_quote(rel.quote, body) if rel.quote else None
            if span is None:
                drop("quote_not_found")
                continue
            subject = _endpoint_for(rel.subject, rel.subject_kind, self.registry)
            obj = _endpoint_for(rel.object, rel.object_kind, self.registry)
            found = _evidence(body, span[0], span[1], subject, obj, rel.predicate, self.registry)
            if isinstance(found, str):
                drop(found)
                continue
            sentence = self._sentence_of(span, subject, obj, rel.predicate)
            if sentence is None:
                drop("crosses_sentence")
                continue
            # the evidence is the part of the quote inside that one sentence
            span = (max(span[0], sentence[0]), min(span[1], sentence[1]))
            found = _evidence(body, span[0], span[1], subject, obj, rel.predicate, self.registry)
            if isinstance(found, str):  # cannot happen after _sentence_of; kept as a guard
                drop("crosses_sentence")
                continue
            # the same clause, negation and hedge checks as the rules, over the WHOLE source sentence: «Неверно, что
            # X записывает в Y», «It is not true that …» outside the model's quote count (DEF-26)
            s0 = sentence[0]
            text = body[s0 : sentence[1]]

            def local(sp: tuple[int, int], s0: int = s0) -> tuple[int, int]:
                return sp[0] - s0, sp[1] - s0

            names = sorted({*_name_spans(text, self.registry), local(found.subject), local(found.object)})
            clauses = _Clauses(_masked(text, names))
            first, later = sorted((local(found.subject), local(found.object)))
            reason = _clause_reason(clauses, names, first, later, local(found.cue), rel.predicate)
            if reason is not None:
                drop(reason)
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
            excerpt = body[span[0] : span[1]]
            candidate = Candidate(
                source_doc_id=self.source.document_id,
                source_revision=self.source.revision,
                source_status=self.source.status,
                subject=subject,
                predicate=rel.predicate,
                object=obj,
                section=_section_at(self.chunks, span[0]),
                start_offset=span[0],
                end_offset=span[1],
                excerpt=excerpt,
                excerpt_hash=_hash(excerpt),
                method="model",
                certainty="uncertain" if clauses.hedged else "explicit",
                explanation=rel.explanation or "Связь предложена моделью и подтверждена цитатой документа.",
                confidence=rel.confidence,
                model_provider=self.provider_name,
                model_version=self.model_version,
                prompt_version=PROMPT_VERSION,
            )
            if candidate.triple_key not in self.seen:
                self.seen.add(candidate.triple_key)
                out.candidates.append(candidate)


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
    verifier = _ModelVerifier(source, registry, out, chunks, provider_name, model_version)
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
        await run_off_loop(verifier.verify, reply.relations)  # never on the event loop (DEF-32)
    return out
