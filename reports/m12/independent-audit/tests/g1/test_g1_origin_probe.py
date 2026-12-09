"""M12-G1 audit — origin probes: does the line writer's byte loss pre-date G1 (via «Изменить важность», PR #19, main)?
And: the confirmation draft is an ordinary editable draft. Synthetic only."""

from __future__ import annotations

from tests.conftest import TEST_TODAY

from test_g1_confirm import RICH


def test_importance_writer_crlf_bom_quoted_key(make_client, workspace) -> None:
    variants = {
        "crlf": RICH.replace("\n", "\r\n"),
        "bom": "﻿" + RICH,
        "quoted_key": RICH.replace("importance: t2\n", '"importance": t2\n'),
    }
    results = {}
    for name, text in variants.items():
        (workspace / "AUD-G1-RICH.md").write_bytes(text.encode())
        c = make_client()
        d = c.get("/api/documents/AUD-G1-RICH").json()
        r = c.post("/api/documents/AUD-G1-RICH/importance",
                   json={"importance": "t3", "reason": "Синтетическая смена уровня.", "base_revision": d["revision"]})
        assert r.status_code == 201, r.text
        p = r.json()["proposed_content"]
        old = '"importance": t2' if name == "quoted_key" else "importance: t2"
        results[name] = p == text.replace(old, "importance: t3")
    print("IMPORTANCE_WRITER_BYTE_EXACT", results)
    assert all(results.values()), results


def test_repro_confirmation_draft_can_be_edited_into_another_change(make_client, workspace) -> None:
    """Asserts current behaviour: the «Подтверждение актуальности» draft stays editable; its reason (→ MR title)
    still says «Подтверждение актуальности» while the diff changes the body too."""
    (workspace / "AUD-G1-RICH.md").write_bytes(RICH.encode())
    c = make_client()
    d = c.get("/api/documents/AUD-G1-RICH").json()
    r = c.post("/api/documents/AUD-G1-RICH/freshness/confirm",
               json={"base_revision": d["revision"], "policy_version": d["freshness"]["policy_version"],
                     "reason": "Перечитал документ целиком."})
    assert r.status_code == 201
    p = r.json()
    edited = p["proposed_content"].replace("Ссылка [[SEM-ARCH-001]]", "Изменённый синтетический текст [[SEM-ARCH-001]]")
    s = c.put(f"/api/drafts/{p['id']}", json={"expected_version": p["edit_version"], "proposed_content": edited})
    print("EDIT_CONFIRMATION_DRAFT", s.status_code, s.json().get("reason", "")[:60], s.json().get("additions"),
          s.json().get("deletions"))
    assert s.status_code == 200
    assert s.json()["reason"].startswith("Подтверждение актуальности") and s.json()["additions"] == 2
    assert TEST_TODAY.isoformat() in s.json()["proposed_content"]
