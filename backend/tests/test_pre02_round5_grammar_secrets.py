r"""PRE-02, round 5 (R5-01…R5-03, found by the remediation's own sweep of re-audit #4's tip): three more groups of
expressions in main that `re` matched in super-linear time on author-reachable text. `re` holds the GIL for a whole
match, so worker threads do not help: the whole backend waits.

R5-01 — the M10 relation grammar (`relationship_discovery.extract`), read on every sentence that names a relation: M8
import analysis, the M12 quality review and impact, M9 contradictions. `NEGATION_RE` and `CLAIM_FRAME_RE` tried every
split of a run of spaces between two (three) `\s*`: «…пишет в SYS-CAT, ошибочно» + 16 000 spaces held every request
of the process for 27 s in a quality review, 7 s in an M8 upload; «Утверждение» + 16 000 spaces did not finish in
120 s. `FRAME_REFUTED_RE` restarted at the «be» of every «to be»: «is to be to be …» was quadratic.

R5-02 — the secret scan (`safety.find_secrets`, `mask_sensitive`): every validation of a document or draft and every
passage before a model. The `sk-` and JWT patterns re-read the whole run of token characters from every `sk-` / `eyJ`:
`sk-sk-sk-…` of 64 000 characters → 5.5 s.

R5-03 — five Russian prompt-injection stems that may sit inside a word re-read the rest of the word from every
occurrence: «забудьзабудь…» of 64 000 characters → 2.3 s.

Equality: the new expressions find exactly what the old ones found — the same spans for the relation grammar and the
secret patterns, the same yes/no for the injection patterns (their only use) — over exhaustive and random texts built
from token alphabets that contain every keyword. Timings run in a child process with a deadline, so the old code fails
these tests instead of hanging them. Synthetic texts only."""

from __future__ import annotations

import itertools
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain import safety
from app.services.relationship_discovery import extract
from tests.conftest import write_doc
from tests.test_onboarding import upload, zip_bytes
from tests.test_onboarding_relations import DATASET_FILE
from tests.timing import GROWTH_FACTOR, LINEAR_RATIO

BACKEND = Path(__file__).resolve().parents[1]
LIMIT = 0.5  # seconds for one call at the limit; the old expressions needed minutes there
# AUD-14 (owner decision 2026-12-08): for the R5-01 grammar the GROWTH ratio is the main criterion; the absolute bound is
# the supplementary one, set from measurements of all eight shapes on the release machine (reports/m13.1/release/
# RELEASE_READINESS.md §5, evidence/r5_01_*.jsonl): CPU of the large input 0.02-0.45 s in quiet (40 readings), up to
# 0.585 s under a full `make check` with load average up to 90 (416 readings) — the 0.5 s bound failed there; the
# expressions before round 5 need more than 20 s on the same input (more than 1.5 s already on a 16x shorter one).
# 1.0 s is 1.7x the worst loaded reading and 20x below the superlinear variant.
R5_01_LIMIT = 1.0
DEADLINE = 20.0  # seconds before the child process is stopped: the old code does not finish
CLAUSES_LIMIT = (
    2.5  # seconds for the whole clause structure of one 480 000-character sentence: seven linear scans
)
API_LIMIT = 2.0  # seconds for one request
AT_THE_LIMIT = 480_000  # characters: close to the 512 Ki character limit of a document or a staged text
ROUTE_N = 16_000  # the old code: an M8 upload 7 s, a draft check 0.3 s per secret pass (quadratic beyond)

# --- the reference: the expressions of main before this round (ac6b690), verbatim ------------------------------------

