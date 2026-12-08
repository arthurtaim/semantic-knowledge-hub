"""AUD-01 (independent audit of M13.1, P1, merge and deploy blocker): claim attribution was superlinear.

A synthetic 40 KB bulk-import `.md` held the whole backend — `/api/health` included — for 15.6 s, 80 KB for 65 s: one
`re` call holds the GIL, so moving it to a worker thread does not help. Profiled on 343a881 (`attribution_bench`,
`reports/m13.1/audit/AUD01_AUD02_REMEDIATION.md` §1):
- `_JOIN_RE` (`\\s*,?\\s*(?:и|или|and|or)\\s+`, fullmatch on the gap between two names): two `\\s*` around an optional
  comma split a run of whitespace in every possible way — quadratic in the run;
- `_CLAUSE_BREAK_RE` (`\\s*;\\s*` in `re.split`): from every position inside a run of whitespace `\\s*` scans the rest
  of the run before failing on «;» — quadratic in the run;
- `governed()`: every relation word sliced and split the WHOLE gap to the next name — O(relation words × distance);
  every relation word re-walked the same coordinated chain — O(relation words × chain);
- `roles()`: the free names were de-duplicated against a list — O(names²).
The fix keeps the semantics and the document limit: linear patterns, a gap read only up to `MAX_GOVERN_WORDS` words,
one walk per chain, a set. These tests run every consumer (M13 `claims_of`, M12 `_claims`, M10 `extract_rules`) and the
module's own functions on every input shape of the owner's task at 128 → 512 KB: the CPU time of the measuring thread
grows ~4x for linear code, ~16x for a quadratic one (`tests/timing.py`, the R5.2 method). The end-to-end tests send the
worst shape at the document limit through the bulk import and the M12 review while a heartbeat runs on the app's loop.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import build_record
from app.domain import attribution
from app.evaluation.attribution_bench import FRONT, SHAPES, body
from app.orchestration.claims import claims_of
from app.services import quality_review as qr
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
from tests.conftest import CLIENT_HEADERS
from tests.timing import GROWTH_FACTOR, LINEAR_RATIO, growth_ratio

SIZE = 512_000  # the default document limit (`max_document_bytes`, 512 KiB) — not a smaller, friendlier input
# CPU seconds of one call at SIZE. The linear code on a laptop, worst shape per consumer: M10 extract_rules 0.78 s
# (mostly its own pre-existing span index), M13 claims_of 0.56 s, M12 _claims 0.50 s, the module's functions ≤ 0.07 s.
# The old code: claims_of 11.8 s, M12 47 s, M10 42 s at 512 KB; the whitespace shapes: hours.
BOUND = 2.0
GAP = 1.0  # seconds: the longest pause of the app's event loop while the worst document is analysed


def _m12(text: str) -> int:
    record = build_record(
        (FRONT + "# Раздел\n\n" + text + "\n").encode("utf-8"),
        path="SYN-AUD-001.md",
        source="local",
        source_uri_for="local://{id}",
        revision="r",
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert record is not None
    return len(qr._claims(record))


def _m10(text: str) -> int:
    source = SourceText(
        document_id="SYN-AUD-001", revision="r", status="approved", title="t", body="## Потоки\n\n" + text
    )
    return len(extract_rules(source, Registry()).candidates)


def _governed(text: str) -> int:
    return len(attribution.governed(text, [m.span() for m in qr._KEY_RE.finditer(text)]))


CONSUMERS: dict[str, Callable[[str], int]] = {
    "m13_claims_of": lambda text: len(claims_of(text)),
    "m12_claims": _m12,
    "m10_extract_rules": _m10,
    "governed": _governed,
    "clauses": lambda text: len(attribution.clauses(text)),
    "roles": lambda text: len(attribution.roles(text, qr._KEY_RE)[0]),
}


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("consumer", sorted(CONSUMERS))
def test_aud01_attribution_is_linear_in_the_input(consumer: str, shape: str) -> None:
    call = CONSUMERS[consumer]
    texts = {n: body(shape, n) for n in (SIZE // GROWTH_FACTOR, SIZE)}
    ratio, small, large = growth_ratio(lambda n: call(texts[n]), SIZE, repeats=2)
    assert ratio < LINEAR_RATIO, (
        f"{consumer}/{shape}: x{GROWTH_FACTOR} input → x{ratio:.1f} CPU ({small:.3f}→{large:.3f} s)"
    )
    assert large < BOUND, f"{consumer}/{shape}: {large:.2f} s CPU at {SIZE // 1000} KB"


def test_aud01_the_auditor_reproduction_is_fast_at_every_size() -> None:
    """The auditor's file («… вместо A⟨N spaces⟩B.») through the three consumers at 10…320 KB: every size within the
    linear BOUND — the old code took 1.2 / 4.1 / 15.6 / 65 s at 10 / 20 / 40 / 80 KB (the whole upload)."""
    for size in (10_000, 20_000, 40_000, 80_000, 160_000, 320_000):
        text = body("ws_between_ids", size)
        for name in ("m13_claims_of", "m12_claims", "m10_extract_rules"):
            started = time.thread_time()
            CONSUMERS[name](text)
            spent = time.thread_time() - started
            assert spent < BOUND, f"{name} at {size // 1000} KB: {spent:.2f} s CPU"


INSIDE_ONE_TOKEN = [
    "relation_words_in_one_token",
    "source_words_in_one_token",
    "bracketed_relation_words",
    "source_words_before_a_chain",
    "source_words_before_spaces",
]


@pytest.mark.parametrize("shape", INSIDE_ONE_TOKEN)
def test_aud01_relation_words_inside_one_token_are_read_once_per_name(shape: str) -> None:
    """Found after the first fix (c0bdbcf), before the hand-off: «вместо/вместо/…» — thousands of relation words in ONE
    whitespace-free token before a name they cannot govern (more than MAX_GOVERN_WORDS words, or a pending source
    word). Every relation word re-read the rest of the token, and every source word re-read the gap for its last word,
    the run of spaces after the name and the chain: claims_of 1.2 / 5.8 / 28.4 s CPU at 40 / 80 / 160 KB. Now the
    stretch before a name is read once (`_Reach`): ~0.02 s at 64 KB."""
    text = body(shape, 64_000)
    names = [m.span() for m in qr._KEY_RE.finditer(text)]
    started = time.thread_time()
    attribution.governance(text, names)
    spent = time.thread_time() - started
    assert spent < 0.25, f"{shape}: {spent:.2f} s CPU at 64 KB"


# --- end to end: the bulk import and the M12 review do not stop the app ---------------------------------------------
def _beat_while(client: TestClient, request: Callable[[httpx.AsyncClient], object]) -> tuple[object, float]:
    """The response and the longest pause of a 10 ms heartbeat on the app's event loop while the request ran."""

    async def run() -> tuple[object, float]:
        done = asyncio.Event()
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS, timeout=300
        ) as ac:

            async def call() -> object:
                try:
                    return await request(ac)  # type: ignore[misc]
                finally:
                    done.set()

            async def beat() -> float:
                worst, last = 0.0, time.perf_counter()
                while not done.is_set():
                    await asyncio.sleep(0.01)
                    now = time.perf_counter()
                    worst, last = max(worst, now - last), now
                return worst

            response, gap = await asyncio.gather(call(), beat())
            return response, gap

    return client.portal.call(run)  # type: ignore[union-attr]


