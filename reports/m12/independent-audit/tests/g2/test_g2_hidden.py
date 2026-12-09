"""M12-G2 independent audit — A-G2-06 (hidden / revoked documents leave no trace) and A-G2-07 (tasks only from
projects the reader may view). Correct behaviour is asserted (a failure = a defect)."""

from __future__ import annotations

import json
import statistics
import time
from typing import Any

from audit_fx import as_reader, doc
from g2_fx import D, base_corpus, d_proposed, docs_of, impact, normalise, ok, rev, world
from tests.support.work_identity import enable_membership, team_user

H = "AUD-HID-001"

H_TEXT = doc(
    H,
    "# Скрытый документ\n\n## Связь\n\nСм. [[AUD-TGT-001#Контроль|контроль цели]] — сверка ежедневно.\n\n"
    "Отчёт строится ежедневно, оператором вручную.\n",
    extra=(
        "related_ids: [AUD-TGT-001]\n"
        "relations:\n  consumes: [AUD-TGT-001]\n"
        "entities:\n"
        "  - key: AUD-DS-ALPHA\n    kind: dataset\n    name: Альфа набор скрытый\n"
        "  - key: AUD-DS-HIDALPHA\n    kind: dataset\n    name: Альфа набор\n"
        "  - key: AUD-BE-HID\n    kind: business_entity\n    name: Скрытая сущность\n"
        "entity_relations:\n"
        "  - subject: AUD-DS-ALPHA\n    predicate: represents\n    object: AUD-BE-HID\n"
        "  - subject: Альфа набор\n    predicate: represents\n    object: AUD-BE-CLIENT\n"
    ),
    title="Секретное название скрытого документа",
)
# links only to the hidden document: a depth-2 path through it must not exist for the reader
X_TEXT = doc("AUD-VIA-001", "# Через скрытый\n\nСм. [[AUD-HID-001]] для подробностей ежедневно.\n")

PROPOSALS = {
    "plain": d_proposed(),
    "links_hidden": d_proposed(
        body=d_proposed().split("---\n\n", 1)[1] + "\nСм. также [[AUD-HID-001]] и [[AUD-HID-001#Связь]].\n"
    ),
    "entity_from_hidden": d_proposed(
        entities=(
            "entities:\n  - key: AUD-INT-AUD\n    kind: integration\n    name: Интеграция аудита\n"
            "entity_relations:\n  - subject: AUD-INT-AUD\n    predicate: reads_from\n    object: AUD-DS-HIDALPHA\n"
        )
    ),
    "keeps_entity": d_proposed(
        entities="entities:\n  - key: AUD-DS-ALPHA\n    kind: dataset\n    name: Альфа набор\n"
    ),
}


def _world_a(make_client, tmp_path, hidden: set[str]):
    c, kb = world(make_client, tmp_path, "a", {**base_corpus(), H: H_TEXT, "AUD-VIA-001": X_TEXT})
    ident = as_reader(c, "aud-reader", hidden)
    return c, kb, ident


def _world_b(make_client, tmp_path):
    c, kb = world(make_client, tmp_path, "b", {**base_corpus(), "AUD-VIA-001": X_TEXT})
    as_reader(c, "aud-reader", set())
    return c, kb


def test_a06_a_hidden_document_is_byte_identical_to_a_never_existing_one(make_client, tmp_path):
    a, _, ident = _world_a(make_client, tmp_path, set())
    b, _ = _world_b(make_client, tmp_path)
    # sanity: while visible, H really is in the preview (so the comparison below is meaningful)
    visible = ok(impact(a, D, PROPOSALS["plain"], depth=2))
    assert H in docs_of(visible) and docs_of(visible)[H]["label"] == "may_require_review"
    assert "AUD-VIA-001" in docs_of(visible, depth=2)
    ident.hidden.add(H)  # revoke mid-test
    for name, text in PROPOSALS.items():
        for depth in (1, 2):
            ra = ok(impact(a, D, text, depth=depth))
            rb = ok(impact(b, D, text, depth=depth))
            assert normalise(ra) == normalise(rb), (name, depth)
            dump = json.dumps(ra, ensure_ascii=False)
            assert "Секретное название" not in dump and "скрытый" not in dump.lower().replace("скрытый документ", "")
            assert "AUD-DS-HIDALPHA" not in json.dumps(ra["potentially_affected"], ensure_ascii=False)
            assert "AUD-BE-HID" not in dump
            assert ra["snapshot_fingerprint"] != visible["snapshot_fingerprint"]