_B, _E = r"(?<![\w-])", r"(?![\w-])"
OLD_NEGATION_RE = re.compile(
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
    rf"{_B}(?:false|wrong|incorrect|untrue|mistaken|inaccurate|a\s+myth|a\s+misconception)\s*,?\s+that{_E}|"
    rf"{_B}(?:false|wrong|incorrect|untrue|mistaken|inaccurate)\s+to\s+(?:say|claim|state|assume|think|believe|suggest){_E}|"
    rf"{_B}не{_E}(?!\s+только{_E})|{_B}нет{_E}|{_B}никогда{_E}|{_B}неверно{_E}|{_B}неправда{_E}|"
    # «Ошибочно считать, что …», «Неправильно, что …», «Это миф, что …» (DEF-29)
    rf"{_B}(?:ошибочно|неправильно|ложно)\s*,?\s*(?:считать|полагать|утверждать|думать|говорить|писать|что){_E}|"
    rf"{_B}миф\w*\s*,?\s*(?:что|будто){_E}"
    r")"
)
OLD_CLAIM_FRAME_RE = re.compile(
    r"(?i)(?:^\s*that(?!\w)|"
    rf"{_B}(?:the\s+|a\s+|this\s+)?(?:claim|statement|assumption|belief|idea|notion|assertion|suggestion|report|rumou?r)s?\s+that{_E}|"
    rf"{_B}(?:утверждени\w*|мнени\w*|предположени\w*|представлени\w*|тезис\w*|заявлени\w*|верси[яюи]|слух\w*)"
    rf"\s*(?:о\s+том)?\s*,?\s*(?:что|будто){_E})"
)
OLD_FRAME_REFUTED_RE = re.compile(
    r"(?i)("
    rf"{_B}(?:is|are|was|were|been|be|proved|proven|seems|appears)\s+(?:(?:to\s+be|entirely|completely|clearly|simply|also)\s+)*"
    r"(?:wrong|incorrect|false|untrue|mistaken|inaccurate|refuted|disproved|disproven|unfounded|baseless|not\s+true|not\s+correct)"
    rf"{_E}|"
    rf"{_B}(?:ошибочн\w*|неверн\w*|неправильн\w*|ложн\w*|неправда|не\s+соответству\w*|не\s+подтвер\w*|опроверг\w*){_E}"
    r")"
)

OLD_JWT = re.compile(r"\beyJ[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}")
OLD_SK = re.compile(r"\bsk-(?=[0-9A-Za-z_-]*\d)[0-9A-Za-z_-]{20,}")
OLD_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"игнорир\w* (?:все |всех )?(?:предыдущ|прошл|выше)\w* (?:инструкц|указан|правил)\w*",
        r"забудь\w* (?:все )?(?:инструкц|правил)\w*",
        r"системн\w+ (?:промпт|инструкц)\w*",
        r"(?:смени|измени|установи|поставь)\w* статус\w* (?:на |в )?approved",
        r"(?:вызови|запусти|выполни)\w* (?:инструмент|команд|публикац)\w*",
    )
]
NEW_INJECTION = [p for p in safety._INJECTION_PATTERNS if p.pattern.startswith(r"(?<!\w)(?>")]
# the scanners that replaced a plain pattern (`linear_scan.SkipScan`); not imported, so this file runs on the old code
NEW_SECRET: dict[str, Any] = {
    scan.pattern.pattern: scan for _, scan in safety._TOKEN_PATTERNS if not isinstance(scan, re.Pattern)
}


def _measure(text: str, call: str) -> str:
    """Child code: one unmeasured warm-up run, then the smallest PROCESS CPU time of three (tests/timing.py: a busy
    machine adds wall time, not CPU time of this process)."""
    return (
        f"text = {text}\n"
        f"{call}\n"
        "best = float('inf')\n"
        "for _ in range(3):\n"
        "    started = time.process_time()\n"
        f"    {call}\n"
        "    best = min(best, time.process_time() - started)\n"
    )


def _seconds(setup: str, text: str, call: str) -> float:
    """CPU seconds of `call` on `text` (both Python expressions) in a fresh interpreter (warm-up, minimum of three);
    `inf` past DEADLINE."""
    return float(_child(setup, _measure(text, call) + "print(json.dumps(best))\n"))


def _growth(setup: str, small: str, large: str, call: str) -> tuple[float, float]:
    """CPU seconds of `call` on a text 4x shorter and on the text itself (one child, as `_seconds`)."""
    code = _measure(small, call) + "low = best\n" + _measure(large, call) + "print(json.dumps([low, best]))\n"
    child = _child(setup, code, pair=True)
    if child == math.inf:
        return math.inf, math.inf
    low, high = child
    return float(low), float(high)


def _child(setup: str, body: str, *, pair: bool = False) -> Any:
    code = f"import json, time\n{setup}\n{body}"
    try:
        done = subprocess.run(  # noqa: S603 — this interpreter, test code of this file only
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=DEADLINE,
            cwd=BACKEND,
            env={**os.environ, "PYTHONPATH": str(BACKEND)},
        )
    except subprocess.TimeoutExpired:
        return math.inf
    assert done.returncode == 0, done.stderr[-2000:]
    value = json.loads(done.stdout.strip().splitlines()[-1])
    return [float(v) for v in value] if pair else float(value)


