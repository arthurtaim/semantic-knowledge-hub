"""DEF-M12-005 (M12 independent audit; docs/DOCUMENT_IMPACT.md §3 «Граница»): one «Влияние изменений» preview never
blocks the event loop, parses the proposed text once and bounds its heavy work BEFORE doing it — what it did not read is
said in the answer, never left out silently. Synthetic documents only (DEF5-*)."""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import app.adapters.knowledge.records as records_mod
import app.domain.schema as schema_mod
import app.services.impact as impact_mod
from app.domain.wikilinks import extract_wikilinks
from tests.conftest import CLIENT_HEADERS, write_doc
from tests.timing import GROWTH_FACTOR, LINEAR_RATIO, growth_ratio, growth_ratio_in_child

TARGET = "DEF5-TGT-001"
# PRE-06 (owner decision 2026-12-09): measured in a child interpreter, the growth ratio first. The bound comes from the
# same measurement on the release machine (reports/m13.1/release/RELEASE_READINESS.md §5.3, evidence/def005_child_*):
# CPU of the large input 1.15-1.29 s in quiet (20 runs), 1.63-1.91 s next to 10/20/40 busy processes (30 runs, load
# average up to 200); the parser before DEF-M12-005 (`]]` searched to the end of the text) 6.75-7.80 s with a growth of
# x9.4-11.5 — at this size the growth alone is borderline, the bound catches it. 3.0 s is 1.6x the worst loaded reading
# and 2.2x below the superlinear parser.
UNCLOSED_LIMIT = 3.0


def _doc(doc_id: str, body: str, extra: str = "") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: approved\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-02\n{extra}synthetic: true\n---\n\n{body}"
    )


def _world(
    client_factory: Callable[..., TestClient], tmp_path: Path, docs: dict[str, str], **overrides: Any
) -> TestClient:
    root = tmp_path / "def5" / "knowledge"
    root.mkdir(parents=True)
    for doc_id, text in docs.items():
        write_doc(root, f"{doc_id}.md", text)
    return client_factory(local_knowledge_dir=root, work_seed_demo=False, **overrides)


def _revision(client: TestClient, doc_id: str) -> str:
    return str(client.get(f"/api/documents/{doc_id}").json()["revision"])


def _post(client: TestClient, content: str) -> httpx.Response:
    return client.post(
        f"/api/documents/{TARGET}/impact",
        json={"base_revision": _revision(client, TARGET), "proposed_content": content},
    )


def _loop_gap(
    client: TestClient, request: Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]
) -> tuple[httpx.Response, float]:
    """The request and the longest pause of a 10 ms heartbeat on the app's own event loop while it ran: a pause of
    a second means every other request of the process waited for this one."""

    async def run() -> tuple[httpx.Response, float]:
        done = asyncio.Event()
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS
        ) as ac:

            async def call() -> httpx.Response:
                try:
                    return await request(ac)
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


def _vocabulary(prefix: str, size: int) -> list[str]:
    return [f"{prefix}{chr(0x430 + i % 32)}{chr(0x430 + (i // 32) % 32)}ние" for i in range(size)]


def _filler(words: list[str], lines: int, seed: int) -> str:
    rng = random.Random(seed)  # noqa: S311 — synthetic filler, not security
    return "\n".join(" ".join(rng.choice(words) for _ in range(12)) + "." for _ in range(lines))


