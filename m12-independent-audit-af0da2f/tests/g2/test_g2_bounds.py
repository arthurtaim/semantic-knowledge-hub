"""M12-G2 independent audit — A-G2-08 (cap, bounded depth 2, bounded inputs) and A-G2-09 (snapshot switch during a
preview). Correct behaviour is asserted (a failure = a defect). Runs are bounded (a few MB, a few seconds)."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any

import httpx
import pytest

import app.services.impact as impact_mod
from audit_fx import doc
from g2_fx import D, base_corpus, d_proposed, d_text, docs_of, impact, ok, raw, rev, world
from tests.conftest import write_doc

LIMIT_S = 5.0


def _hub_corpus(n1: int, n2_per: int, body_words: int = 0) -> dict[str, str]:
    filler = ""
    if body_words:
        rng = random.Random(7)
        vocab = [f"слово{chr(0x430 + i % 32)}{chr(0x430 + (i // 32) % 32)}ние" for i in range(4000)]
        filler = "\n\n" + "\n".join(
            " ".join(rng.choice(vocab) for _ in range(12)) + "." for _ in range(body_words // 12)
        )
    docs = {D: d_text()}
    for i in range(n1):
        docs[f"AUD-SPK-{i:04d}"] = doc(f"AUD-SPK-{i:04d}", f"# Луч {i}\n\nСсылка на [[AUD-TGT-001]] ежедневно.{filler}\n")
        for j in range(n2_per):
            k = f"AUD-SP2-{i:04d}-{j}"
            docs[k] = doc(k, f"# Второй луч {i}-{j}\n\nСсылка на [[AUD-SPK-{i:04d}]] и только.\n")
    return docs


def _timed(fn: Any) -> tuple[Any, float]:
    t0 = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t0


def test_a08_hub_of_450_backlinkers_is_capped_and_fast_at_both_depths(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", _hub_corpus(450, 1))
    rev(c, D)  # warm the snapshot
    base = rev(c, D)
    r1, t1 = _timed(lambda: ok(impact(c, D, d_proposed(), base=base, depth=1)))
    r2, t2 = _timed(lambda: ok(impact(c, D, d_proposed(), base=base, depth=2)))
    print("HUB450_TIMES_s", round(t1, 2), round(t2, 2))
    assert len(r1["potentially_affected"]) == 200 and r1["truncated"] is True
    assert r1["summary"]["documents"] == 450
    assert len(r2["potentially_affected"]) == 200 and r2["truncated"] is True
    assert r2["summary"]["documents"] == 900
    assert all(i["depth"] == 1 for i in r2["potentially_affected"][:200] if i["kind"] == "document")
    assert t1 < LIMIT_S and t2 < LIMIT_S


@pytest.mark.parametrize("entity_graph", [True, False])
def test_a08_large_linking_documents_quote_scan_stays_bounded(make_client, tmp_path, entity_graph):
    """300 backlinkers of ~40 KB each that do NOT use any removed word; the change removes ~1500 distinct words.
    The removed-term quote scan reads every linking document to its end (before the 200 cut), on the event loop."""
    rng = random.Random(11)
    vocab_b = [f"текст{chr(0x430 + i % 32)}{chr(0x430 + (i // 32) % 32)}ость" for i in range(4000)]
    filler = "\n".join(" ".join(rng.choice(vocab_b) for _ in range(12)) + "." for _ in range(400))
    docs = {f"AUD-SPK-{i:04d}": doc(f"AUD-SPK-{i:04d}", f"# Луч {i}\n\nСсылка на [[AUD-TGT-001]].\n\n{filler}\n")
            for i in range(300)}
    vocab_a = [f"слово{chr(0x430 + i % 32)}{chr(0x430 + (i // 32) % 32)}ние" for i in range(1500)]
    old_body = "# Цель\n\n" + "\n".join(" ".join(vocab_a[j:j + 12]) + "." for j in range(0, 1500, 12)) + "\n"
    docs[D] = doc(D, old_body)
    c, _ = world(make_client, tmp_path, "w", docs, entity_graph_enabled=entity_graph,
                 relationship_discovery_enabled=entity_graph)
    base = rev(c, D)
    total = sum(len(t.encode()) for t in docs.values())
    res, t = _timed(lambda: ok(impact(c, D, doc(D, "# Цель\n\nВсё переписано коротко и иначе.\n"), base=base)))
    print("BIG_LINKERS entity_graph", entity_graph, "corpus_MB", round(total / 1e6, 1), "time_s", round(t, 2),
          "review", res["summary"]["may_require_review"], "docs", res["summary"]["documents"])
    assert res["summary"]["may_require_review"] == 0  # no linking document uses a removed word
    assert t < LIMIT_S


def test_a08_bounded_inputs(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    base = rev(c, D)
    # over the character bound: refused before parsing, fast
    huge = "x" * (512 * 1024 + 1)
    r, t = _timed(lambda: impact(c, D, huge, base=base))
    print("OVER_CHARS", r.status_code, round(t, 3))
    assert r.status_code == 422 and t < 1.0
    # under the character bound but over MAX_DOCUMENT_BYTES (Cyrillic = 2 bytes)
    cyr = d_proposed(body="# Цель\n\n" + ("ж" * 99 + "\n") * 3000)
    r, t = _timed(lambda: impact(c, D, cyr, base=base))
    print("OVER_BYTES", r.status_code, r.json().get("code"), round(t, 3))
    assert r.status_code == 422 and r.json()["code"] == "impact_invalid_content"
    # 5000 distinct WikiLinks
    links = " ".join(f"[[AUD-X-{i:05d}]]" for i in range(5000))
    r, t = _timed(lambda: impact(c, D, d_proposed(body="# Цель\n\n" + links + "\n"), base=base))
    print("WIKILINKS_5000", r.status_code, round(t, 2))
    res = ok(r)
    assert res["truncated"] is True and sum(1 for ch in res["changes"] if ch["kind"].startswith("link_")) == 200
    assert t < LIMIT_S
    # 24 000 lines: the coarse path
    many = "# Цель\n\n" + "\n".join(f"line {i}." for i in range(24000)) + "\n"
    r, t = _timed(lambda: impact(c, D, d_proposed(body=many), base=base))
    print("LINES_24000", r.status_code, round(t, 2), len(r.content))
    assert r.status_code == 200 and t < LIMIT_S


def test_a08_adversarial_line_diff(make_client, tmp_path):
    rng = random.Random(3)
    lines = [f"unique line {i} text" for i in range(19000)]
    docs = base_corpus()
    docs[D] = d_text(body="# Цель\n\n" + "\n".join(lines) + "\n")
    c, _ = world(make_client, tmp_path, "w", docs)
    base = rev(c, D)
    shuffled = lines[:]
    rng.shuffle(shuffled)
    r, t = _timed(lambda: impact(c, D, d_proposed(body="# Цель\n\n" + "\n".join(shuffled) + "\n"), base=base))
    print("SHUFFLED_19000", r.status_code, round(t, 2), r.json().get("truncated"))
    assert r.status_code == 200 and t < LIMIT_S


# ----------------------------------------------------------------------------------------------------------------
# A-G2-09: a snapshot switch DURING a preview
# ----------------------------------------------------------------------------------------------------------------

L1_NEW = doc("AUD-LNK-001", "# Новый текст соседа\n\nТеперь ссылка [[AUD-TGT-001]] стоит здесь, без частоты.\n")


def _gather(client, *coros_factories):
    async def run() -> list[Any]:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost", headers={"X-SKH-Client": "test"}) as ac:
            return list(await asyncio.gather(*(f(ac) for f in coros_factories)))

    return client.portal.call(run)


@pytest.mark.parametrize("attempt", range(5))
def test_a09_a_neighbour_changing_during_a_preview_is_never_mixed(make_client, tmp_path, monkeypatch, attempt):
    c, kb = world(make_client, tmp_path, "w", base_corpus())
    base = rev(c, D)
    old_l1 = raw(c, "AUD-LNK-001")
    gen_before = c.get(f"/api/documents/{D}/links").json()["generation"]
    original = impact_mod._line_diff
    started = asyncio.Event()

    def slow_diff(*args: Any) -> Any:
        c.portal.call(started.set)
        time.sleep(0.4)
        return original(*args)

    monkeypatch.setattr(impact_mod, "_line_diff", slow_diff)

    async def preview(ac: httpx.AsyncClient) -> Any:
        return await ac.post(f"/api/documents/{D}/impact", json={"base_revision": base, "proposed_content": d_proposed()})

    async def switch(ac: httpx.AsyncClient) -> Any:
        await started.wait()
        write_doc(kb, "AUD-LNK-001.md", L1_NEW)
        return await ac.get("/api/documents/AUD-LNK-001")

    res, sw = _gather(c, preview, switch)
    assert sw.status_code == 200 and sw.json()["revision"] != old_l1["revision"]
    data = ok(res)
    l1 = docs_of(data)["AUD-LNK-001"]
    # everything about AUD-LNK-001 comes from ONE revision — the one the preview started on
    assert l1["source_revision"] == l1["revision"] == old_l1["revision"]
    assert all(e["source_revision"] == old_l1["revision"] for e in l1["evidence"])
    old_body = old_l1["raw"]
    for q in l1["quotes"]:
        assert q["text"] in old_body
    for e in l1["evidence"]:
        if e["excerpt"]:
            assert e["excerpt"] in " ".join(old_body.split())
    assert data["generation"] == gen_before, (data["generation"], gen_before)
    # a new preview sees the new revision
    fresh = docs_of(ok(impact(c, D, d_proposed())))["AUD-LNK-001"]
    assert fresh["source_revision"] == sw.json()["revision"]


def test_a09_the_changed_document_moving_during_a_preview_keeps_task_states_consistent(make_client, tmp_path, monkeypatch):
    """The 409 check passed on revision r0; D moves to r1 while the preview runs. The task back-links are read
    AFTER the slow part from a NEW snapshot: their `state` must still describe the revision the preview reports."""
    c, kb = world(make_client, tmp_path, "w", base_corpus())
    base = rev(c, D)
    assert c.post("/api/projects", json={"key": "AUD", "title": "Проект аудита"}).status_code == 201
    task = c.post("/api/projects/AUD/tasks", json={"title": "Сверка цели"}).json()
    assert c.post(f"/api/tasks/{task['key']}/links", json={"document_id": D, "relation": "implements"}).status_code == 201
    calm = ok(impact(c, D, d_proposed(), base=base))
    assert [t["state"] for t in calm["visible_task_links"]] == ["current"]
    original = impact_mod._line_diff
    started = asyncio.Event()

    def slow_diff(*args: Any) -> Any:
        c.portal.call(started.set)
        time.sleep(0.4)
        return original(*args)

    monkeypatch.setattr(impact_mod, "_line_diff", slow_diff)

    async def preview(ac: httpx.AsyncClient) -> Any:
        return await ac.post(f"/api/documents/{D}/impact", json={"base_revision": base, "proposed_content": d_proposed()})

    async def switch(ac: httpx.AsyncClient) -> Any:
        await started.wait()
        write_doc(kb, f"{D}.md", d_text(extra="summary: Документ сдвинулся во время предпросмотра\n"))
        return await ac.get(f"/api/documents/{D}")

    res, sw = _gather(c, preview, switch)
    data = ok(res)
    assert data["base_revision"] == base != sw.json()["revision"]
    states = [t["state"] for t in data["visible_task_links"]]
    print("TASK_STATES_DURING_SWITCH", states, "base", base[:20], "new", sw.json()["revision"][:20])
    assert states == ["current"], (
        "the task link state was computed on a newer snapshot than the preview's base revision"
    )


# ----------------------------------------------------------------------------------------------------------------
# A-G2-08: does one preview block every other request (work on the event loop)?
# ----------------------------------------------------------------------------------------------------------------


def _loop_probe(c, request_factory) -> tuple[float, float]:
    """Run the preview and a 20 ms heartbeat on the app's event loop; return (preview_s, longest_heartbeat_gap_s).
    A gap of seconds means the loop (every other request) was blocked by the preview's synchronous work."""
    done = asyncio.Event()

    async def preview(ac: httpx.AsyncClient) -> float:
        t0 = time.perf_counter()
        try:
            r = await request_factory(ac)
        finally:
            done.set()
        assert r.status_code == 200, r.text[:200]
        return time.perf_counter() - t0

    async def heartbeat(ac: httpx.AsyncClient) -> float:
        worst, last = 0.0, time.perf_counter()
        while not done.is_set():
            await asyncio.sleep(0.02)
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
        return worst

    preview_s, gap_s = _gather(c, preview, heartbeat)
    return preview_s, gap_s