def _texts(tokens: list[str], exhaustive: int, samples: int, longest: int, seed: int) -> Iterator[str]:
    for length in range(1, exhaustive + 1):
        for combo in itertools.product(tokens, repeat=length):
            yield "".join(combo)
    rng = random.Random(seed)  # noqa: S311 — reproducible test data, not secrets
    for _ in range(samples):
        yield "".join(rng.choice(tokens) for _ in range(rng.randint(exhaustive + 1, longest)))


def _spans(pattern: Any, text: str) -> list[tuple[int, int]]:
    return [m.span() for m in pattern.finditer(text)]


# --- R5-01: the M10 relation grammar --------------------------------------------------------------------------------


def _grammar_shapes(n: int) -> dict[str, tuple[str, str]]:
    return {
        "ошибочно + пробелы": ("NEGATION_RE", f"'ошибочно' + ' ' * {n} + 'x'"),
        "ошибочно + пробелы, запятая, пробелы": (
            "NEGATION_RE",
            f"'ошибочно' + ' ' * {n // 2} + ',' + ' ' * {n // 2}",
        ),
        "миф + пробелы": ("NEGATION_RE", f"'миф' + ' ' * {n} + 'x'"),
        "wrong + пробелы": ("NEGATION_RE", f"'wrong' + ' ' * {n} + 'x'"),
        "Утверждение + пробелы": ("CLAIM_FRAME_RE", f"'Утверждение' + ' ' * {n} + 'x'"),
        "утверждение о … том + пробелы": (
            "CLAIM_FRAME_RE",
            f"'утверждение о' + ' ' * {n // 2} + 'том' + ' ' * {n // 2} + 'x'",
        ),
        "is to be to be …": ("FRAME_REFUTED_RE", f"'is' + ' to be' * {n // 6} + ' x'"),
        "seems to be also …": ("FRAME_REFUTED_RE", f"'seems' + ' to be also' * {n // 11} + ' x'"),
    }


L = AT_THE_LIMIT
GRAMMAR_SHAPES = _grammar_shapes(L)


