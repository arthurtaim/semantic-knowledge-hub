"""Origin probes for defects whose root cause is older than G2 (asserting the CORRECT behaviour: a failure = defect),
plus one recorded observation (alternating readers)."""

from __future__ import annotations

from g2_fx import D, base_corpus, d_proposed, rev, world
from tests.conftest import write_doc

DEEP = "[" * 3000 + "]" * 3000  # 6 KB, under the 16 KB front-matter bound


def test_preexisting_deep_yaml_through_the_draft_route_is_422(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    r = c.post(
        "/api/drafts",
        json={
            "document_id": D,
            "base_revision": rev(c, D),
            "proposed_content": d_proposed(extra=f"aud_nested: {DEEP}\n"),
            "reason": "Аудит",
        },
    )
    print("DRAFT_ROUTE", r.status_code, r.text[:120])
    assert r.status_code == 422, r.text[:200]


def test_preexisting_one_deep_yaml_file_does_not_break_other_documents(make_client, tmp_path):
    c, kb = world(make_client, tmp_path, "w", base_corpus())
    assert c.get(f"/api/documents/{D}").status_code == 200
    write_doc(kb, "AUD-BAD-001.md", d_proposed(extra=f"aud_nested: {DEEP}\n").replace(D, "AUD-BAD-001"))
    statuses = {
        "document": c.get(f"/api/documents/{D}").status_code,
        "list": c.get("/api/documents").status_code,
        "search": c.get("/api/search", params={"q": "цели"}).status_code,
    }
    print("SNAPSHOT_WITH_ONE_BAD_FILE", statuses)
    assert statuses == {"document": 200, "list": 200, "search": 200}


def test_context_alternating_readers_and_determinism(make_client, tmp_path):
    """Recorded, not asserted: same inputs, same reader — does the answer stay identical when ANOTHER reader (other
    visibility) previews in between? Does reader B's preview write the shared search index (pre-existing path)?"""
    from audit_fx import act_as, as_reader, sqlite_dump
    from g2_fx import impact, normalise, ok

    c, _ = world(make_client, tmp_path, "w", base_corpus())
    ident = as_reader(c, "aud-bob", {"AUD-LNK-002"})
    act_as(ident, "aud-alice")
    base = rev(c, D)
    a1 = ok(impact(c, D, d_proposed(), base=base))
    a1b = ok(impact(c, D, d_proposed(), base=base))
    search_db = tmp_path / "w" / "search.sqlite3"
    before = sqlite_dump(search_db)
    act_as(ident, "aud-bob")
    b1 = ok(impact(c, D, d_proposed(), base=base))
    after_b = sqlite_dump(search_db)
    act_as(ident, "aud-alice")
    a2 = ok(impact(c, D, d_proposed(), base=base))
    print("DETERMINISM same_reader_back_to_back", a1 == a1b, "after_other_reader", a1 == a2,
          "content_equal", normalise(a1) == normalise(a2), "generations", a1["generation"], b1["generation"],
          a2["generation"], "search_db_written_by_B_preview", before != after_b)
    act_as(ident, "aud-bob")
    pre = sqlite_dump(search_db)
    c.get(f"/api/documents/{D}")
    print("PLAIN_READ_ALSO_WRITES_INDEX", pre != sqlite_dump(search_db))