@pytest.mark.parametrize("shape", ["ws_between_ids", "mixed_whitespace", "many_ids", "relation_chain"])
def test_aud01_a_bulk_import_of_the_worst_document_does_not_stop_the_app(
    client: TestClient, shape: str
) -> None:
    content = ("# AUD-01\n\n" + body(shape, SIZE) + "\n").encode("utf-8")
    response, gap = _beat_while(
        client,
        lambda ac: ac.post(
            "/api/onboarding/batches",
            files=[("files", ("aud01.md", content, "text/markdown"))],
            data={"source_kind": "files"},
        ),
    )
    assert isinstance(response, httpx.Response) and response.status_code == 201, getattr(
        response, "text", response
    )
    assert gap < GAP, f"{shape}: the app stood still for {gap:.2f} s"


def test_aud01_the_m12_review_of_the_worst_draft_does_not_stop_the_app(client: TestClient) -> None:
    doc = client.get("/api/documents/SEM-DEC-001").json()
    head, sep, rest = str(doc["raw"]).partition("\n---\n")
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "SEM-DEC-001",
            "base_revision": doc["revision"],
            "proposed_content": head + sep + "\n# AUD-01\n\n" + body("ws_between_ids", SIZE) + "\n" + rest,
            "reason": "Синтетика AUD-01",
        },
    )
    assert created.status_code == 201, created.text
    draft_id = created.json()["id"]
    response, gap = _beat_while(
        client,
        lambda ac: ac.post(
            f"/api/drafts/{draft_id}/quality-review", json={"mode": "rules", "scope": "linked"}
        ),
    )
    assert isinstance(response, httpx.Response) and response.status_code == 200, getattr(
        response, "text", response
    )
    assert gap < GAP, f"the app stood still for {gap:.2f} s"