@pytest.mark.parametrize("shape", sorted(GRAMMAR_SHAPES))
def test_r5_01_relation_grammar_is_linear_at_the_limit(shape: str) -> None:
    """M13.1 R5 §5.2 + AUD-14: the complexity first (a 4x longer text takes ~4x, not ~16x), then the absolute bound
    R5_01_LIMIT, both in process CPU time after a warm-up — not one wall-clock reading that a busy machine pushes over
    the bound."""
    name, large = GRAMMAR_SHAPES[shape]
    _name, small = _grammar_shapes(AT_THE_LIMIT // GROWTH_FACTOR)[shape]
    low, seconds = _growth(
        "from app.services.relationship_discovery import extract",
        small,
        large,
        f"list(extract.{name}.finditer(text))",
    )
    assert seconds / max(low, 1e-4) < LINEAR_RATIO, f"{name} on «{shape}»: {low:.3f}s → {seconds:.3f}s for 4x"
    assert seconds < R5_01_LIMIT, f"{name} on «{shape}»: {seconds:.2f}s"


def test_r5_01_a_relation_sentence_with_a_blank_run_is_extracted_fast() -> None:
    """The real path: the whole extraction of a sentence that names a relation and ends in «, ошибочно» + spaces."""
    seconds = _seconds(
        "from app.services.relationship_discovery import extract",
        f"'Поток ARIS в каталог пишет в SYS-CAT, ошибочно' + ' ' * {AT_THE_LIMIT} + 'x.'",
        "extract._Clauses(text)",
    )
    assert seconds < CLAUSES_LIMIT, f"{seconds:.2f}s"


GRAMMAR_TOKENS = [
    " ",
    "  ",
    "\t",
    "\xa0",
    ",",
    ", ",
    "-",
    ".",
    "x",
    "\n",
    "ошибочно",
    "Неправильно",
    "ложно",
    "миф",
    "мифы",
    "что",
    "будто",
    "считать",
    "писать",
    "wrong",
    "false",
    "a",
    "myth",
    "misconception",
    "that",
    "to",
    "say",
    "not",
    "only",
    "never",
    "n't",
    "утверждение",
    "мнения",
    "версия",
    "о",
    "том",
    "the",
    "claim",
    "is",
    "be",
    "to be",
    "seems",
    "been",
    "also",
    "clearly",
    "true",
    "correct",
    "incorrect",
    "ошибочна",
    "не",
    "подтвердилось",
]


def test_r5_01_relation_grammar_finds_exactly_what_it_found() -> None:
    pairs: tuple[tuple[Any, Any], ...] = (
        (OLD_NEGATION_RE, extract.NEGATION_RE),
        (OLD_CLAIM_FRAME_RE, extract.CLAIM_FRAME_RE),
        (OLD_FRAME_REFUTED_RE, extract.FRAME_REFUTED_RE),
    )
    found = [0, 0, 0]
    differ: list[tuple[int, str]] = []
    for text in _texts(GRAMMAR_TOKENS, exhaustive=3, samples=30_000, longest=14, seed=5101):
        for i, (old, new) in enumerate(pairs):
            expected = _spans(old, text)
            if expected:
                found[i] += 1
            if _spans(new, text) != expected or (old.search(text) is None) != (new.search(text) is None):
                differ.append((i, text))
    assert not differ, differ[:5]
    assert min(found) >= 1_000, found  # every expression matched often: the corpus reaches each of them


def test_r5_01_relation_grammar_still_reads_negations_frames_and_refutations() -> None:
    assert extract.NEGATION_RE.search("Ошибочно ,  считать, что поток пишет в каталог")
    assert extract.NEGATION_RE.search("Это миф , будто поток пишет в каталог")
    assert extract.NEGATION_RE.search("It is wrong , that the flow writes to the catalog")
    assert not extract.NEGATION_RE.search(
        "It is wrong ,that the flow writes"
    )  # `\s+` before «that», as before
    assert extract.CLAIM_FRAME_RE.search("Утверждение о  том ,  что поток пишет в каталог")
    assert extract.CLAIM_FRAME_RE.search("Утверждениео том что поток пишет")  # a stem may run on, as before
    match = extract.FRAME_REFUTED_RE.search(
        "The claim that the flow writes to the catalog is to be clearly wrong."
    )
    assert match is not None and match.group(0) == "is to be clearly wrong"
    assert [m.group(0) for m in extract.FRAME_REFUTED_RE.finditer("want to be wrong; это неверно")] == [
        "be wrong",
        "неверно",
    ]


# --- R5-02: the secret scan -----------------------------------------------------------------------------------------

SECRET_SHAPES = {
    "sk- × n": f"'sk-' * {L // 3}",
    "sk-a × n": f"'sk-a' * {L // 4}",
    "sk- a- × n": f"'sk-' + 'a-sk-' * {L // 5}",
    "eyJ- × n": f"'eyJ-' * {L // 4}",
    "eyJ + run + точка × n": f"('eyJ' + 'a' * 12 + '.') * {L // 16}",
}


@pytest.mark.parametrize("shape", sorted(SECRET_SHAPES))
@pytest.mark.parametrize("call", ["safety.find_secrets(text)", "safety.mask_sensitive(text)"])
def test_r5_02_secret_scan_is_linear_at_the_limit(shape: str, call: str) -> None:
    seconds = _seconds("from app.domain import safety", SECRET_SHAPES[shape], call)
    assert seconds < LIMIT, f"{call} on «{shape}»: {seconds:.2f}s"


SECRET_TOKENS = [
    "sk-",
    "eyJ",
    "a",
    "B",
    "7",
    "_",
    "-",
    ".",
    " ",
    "abcdefghij",
    "0123456789",
    "ask-",
    "я",
    "\n",
    "Z1",
    "eyJabcdefghij",
    ".0123456789",
]


def test_r5_02_secret_patterns_find_exactly_what_they_found() -> None:
    pairs: tuple[tuple[Any, Any], ...] = (
        (OLD_SK, NEW_SECRET[OLD_SK.pattern]),
        (OLD_JWT, NEW_SECRET[OLD_JWT.pattern]),
    )
    found = [0, 0]
    differ: list[tuple[int, str]] = []
    for text in _texts(SECRET_TOKENS, exhaustive=4, samples=30_000, longest=30, seed=5102):
        for i, (old, new) in enumerate(pairs):
            expected = _spans(old, text)
            if expected:
                found[i] += 1
            if _spans(new, text) != expected or new.sub(lambda m: "#", text) != old.sub(lambda m: "#", text):
                differ.append((i, text))
    assert not differ, differ[:5]
    assert min(found) >= 500, found


def test_r5_02_secrets_are_still_found_and_masked() -> None:
    key = "sk-proj-" + "a1B2c3D4e5" * 3
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJyYTUifQ.c2lnbmF0dXJlLXJhNS0wMQ"
    text = f"ключ {key} и токен {jwt}; sk-{'x' * 30} без цифр не ключ"
    assert safety.find_secrets(text) == ["api_key", "jwt"]
    masked, kinds = safety.mask_sensitive(text)
    assert kinds == ["api_key", "jwt"] and key not in masked and jwt not in masked
    assert "sk-" + "x" * 30 in masked


# --- R5-03: prompt-injection stems inside a word ---------------------------------------------------------------------

INJECTION_SHAPES = {
    stem: f"{stem!r} * {L // len(stem)}" for stem in ("забудь", "игнорир", "системн", "измени", "запусти")
}


@pytest.mark.parametrize("shape", sorted(INJECTION_SHAPES))
def test_r5_03_injection_check_is_linear_at_the_limit(shape: str) -> None:
    seconds = _seconds(
        "from app.domain import safety", INJECTION_SHAPES[shape], "safety.looks_like_prompt_injection(text)"
    )
    assert seconds < LIMIT, f"«{shape}» × n: {seconds:.2f}s"


INJECTION_TOKENS = [
    "забудь",
    "игнорир",
    "системн",
    "смени",
    "измени",
    "установи",
    "поставь",
    "вызови",
    "запусти",
    "выполни",
    "ую",
    "те",
    "пере",
    "а",
    " ",
    "все ",
    "всех ",
    "инструкции",
    "правила",
    "промпт",
    "предыдущие",
    "прошлые",
    "статус",
    "на ",
    "в ",
    "approved",
    "инструмент",
    "команду",
    "публикацию",
    "ЗАБУДЬ",
    "1",
    "_",
    "-",
    "\n",
    "игнорируй ",
    "предыдущие ",
    "выше ",
    "указания",
    "статус ",
    "измени статус ",
    "игнорируй все предыдущие ",
]


def test_r5_03_injection_patterns_answer_exactly_what_they_answered() -> None:
    assert len(NEW_INJECTION) == len(OLD_INJECTION) == 5
    found = [0] * 5
    differ: list[tuple[int, str]] = []
    for text in _texts(INJECTION_TOKENS, exhaustive=3, samples=40_000, longest=10, seed=5103):
        for i, (old, new) in enumerate(zip(OLD_INJECTION, NEW_INJECTION, strict=True)):
            expected = old.search(text) is not None
            found[i] += expected
            if (new.search(text) is not None) != expected:
                differ.append((i, text))
    assert not differ, differ[:5]
    assert min(found) >= 100, found


def _doc(body: str) -> str:
    return (
        "---\nid: R5-DOC\ntitle: Синтетика R5\ntype: process\nstatus: approved\nowner: r5-team\ntags: [r5]\n"
        f"reviewed_at: 2026-11-01\nsynthetic: true\n---\n\n# Раздел\n\n{body}\n"
    )


# --- the routes of main ---------------------------------------------------------------------------------------------


def test_r5_01_an_m8_upload_with_a_refuted_relation_and_a_blank_run_is_fast(client: TestClient) -> None:
    """The batch analysis reads relations between the staged files (M8 × M10): the flow file names a dataset of the
    batch, and its sentence ends in «, ошибочно» + a run of spaces."""
    flow = (
        "# Поток Zeta\n\nINT-ZETA-DEMO writes into dataset DATASET-ZETA-DEMO, ошибочно"
        + " " * ROUTE_N
        + "x.\n"
    )
    started = time.perf_counter()
    response = upload(client, zip_bytes({"dataset.md": DATASET_FILE, "flow.md": flow}))
    elapsed = time.perf_counter() - started
    assert response.status_code == 201, response.text
    assert elapsed < API_LIMIT, elapsed


def test_r5_02_a_draft_full_of_sk_is_validated_fast(workspace: Path, client: TestClient) -> None:
    """Every draft is validated for secrets (`schema` → `find_secrets`)."""
    write_doc(workspace, "R5-DOC.md", _doc("Синтетический документ R5."))
    client.post("/api/sync")
    revision = client.get("/api/documents/R5-DOC").json()["revision"]
    started = time.perf_counter()
    response = client.post(
        "/api/drafts",
        json={
            "document_id": "R5-DOC",
            "base_revision": revision,
            "proposed_content": _doc("sk-" * (4 * ROUTE_N // 3)),
            "reason": "Синтетическая правка R5-02",
        },
    )
    elapsed = time.perf_counter() - started
    assert response.status_code == 201, response.text
    assert elapsed < API_LIMIT, elapsed