def test_a06_hidden_changed_document_and_drafts_read_like_missing(make_client, tmp_path):
    a, _, ident = _world_a(make_client, tmp_path, {H})
    b, _ = _world_b(make_client, tmp_path)

    def norm(r: Any) -> tuple[int, dict[str, Any]]:
        return r.status_code, {k: v for k, v in r.json().items() if k != "request_id"}

    body = {"base_revision": "sha256:0000000000000000", "proposed_content": H_TEXT}
    for depth in (1, 2):
        ha = a.post(f"/api/documents/{H}/impact", json={**body, "depth": depth})
        hb = b.post(f"/api/documents/{H}/impact", json={**body, "depth": depth})
        assert norm(ha) == norm(hb) and ha.status_code == 404
        assert ha.headers.get("content-length") == hb.headers.get("content-length")
    # the right base revision of the hidden document does not help either
    ident.hidden.clear()
    real = rev(a, H)
    ident.hidden.add(H)
    ha = a.post(f"/api/documents/{H}/impact", json={"base_revision": real, "proposed_content": H_TEXT})
    hb = b.post(f"/api/documents/{H}/impact", json={"base_revision": real, "proposed_content": H_TEXT})
    assert norm(ha) == norm(hb)
    # a case variant of the id
    ha = a.post(f"/api/documents/{H.lower()}/impact", json=body)
    hb = b.post(f"/api/documents/{H.lower()}/impact", json=body)
    assert norm(ha) == norm(hb)
    # timing (recorded, not asserted: the harness filter itself costs time in world A)
    ta, tb = [], []
    for _ in range(15):
        t0 = time.perf_counter()
        a.post(f"/api/documents/{H}/impact", json=body)
        ta.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        b.post(f"/api/documents/{H}/impact", json=body)
        tb.append(time.perf_counter() - t0)
    print("TIMING_404_hidden_vs_missing_ms", round(statistics.median(ta) * 1000, 2), round(statistics.median(tb) * 1000, 2))


def test_a06_create_proposal_for_an_id_taken_by_a_hidden_document_is_not_an_oracle(make_client, tmp_path):
    a, _, ident = _world_a(make_client, tmp_path, {H})
    b, _ = _world_b(make_client, tmp_path)
    payload = {
        "template_id": "architecture",
        "metadata": {"id": H, "title": "Новый документ аудита", "owner": "aud-team", "status": "draft"},
        "body": "# Новый документ\n\nСсылается на [[AUD-TGT-001]] как на цель аудита.\n",
        "reason": "Аудит",
    }
    ca = a.post("/api/authoring/drafts", json=payload)
    cb = b.post("/api/authoring/drafts", json=payload)
    print("CREATE_DRAFT_HIDDEN_ID", ca.status_code, cb.status_code, ca.text[:160])
    if ca.status_code == cb.status_code == 201:
        ia = a.get(f"/api/drafts/{ca.json()['id']}/impact?depth=2")
        ib = b.get(f"/api/drafts/{cb.json()['id']}/impact?depth=2")
        assert ia.status_code == ib.status_code
        if ia.status_code == 200:
            assert normalise(ia.json()) == normalise(ib.json())
        else:
            assert {k: v for k, v in ia.json().items() if k != "request_id"} == {
                k: v for k, v in ib.json().items() if k != "request_id"
            }
    else:
        assert ca.status_code == cb.status_code, (ca.text[:200], cb.text[:200])
    _ = ident


# ----------------------------------------------------------------------------------------------------------------
# A-G2-07: tasks only from projects the reader may view
# ----------------------------------------------------------------------------------------------------------------


def test_a07_tasks_only_from_projects_the_reader_may_view(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    reader = as_reader(c, "bob", set())  # the repository seam for bob (mutable hidden set)
    hidden = reader.hidden
    identity = enable_membership(c)
    identity.current = team_user("alice")
    keys = {}
    for key in ("AUDV", "AUDH"):
        assert c.post("/api/projects", json={"key": key, "title": f"Проект {key} секрет-{key}"}).status_code == 201
        task = c.post(f"/api/projects/{key}/tasks", json={"title": f"Задача-{key} по цели"}).json()
        linked = c.post(f"/api/tasks/{task['key']}/links", json={"document_id": D, "relation": "implements"})
        assert linked.status_code == 201, linked.text
        keys[key] = task["key"]
    # an unrelated task in the visible project, linked to a LINKING document (not to D)
    other = c.post("/api/projects/AUDV/tasks", json={"title": "Задача про соседа"}).json()
    assert c.post(f"/api/tasks/{other['key']}/links", json={"document_id": "AUD-LNK-001", "relation": "implements"}).status_code == 201
    from app.work import store

    visible = c.get("/api/projects/AUDV").json()
    with c.app.state.container.work.db.write() as conn:
        store.put_member(conn, visible["id"], "bob", "viewer", "alice", "2026-12-04T00:00:00+00:00")
    identity.current = team_user("bob")
    for depth in (1, 2):
        res = ok(impact(c, D, d_proposed(), depth=depth))
        assert res["tasks_state"] == "available"
        assert [t["task_key"] for t in res["visible_task_links"]] == [keys["AUDV"]]
        assert res["summary"]["tasks"] == 1
        dump = json.dumps(res, ensure_ascii=False)
        assert "AUDH" not in dump and "секрет-AUDH" not in dump and "Задача про соседа" not in dump
    identity.current = team_user("carol")  # no project at all
    res = ok(impact(c, D, d_proposed()))
    assert res["visible_task_links"] == [] and res["summary"]["tasks"] == 0
    # bob loses D: the preview is a 404 like a missing document — no task count anywhere
    identity.current = team_user("bob")
    hidden.add(D)
    r = impact(c, D, d_proposed(), base="sha256:0000000000000000")
    assert r.status_code == 404 and "AUDV" not in r.text
