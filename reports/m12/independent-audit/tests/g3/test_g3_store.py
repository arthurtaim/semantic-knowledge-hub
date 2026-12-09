"""G3 audit — stored reviews, human decisions, revocation, isolation, no writes, G2↔G3 consistency
(A-G3-09, A-G3-10, A-G3-12, A-CROSS-02). Tests assert the CORRECT behaviour unless named test_repro_*."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from audit_fx import act_as, as_reader, doc, sqlite_dump, tree_hash
from g3_fx import decide, install_spy, of, propose, q, reply, review, review_draft, revision, run_doc
from tests.conftest import PROJECT_ROOT, write_doc

M12 = PROJECT_ROOT / "fixtures" / "m12_governance"


def _fixture(ws: Path) -> None:
    write_doc(ws, "AUD-P-1.md", doc("AUD-P-1", "# П\n\nPMARK: набор DATASET-AUD обновляется ежедневно.\n", title="PARTNERTTL секрет"))
    write_doc(ws, "AUD-NEG-1.md", doc("AUD-NEG-1", "# Н\n\nНабор DATASET-NEG не обновляется ежемесячно.\n", title="NEGTITLE"))
    write_doc(ws, "AUD-DEP-1.md", doc("AUD-DEP-1", "# Д\n\nСтарое описание порядка работы.\n", status="deprecated", title="DEPTITLE"))
    write_doc(
        ws,
        "AUD-SUCC-1.md",
        doc("AUD-SUCC-1", "# Преемник\n\nНовое описание порядка работы.\n", title="SUCCTITLE", extra="relations:\n  supersedes: [AUD-DEP-1]\n"),
    )
    write_doc(ws, "AUD-ML-1.md", doc("AUD-ML-1", "# Контекст\n\nКонтекстная фраза MLMARK для модели.\n", title="MLTITLE"))
    write_doc(
        ws,
        "AUD-S-1.md",
        doc(
            "AUD-S-1",
            "# С\n\nНабор DATASET-AUD обновляется еженедельно.\n\nНабор DATASET-NEG обновляется ежедневно.\n\n"
            "Ссылка [[AUD-DEP-1]] и [[AUD-NOPE-1]].\n\nНеясный термин ЗОНТИК в этом документе.\n",
            extra="related_ids: [AUD-P-1, AUD-NEG-1, AUD-ML-1]\n",
        ),
    )


SPY_REPLY = reply(
    {"category": "unclear_definition", "statement": "Термин ЗОНТИК не определён", "quotes": [q("AUD-S-1", "Неясный термин ЗОНТИК")]},
    {"category": "unclear_definition", "statement": "выдумка", "quotes": [q("AUD-S-1", "этого текста нет нигде вообще")]},
)


def _ids_in(result: dict) -> str:
    return str({k: v for k, v in result.items() if k not in ("review_id",)})


# --- A-G3-09: revocation after a run -----------------------------------------------------------------------------------


def test_a_g3_09_revoked_sources_disappear_from_findings_counts_notes_and_decisions(make_client, workspace):
    _fixture(workspace)
    c = make_client(quality_review_model_enabled=True)
    ident = as_reader(c, "aud-u1", set())
    install_spy(c, SPY_REPLY)
    res = review(c, "AUD-S-1", mode="ai")
    cats = {f["category"] for f in res["findings"]}
    assert {"possible_contradiction", "stale_evidence", "unclear_definition", "broken_reference"} <= cats, cats
    assert res["model_rejected"] == {"quote_not_found": 1}
    assert res["model_context"] == ["AUD-ML-1", "AUD-NEG-1", "AUD-P-1"], res["model_context"]
    assert any("отрицание" in n for n in res["notes"])
    by_cat = {f["category"]: f for f in res["findings"]}

    def latest() -> dict:
        r = c.get("/api/documents/AUD-S-1/quality-review")
        assert r.status_code == 200, r.text
        return r.json()["latest"]

    # 1) the frequency partner
    ident.hidden.add("AUD-P-1")
    lt = latest()
    s = _ids_in(lt)
    assert "AUD-P-1" not in s and "PARTNERTTL" not in s and "PMARK" not in s
    # the rule contradiction AND the model finding (the model read AUD-P-1) are withdrawn, counts recomputed
    assert lt["summary"]["total"] == len(lt["findings"]) == len(res["findings"]) - 2
    assert not [f for f in lt["findings"] if f["origin"] == "ai"] and lt["model_rejected"] == {}
    assert lt["model_context"] == ["AUD-ML-1", "AUD-NEG-1"]
    d = decide(c, res["review_id"], by_cat["possible_contradiction"]["id"], "confirmed")
    assert d.status_code == 404 and d.json()["code"] == "finding_not_found"
    # 2) the successor named in a stale_evidence finding
    ident.hidden.add("AUD-SUCC-1")
    lt = latest()
    assert "SUCCTITLE" not in _ids_in(lt) and "AUD-SUCC-1" not in _ids_in(lt)
    assert not of(lt, "stale_evidence")
    # 3) the negated partner behind the counted note
    ident.hidden.add("AUD-NEG-1")
    lt = latest()
    assert not any("отрицание" in n for n in lt["notes"]) and "AUD-NEG-1" not in _ids_in(lt)
    # 4) the document the model read
    ident.hidden.add("AUD-ML-1")
    lt = latest()
    assert lt["model_context"] == [] and lt["model_rejected"] == {}
    assert "MLTITLE" not in _ids_in(lt) and "AUD-ML-1" not in _ids_in(lt)
    # repeated calls are stable; a decision answer is filtered the same way
    assert latest() == lt
    left = lt["findings"][0]
    d = decide(c, res["review_id"], left["id"], "needs_clarification")
    assert d.status_code == 200
    s = _ids_in(d.json())
    for hidden in ("AUD-P-1", "AUD-SUCC-1", "AUD-NEG-1", "AUD-ML-1", "PARTNERTTL", "SUCCTITLE", "MLTITLE"):
        assert hidden not in s, hidden
    assert d.json()["summary"]["total"] == len(lt["findings"]) and d.json()["summary"]["decided"] == 1
    # restoring access restores the stored findings (nothing was destroyed)
    ident.hidden.clear()
    assert len(latest()["findings"]) == len(res["findings"])


def test_a_g3_09_reviewed_document_hidden_after_run(make_client, workspace):
    _fixture(workspace)
    c = make_client()
    ident = as_reader(c, "aud-u1", set())
    res = review(c, "AUD-S-1")
    ident.hidden.add("AUD-S-1")
    assert c.get("/api/documents/AUD-S-1/quality-review").status_code == 404
    d = decide(c, res["review_id"], res["findings"][0]["id"], "confirmed")
    assert d.status_code == 404  # (the message echoes only the caller's own target id)


# --- A-G3-10: stale runs, cross-run and cross-user ---------------------------------------------------------------------


def test_a_g3_10_cross_user_and_cross_run_isolation(make_client, workspace):
    _fixture(workspace)
    c = make_client()
    ident = as_reader(c, "aud-a", set())
    r_doc = review(c, "AUD-S-1", scope="document")  # no contradiction in this run
    r1 = review(c, "AUD-S-1")
    r2 = review(c, "AUD-S-1")
    pc = of(r1, "possible_contradiction")[0]
    assert pc["id"] in {f["id"] for f in r2["findings"]}  # deterministic finding ids across runs
    assert pc["id"] not in {f["id"] for f in r_doc["findings"]}
    # a finding id of another run
    d = decide(c, r_doc["review_id"], pc["id"], "confirmed")
    assert d.status_code == 404 and d.json()["code"] == "finding_not_found"
    # decide in run 1 → run 2 untouched
    assert decide(c, r1["review_id"], pc["id"], "rejected").status_code == 200
    latest = c.get("/api/documents/AUD-S-1/quality-review").json()["latest"]
    assert latest["review_id"] == r2["review_id"]
    assert [f for f in latest["findings"] if f["id"] == pc["id"]][0]["status"] == "pending_human_review"
    # user B: never sees nor decides A's run
    act_as(ident, "aud-b")
    assert c.get("/api/documents/AUD-S-1/quality-review").json()["latest"] is None
    for rid in (r1["review_id"], r2["review_id"]):
        d = decide(c, rid, pc["id"], "confirmed")
        assert d.status_code == 404 and d.json()["code"] == "quality_review_not_found"
    rb = review(c, "AUD-S-1")
    act_as(ident, "aud-a")
    d = decide(c, rb["review_id"], pc["id"], "confirmed")
    assert d.status_code == 404 and d.json()["code"] == "quality_review_not_found"
    # A's decisions are A's
    con = sqlite3.connect(Path(c.app.state.container.settings.app_state_file))
    rows = con.execute("SELECT review_id, actor FROM quality_finding_decisions").fetchall()
    con.close()
    assert rows == [(r1["review_id"], "aud-a")]


def test_a_g3_10_stale_document_run_and_decision_409(make_client, workspace):
    _fixture(workspace)
    c = make_client()
    res = review(c, "AUD-S-1")
    old = res["reviewed_revision"]
    p = workspace / "AUD-S-1.md"
    p.write_text(p.read_text() + "\nДобавлено после проверки.\n")
    assert revision(c, "AUD-S-1") != old
    assert c.get("/api/documents/AUD-S-1/quality-review").json()["latest"]["stale"] is True
    d = decide(c, res["review_id"], res["findings"][0]["id"], "confirmed")
    assert d.status_code == 409 and d.json()["code"] == "quality_review_stale"
    r = run_doc(c, "AUD-S-1", base_revision=old)
    assert r.status_code == 409 and r.json()["code"] == "quality_review_stale_revision"
    r = c.post("/api/documents/AUD-S-1/quality-review", json={"mode": "rules"})  # no base_revision
    assert r.status_code == 409
    con = sqlite3.connect(Path(c.app.state.container.settings.app_state_file))
    assert con.execute("SELECT count(*) FROM quality_finding_decisions").fetchone()[0] == 0
    con.close()


def test_a_g3_10_stale_draft_decision_409(make_client, workspace):
    _fixture(workspace)
    c = make_client()
    raw = c.get("/api/documents/AUD-S-1").json()["raw"]
    draft = propose(c, "AUD-S-1", raw + "\nПравка.\n")
    res = review_draft(c, draft)
    detail = c.get(f"/api/drafts/{draft}").json()
    e = c.put(
        f"/api/drafts/{draft}",
        json={"proposed_content": raw + "\nДругая правка.\n", "reason": detail["reason"], "expected_version": detail["edit_version"]},
    )
    assert e.status_code == 200, e.text
    d = decide(c, res["review_id"], res["findings"][0]["id"], "confirmed")
    assert d.status_code == 409 and d.json()["code"] == "quality_review_stale"


def test_a_g3_10_decision_payload_validation(make_client, workspace):
    _fixture(workspace)
    c = make_client()
    res = review(c, "AUD-S-1")
    fid = res["findings"][0]["id"]
    for body in ({"decision": "approved"}, {"decision": "confirmed", "apply": True}, {}, {"decision": None}):
        r = c.post(f"/api/quality-reviews/{res['review_id']}/findings/{fid}/decision", json=body)
        assert r.status_code == 422, (body, r.status_code)
    for body in ({"base_revision": "x", "mode": "ai", "extra": 1}, {"base_revision": "x" * 201}, {"mode": "deep"}):
        r = c.post("/api/documents/AUD-S-1/quality-review", json=body)
        assert r.status_code == 422, (body, r.status_code)


# --- A-G3-12: decisions write nothing (GitLab test double) -------------------------------------------------------------


def _app_state_without_quality(db: Path) -> list[str]:
    con = sqlite3.connect(db)
    try:
        return [line for line in con.iterdump() if "quality_" not in line]
    finally:
        con.close()


def test_a_g3_12_reviews_and_decisions_write_nothing_on_gitlab(gitlab):
    c = gitlab.client
    proposal = gitlab.new_proposal(marker="Новый абзац [[AUD-NOPE-1]] со ссылкой.")
    db = Path(c.app.state.container.settings.app_state_file)
    before = (
        dict(gitlab.state.branches),
        len(gitlab.state.commits),
        [dict(m) for m in gitlab.state.mrs],
        _app_state_without_quality(db),
        c.get(f"/api/drafts/{proposal['id']}").json(),
        c.get("/api/documents/SEM-ARCH-001").json(),
    )
    writes0 = [r for r in gitlab.state.requests if r[0] != "GET"]
    res_d = review_draft(c, proposal["id"])
    res_doc = review(c, "SEM-ARCH-001")
    assert res_d["findings"] and res_doc is not None
    for res in (res_d, res_doc):
        for f in res["findings"]:
            for decision in ("confirmed", "rejected", "needs_clarification"):
                r = decide(c, res["review_id"], f["id"], decision)
                assert r.status_code == 200, r.text
                assert r.json()["changes_written"] == 0 and r.json()["approved_documents_modified"] == 0
    after = (
        dict(gitlab.state.branches),
        len(gitlab.state.commits),
        [dict(m) for m in gitlab.state.mrs],
        _app_state_without_quality(db),
        c.get(f"/api/drafts/{proposal['id']}").json(),
        c.get("/api/documents/SEM-ARCH-001").json(),
    )
    assert after == before
    assert [r for r in gitlab.state.requests if r[0] != "GET"] == writes0


def test_a_g3_12_local_kb_hash_unchanged(make_client, workspace):
    _fixture(workspace)
    c = make_client(quality_review_model_enabled=True)
    install_spy(c, SPY_REPLY)
    kb = tree_hash(workspace)
    raw = c.get("/api/documents/AUD-S-1").json()["raw"]
    draft = propose(c, "AUD-S-1", raw + "\nПравка.\n")
    pd = c.get(f"/api/drafts/{draft}").json()
    for res in (review(c, "AUD-S-1", mode="ai"), review_draft(c, draft, mode="ai")):
        for f in res["findings"]:
            assert decide(c, res["review_id"], f["id"], "confirmed").status_code == 200
    assert tree_hash(workspace) == kb
    assert c.get(f"/api/drafts/{draft}").json() == pd


# --- A-CROSS-02: G2 impact and G3 use the same reader-visible revisions ------------------------------------------------


def _m12(tmp_path: Path) -> Path:
    root = tmp_path / "m12kb"
    root.mkdir()
    for p in sorted((M12 / "docs").glob("*.md")):
        shutil.copyfile(p, root / p.name)
    return root


def test_a_cross_02_g2_and_g3_agree_on_the_readers_snapshot(make_client, tmp_path):
    kb = _m12(tmp_path)
    candidate = (M12 / "proposed" / "SEM-INT-002__candidate_change.md").read_text(encoding="utf-8")
    c = make_client(local_knowledge_dir=kb, work_seed_demo=False)
    ident = as_reader(c, "aud-u1", set())
    draft = propose(c, "SEM-INT-002", candidate)
    g2 = c.get(f"/api/drafts/{draft}/impact?depth=1").json()
    g3 = review_draft(c, draft)
    pi = of(g3, "possible_impact")
    assert pi, g3["findings"]
    assert pi[0]["impact"]["snapshot_fingerprint"] == g2["snapshot_fingerprint"]
    assert pi[0]["impact"]["may_require_review"] == g2["summary"]["may_require_review"]
    # every revision G3 quotes for another document is that document's revision in the reader's snapshot, and the
    # one G2 reports for it
    g2_rev = {i["id"]: i.get("revision") for i in g2["potentially_affected"] if i.get("revision")}
    for f in g3["findings"]:
        for e in f["evidence"]:
            if e["document_id"] != "SEM-INT-002":
                assert e["revision"] == revision(c, e["document_id"])
                if e["document_id"] in g2_rev:
                    assert e["revision"] == g2_rev[e["document_id"]]
    # a reader without one of the flagged documents: both projections lose it identically
    flagged = [i for i in g2["potentially_affected"] if i["label"] == "may_require_review" and i["kind"] == "document"]
    assert flagged, g2["potentially_affected"]
    hide = flagged[0]["id"]
    ident.hidden.add(hide)
    g2h = c.get(f"/api/drafts/{draft}/impact?depth=1").json()
    g3h = review_draft(c, draft)
    pih = of(g3h, "possible_impact")
    n = g2h["summary"]["may_require_review"]
    assert (pih[0]["impact"]["may_require_review"] if pih else 0) == n
    if pih:
        assert pih[0]["impact"]["snapshot_fingerprint"] == g2h["snapshot_fingerprint"]
        assert hide not in pih[0]["sources"]
    assert hide not in str(g3h)
    # and the earlier stored review (which counted it) is withdrawn for this reader
    latest = c.get(f"/api/drafts/{draft}/quality-review").json()["latest"]
    assert latest["review_id"] == g3h["review_id"]