def test_a08_quote_scan_of_large_linking_documents_does_not_block_other_requests(make_client, tmp_path):
    rng = random.Random(11)
    vocab_b = [f"текст{chr(0x430 + i % 32)}{chr(0x430 + (i // 32) % 32)}ость" for i in range(4000)]
    filler = "\n".join(" ".join(rng.choice(vocab_b) for _ in range(12)) + "." for _ in range(400))
    docs = {f"AUD-SPK-{i:04d}": doc(f"AUD-SPK-{i:04d}", f"# Луч {i}\n\nСсылка на [[AUD-TGT-001]].\n\n{filler}\n")
            for i in range(300)}
    vocab_a = [f"слово{chr(0x430 + i % 32)}{chr(0x430 + (i // 32) % 32)}ние" for i in range(1500)]
    docs[D] = doc(D, "# Цель\n\n" + "\n".join(" ".join(vocab_a[j:j + 12]) + "." for j in range(0, 1500, 12)) + "\n")
    c, _ = world(make_client, tmp_path, "w", docs, entity_graph_enabled=False, relationship_discovery_enabled=False)
    base = rev(c, D)
    c.get("/api/session")
    new = doc(D, "# Цель\n\nВсё переписано коротко и иначе.\n")
    preview_s, probe_s = _loop_probe(
        c, lambda ac: ac.post(f"/api/documents/{D}/impact", json={"base_revision": base, "proposed_content": new})
    )
    print("LOOP_BLOCK big_linkers preview_s", round(preview_s, 2), "max_loop_gap_s", round(probe_s, 2))
    assert probe_s < 1.0, f"the event loop was blocked for {probe_s:.1f}s by one preview"


def test_a08_many_wikilinks_in_the_proposed_text_do_not_block_other_requests(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    base = rev(c, D)
    c.get("/api/session")
    links = " ".join(f"[[AUD-X-{i:05d}]]" for i in range(6000))  # 96 KB, far under the 512 Ki bound
    text = d_proposed(body="# Цель\n\n" + links + "\n")
    preview_s, probe_s = _loop_probe(
        c, lambda ac: ac.post(f"/api/documents/{D}/impact", json={"base_revision": base, "proposed_content": text})
    )
    print("LOOP_BLOCK wikilinks_6000 preview_s", round(preview_s, 2), "max_loop_gap_s", round(probe_s, 2))
    # the same text through the pre-G2 draft route, for attribution (parse count)
    t0 = time.perf_counter()
    d = c.post("/api/drafts", json={"document_id": D, "base_revision": base, "proposed_content": text, "reason": "Аудит"})
    print("DRAFT_ROUTE_SAME_TEXT", d.status_code, round(time.perf_counter() - t0, 2))
    assert probe_s < 1.0, f"the event loop was blocked for {probe_s:.1f}s by one preview"