def test_def005_the_quote_scan_of_large_linking_documents_never_blocks_the_event_loop(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    removed = _vocabulary("слово", 600)
    filler = _filler(_vocabulary("текст", 3000), 400, seed=5)  # ~53 000 characters, no removed word
    docs = {
        f"DEF5-SPK-{i:03d}": _doc(f"DEF5-SPK-{i:03d}", f"# Луч {i}\n\nСсылка на [[{TARGET}]].\n\n{filler}\n")
        for i in range(100)
    }
    docs[TARGET] = _doc(TARGET, "# Цель\n\n" + _filler(removed, 60, seed=1) + "\n")
    client = _world(
        client_factory, tmp_path, docs, entity_graph_enabled=False, relationship_discovery_enabled=False
    )
    base = _revision(client, TARGET)
    proposed = _doc(TARGET, "# Цель\n\nВсё переписано коротко и иначе.\n")
    response, gap = _loop_gap(
        client,
        lambda ac: ac.post(
            f"/api/documents/{TARGET}/impact", json={"base_revision": base, "proposed_content": proposed}
        ),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["summary"]["documents"] == 100 and result["summary"]["may_require_review"] == 0
    assert gap < 0.3, f"the event loop stood still for {gap:.2f}s during one preview"


def test_def005_the_proposed_text_is_parsed_once_and_never_on_the_event_loop(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _world(
        client_factory,
        tmp_path,
        {
            TARGET: _doc(TARGET, "# Цель\n\nТекст цели, достаточно длинный для документа.\n"),
            "DEF5-LNK-001": _doc("DEF5-LNK-001", f"Документ ссылается на цель: [[{TARGET}]].\n"),
        },
    )
    proposed = _doc(TARGET, "# Цель\n\n" + " ".join(f"[[DEF5-X-{i:04d}]]" for i in range(300)) + "\n")
    real = schema_mod.parse_document
    parses: list[bool] = []  # one entry per parse of the proposed text: True = it ran on the event loop

    def spy(text: str, **kwargs: Any) -> Any:
        if text == proposed:
            try:
                asyncio.get_running_loop()
                parses.append(True)
            except RuntimeError:
                parses.append(False)
        return real(text, **kwargs)

    monkeypatch.setattr(records_mod, "parse_document", spy)
    monkeypatch.setattr(impact_mod, "parse_document", spy)
    response = _post(client, proposed)
    assert response.status_code == 200, response.text
    assert parses == [False], parses


def test_def005_the_quote_scan_has_a_size_budget_and_says_what_it_did_not_read(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    padding = "\n".join("Строка заполнения без нужного слова номер." for _ in range(200))
    docs = {
        TARGET: _doc(TARGET, "# Цель\n\nСверка выполняется ежедневно оператором.\n"),
        "DEF5-A-001": _doc("DEF5-A-001", f"См. [[{TARGET}]]. Отчёт ежедневно.\n"),
        "DEF5-B-002": _doc("DEF5-B-002", f"См. [[{TARGET}]].\n\n{padding}\n\nОтчёт ежедневно.\n"),
        "DEF5-C-003": _doc("DEF5-C-003", f"См. [[{TARGET}]]. Сверка ежедневно.\n"),
    }
    client = _world(client_factory, tmp_path, docs)
    budget = 400  # A and C fit, B (~9 000 characters) does not
    monkeypatch.setattr(impact_mod, "MAX_QUOTE_SCAN_CHARS", budget, raising=False)
    result = _post(client, _doc(TARGET, "# Цель\n\nСверка выполняется оператором.\n")).json()
    items = {i["id"]: i for i in result["potentially_affected"] if i["kind"] == "document"}
    for scanned in ("DEF5-A-001", "DEF5-C-003"):
        assert items[scanned]["label"] == "may_require_review"
        assert [q["term"] for q in items[scanned]["quotes"]] == ["ежедневно"]
    skipped = items["DEF5-B-002"]
    # not read: no invented quote, no «does not mention» claim — it says it was not checked
    assert skipped["label"] == "related_only" and skipped["quotes"] == []
    assert "не проверял" in skipped["why"] and "не упоминает" not in skipped["why"]
    assert result["truncated"] is True
    assert result["summary"]["documents"] == 3 and result["summary"]["may_require_review"] == 2
    [warning] = [w for w in result["warnings"] if "не проверены" in w]
    assert "1 " in warning and str(budget) in warning.replace(" ", "")


def test_def005_the_quote_scan_also_bounds_the_distinct_words_it_stems(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs = {
        TARGET: _doc(TARGET, "# Цель\n\nСверка выполняется ежедневно оператором.\n"),
        "DEF5-A-001": _doc("DEF5-A-001", f"См. [[{TARGET}]]. Отчёт ежедневно.\n"),
        "DEF5-C-003": _doc("DEF5-C-003", f"См. [[{TARGET}]]. Сверка ежедневно.\n"),
    }
    client = _world(client_factory, tmp_path, docs)
    monkeypatch.setattr(impact_mod, "MAX_QUOTE_SCAN_WORDS", 1)  # spent by the first document read
    result = _post(client, _doc(TARGET, "# Цель\n\nСверка выполняется оператором.\n")).json()
    items = {i["id"]: i for i in result["potentially_affected"] if i["kind"] == "document"}
    assert items["DEF5-A-001"]["label"] == "may_require_review" and items["DEF5-A-001"]["quotes"]
    assert items["DEF5-C-003"]["label"] == "related_only" and "не проверял" in items["DEF5-C-003"]["why"]
    assert result["truncated"] is True
    assert any("не проверены в 1 из 2" in w for w in result["warnings"]), result["warnings"]


def _links_on_one_line(n: int) -> str:
    return "Начало. " + " ".join(f"[[DEF5-X-{i:05d}]]" for i in range(n)) + "\n"


def test_def005_many_wikilinks_on_one_line_are_parsed_in_linear_time() -> None:
    """M13.1 R5 §5.2: correctness on the result; complexity by the growth ratio; the absolute bound (unchanged) on the
    CPU minimum after a warm-up (tests/timing.py) — the machine's load is not the code's speed."""
    links = extract_wikilinks(_links_on_one_line(12000))
    assert len(links) == 12000
    assert [link.line for link in links[:2]] == [1, 1] and all(len(link.excerpt) <= 200 for link in links)
    bodies = {n: _links_on_one_line(n) for n in (12000 // GROWTH_FACTOR, 12000)}
    ratio, small, large = growth_ratio(lambda n: extract_wikilinks(bodies[n]), 12000, repeats=2)
    assert ratio < LINEAR_RATIO, f"{small:.2f}s → {large:.2f}s for 4x the links on one line: not linear"
    assert large < 1.5, f"{large:.2f}s CPU for 12 000 links on one line"


def test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time() -> None:
    """The growth ratio is the main criterion, the CPU bound UNCLOSED_LIMIT the supplementary one — both measured in a
    fresh interpreter (PRE-06, tests/timing.py `growth_ratio_in_child`): markdown-it parses nested «[[» by deep
    recursion, and in this process the same call cost more the deeper pytest's own stack lay under it."""
    assert extract_wikilinks("Текст " + "[[" * 60000 + " конец.\n") == []
    ratio, small, large = growth_ratio_in_child(
        "from app.domain.wikilinks import extract_wikilinks",
        "extract_wikilinks('Текст ' + '[[' * n + ' конец.\\n')",
        60000,
    )
    assert ratio < LINEAR_RATIO, f"{small:.2f}s → {large:.2f}s for 4x the unclosed «[[»: not linear"
    assert large < UNCLOSED_LIMIT, f"{large:.2f}s CPU for 60 000 unclosed «[[»"


_OLD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def test_def005_section_headings_are_read_exactly_as_before_without_backtracking() -> None:
    rng = random.Random(17)  # noqa: S311 — fuzzing input, not security
    alphabet = "# \tаb #"
    for _ in range(20000):
        line = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        old = _OLD_HEADING_RE.match(line)
        assert impact_mod._heading_text(line) == (old.group(2).strip() if old else None), repr(line)
    started = time.perf_counter()
    assert impact_mod._headings(["# a" + " " * 50000 + "b", "текст"]) == ["a" + " " * 50000 + "b"] * 2
    assert time.perf_counter() - started < 0.5


def test_def005_unclosed_brackets_in_the_proposed_text_keep_the_preview_bounded(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path, {TARGET: _doc(TARGET, "# Цель\n\nСверка ежедневно.\n")})
    started = time.perf_counter()
    response = _post(client, _doc(TARGET, "# Цель\n\nСверка " + "[[" * 30000 + " еженедельно.\n"))
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    assert elapsed < 2.0, f"{elapsed:.2f}s for one preview"
