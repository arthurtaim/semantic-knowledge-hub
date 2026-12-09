"""A-G5-05..08 + flag/local honesty on the local (filesystem) backend. Synthetic AUD- documents only.
Tests assert the CORRECT behaviour (a failing test = a defect), unless named test_repro_*."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import app
from audit_fx import as_reader, doc, sqlite_dump, tree_hash
from g5_helpers import NOT_VERIFIED, dump, hist
from tests.conftest import write_doc

TREE = Path(app.__file__).resolve().parents[2]
SUP = "relations:\n  supersedes: [{t}]\n"


def _sup(target: str) -> str:
    return SUP.format(t=target)


def _events(h: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
    return {e["document"]["id"]: e for e in h["events"] if e["kind"] == kind}


# --- A-G5-06: supersedes in draft / in_review declarers is only a claim -------------------------------------------


def test_a06_unapproved_declarer_never_confirms(make_client, workspace) -> None:
    write_doc(workspace, "AUD-S6-OLD.md", doc("AUD-S6-OLD", "# Старое\n\nТекст синтетического документа аудитора для проверки истории решений.\n", status="deprecated"))
    write_doc(workspace, "AUD-S6-DR.md", doc("AUD-S6-DR", "# Черновик\n\nТекст синтетического документа аудитора для проверки истории решений.\n", status="draft", extra=_sup("AUD-S6-OLD")))
    write_doc(workspace, "AUD-S6-IR.md", doc("AUD-S6-IR", "# Ревью\n\nТекст синтетического документа аудитора для проверки истории решений.\n", status="in_review", extra=_sup("AUD-S6-OLD")))
    c = make_client()
    h = hist(c, "AUD-S6-OLD")
    by = _events(h, "superseded_by")
    assert set(by) == {"AUD-S6-DR", "AUD-S6-IR"}
    for e in by.values():
        assert e["supersedes_confirmed"] is False and e["evidence_eligible"] is False
    assert h["summary"] == {"decisions": 0, "supersedes": 0, "superseded_by": 0}
    assert any("замена не объявлена" in n for n in h["notes"])  # deprecated without a confirmed successor
    # the declarer's own view: its claim is not confirmed either
    own = hist(c, "AUD-S6-DR")
    e = _events(own, "supersedes")["AUD-S6-OLD"]
    assert e["supersedes_confirmed"] is False and e["evidence_eligible"] is False
    assert own["summary"]["supersedes"] == 0


def test_a06_approved_and_deprecated_declarers_confirm(make_client, workspace) -> None:
    write_doc(workspace, "AUD-S6B-OLD.md", doc("AUD-S6B-OLD", "# Старое\n\nТекст синтетического документа аудитора для проверки истории решений.\n", status="deprecated"))
    write_doc(workspace, "AUD-S6B-AP.md", doc("AUD-S6B-AP", "# Новое\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("AUD-S6B-OLD")))
    write_doc(workspace, "AUD-S6B-DP.md", doc("AUD-S6B-DP", "# Устаревшее\n\nТекст синтетического документа аудитора для проверки истории решений.\n", status="deprecated", extra=_sup("AUD-S6B-OLD")))
    c = make_client()
    h = hist(c, "AUD-S6B-OLD")
    by = _events(h, "superseded_by")
    assert by["AUD-S6B-AP"]["supersedes_confirmed"] is True
    assert by["AUD-S6B-DP"]["supersedes_confirmed"] is True
    assert h["summary"]["superseded_by"] == 2
    assert not any("замена не объявлена" in n for n in h["notes"])


def test_a06_related_ids_wikilink_and_similar_title_are_not_supersedes(make_client, workspace) -> None:
    write_doc(workspace, "AUD-S6C-OLD.md", doc("AUD-S6C-OLD", "# Регламент X\n\nТекст синтетического документа аудитора для проверки истории решений.\n", title="Регламент X", status="deprecated"))
    write_doc(
        workspace,
        "AUD-S6C-NEW.md",
        doc("AUD-S6C-NEW", "# Регламент X (новый)\n\nЗаменяет [[AUD-S6C-OLD]] — синтетический текст аудитора.\n", title="Регламент X",
            extra="related_ids: [AUD-S6C-OLD]\n"),
    )
    c = make_client()
    h = hist(c, "AUD-S6C-OLD")
    assert _events(h, "superseded_by") == {} and h["summary"]["superseded_by"] == 0
    assert any("замена не объявлена" in n for n in h["notes"])


# --- A-G5-07: cycles, self, missing --------------------------------------------------------------------------------


def test_a07_reciprocal_supersedes_is_not_silently_coherent(make_client, workspace) -> None:
    write_doc(workspace, "AUD-S7-A.md", doc("AUD-S7-A", "# A\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("AUD-S7-B")))
    write_doc(workspace, "AUD-S7-B.md", doc("AUD-S7-B", "# B\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("AUD-S7-A")))
    c = make_client()
    h = hist(c, "AUD-S7-A")
    sup, by = _events(h, "supersedes"), _events(h, "superseded_by")
    both_confirmed = sup.get("AUD-S7-B", {}).get("supersedes_confirmed") and by.get("AUD-S7-B", {}).get(
        "supersedes_confirmed"
    )
    print("RECIPROCAL", dump({"summary": h["summary"], "notes": h["notes"], "warnings": h["warnings"],
                              "events": [(e["kind"], e["document"]["id"], e["supersedes_confirmed"]) for e in h["events"]]}))
    # A replaces B AND B replaces A, both «confirmed»: the contradiction must at least be said
    assert not both_confirmed or (h["warnings"] or len(h["notes"]) > 0), "contradictory replacement shown as two confirmed facts"


def test_a07_self_supersedes_no_crash_no_event(make_client, workspace) -> None:
    write_doc(workspace, "AUD-S7-SELF.md", doc("AUD-S7-SELF", "# Сам\n\nТекст синтетического документа аудитора для проверки истории решений.\n", status="deprecated", extra=_sup("AUD-S7-SELF")))
    c = make_client()
    r = c.get("/api/documents/AUD-S7-SELF/decisions")
    print("SELF", r.status_code, r.text[:600])
    assert r.status_code in (200, 404), r.text
    if r.status_code == 200:
        h = r.json()
        assert h["events"] == [] and h["summary"]["superseded_by"] == 0
        assert any("замена не объявлена" in n for n in h["notes"])


def test_a07_cycle_of_three_and_missing_targets_no_crash(make_client, workspace) -> None:
    write_doc(workspace, "AUD-S7-C1.md", doc("AUD-S7-C1", "# C1\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("AUD-S7-C2")))
    write_doc(workspace, "AUD-S7-C2.md", doc("AUD-S7-C2", "# C2\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("AUD-S7-C3")))
    write_doc(workspace, "AUD-S7-C3.md", doc("AUD-S7-C3", "# C3\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("AUD-S7-C1")))
    write_doc(workspace, "AUD-S7-M.md", doc("AUD-S7-M", "# M\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra="relations:\n  supersedes: [AUD-S7-NOWHERE, AUD-S7-C1]\n"))
    c = make_client()
    for i in (1, 2, 3):
        h = hist(c, f"AUD-S7-C{i}")
        # only the direct, declared neighbours — no transitive chain, no ordering claim
        assert all(e["document"]["id"] != f"AUD-S7-C{i}" for e in h["events"])
        assert len(_events(h, "supersedes")) == 1
    h1 = hist(c, "AUD-S7-C1")
    assert set(_events(h1, "superseded_by")) == {"AUD-S7-C3", "AUD-S7-M"}
    hm = hist(c, "AUD-S7-M")
    assert set(_events(hm, "supersedes")) == {"AUD-S7-C1"}
    assert "AUD-S7-NOWHERE" not in dump(hm)


# --- A-G5-08: hidden ADR leaves no trace ----------------------------------------------------------------------------


def _world(workspace: Path, p: str, other: str, *, deprecated: bool) -> None:
    """Document {p}-DOC linked every way to `other` (an ADR that may be hidden or never exist)."""
    write_doc(
        workspace,
        f"{p}-DOC.md",
        doc(f"{p}-DOC", f"# Документ\n\nСм. решение [[{other}]] — синтетический текст аудитора.\n", status="deprecated" if deprecated else "approved",
            extra=f"related_ids: [{other}]\nrelations:\n  depends_on: [{other}]\n"),
    )
    write_doc(workspace, f"{p}-ADR2.md", doc(f"{p}-ADR2", f"# Видимое решение\n\nКасается [[{p}-DOC]] — синтетический текст аудитора.\n", typ="decision"))


def _norm(h: dict[str, Any], p: str, other: str) -> str:
    s = dump({k: v for k, v in h.items() if k not in ("generation",)})
    s = s.replace(other, "OTHER").replace(p, "P")
    return re.sub(r'"revision": "[^"]*"', '"revision": "R"', s)


def test_a08_hidden_adr_equals_never_existing(make_client, workspace) -> None:
    hid = "AUD-H8A-HADR"   # same length as the never-existing id below
    nev = "AUD-H8B-NONE"
    _world(workspace, "AUD-H8A", hid, deprecated=True)
    _world(workspace, "AUD-H8B", nev, deprecated=True)
    # the hidden ADR: a decision that supersedes AUD-H8A-DOC and links back
    write_doc(workspace, f"{hid}.md", doc(hid, "# Секретное решение\n\nЗаменяет [[AUD-H8A-DOC]] — синтетический текст аудитора.\n", typ="decision",
                                         title="СЕКРЕТНОЕ-РЕШЕНИЕ", extra=_sup("AUD-H8A-DOC")))
    c = make_client()
    ident = as_reader(c, "aud-reader", {hid})
    a = hist(c, "AUD-H8A-DOC")
    b = hist(c, "AUD-H8B-DOC")
    assert "СЕКРЕТНОЕ" not in dump(a) and hid not in dump(a)
    assert _norm(a, "AUD-H8A", hid) == _norm(b, "AUD-H8B", nev)
    # the hidden ADR itself: 404 identical to a never-existing id
    r1, r2 = c.get(f"/api/documents/{hid}/decisions"), c.get(f"/api/documents/{nev}/decisions")
    j1, j2 = r1.json(), r2.json()
    j1.pop("request_id", None), j2.pop("request_id", None)
    assert r1.status_code == r2.status_code == 404
    assert dump(j1).replace(hid, "X") == dump(j2).replace(nev, "X")
    # mid-session: grant -> the ADR shows (with its title); revoke again -> back to the never-existing answer
    ident.hidden.clear()
    granted = hist(c, "AUD-H8A-DOC")
    assert hid in dump(granted) and _events(granted, "superseded_by")[hid]["supersedes_confirmed"] is True
    ident.hidden.add(hid)
    again = hist(c, "AUD-H8A-DOC")
    assert _norm(again, "AUD-H8A", hid) == _norm(b, "AUD-H8B", nev)


# --- flag OFF / local honesty / read-only ---------------------------------------------------------------------------


def test_flag_off_is_503_everywhere_and_absent_from_session(make_client, workspace) -> None:
    c = make_client(decision_history_enabled=False)
    for did in ("SEM-ARCH-001", "AUD-NEVER-1", "../../etc"):
        r = c.get(f"/api/documents/{did}/decisions")
        assert r.status_code in (503, 404), (did, r.status_code, r.text)
        if did != "../../etc":
            assert r.status_code == 503 and r.json()["code"] == "feature_disabled", r.text
    s = c.get("/api/session").json()
    assert s["features"]["decision_history"] is False
    d = c.get("/api/documents/SEM-ARCH-001").json()
    assert not any("decision" in k or "merge_request" in k for k in d), sorted(d)


def test_local_backend_is_honest_no_mr_no_revision_date(make_client, workspace) -> None:
    write_doc(workspace, "AUD-L-1.md", doc("AUD-L-1", "# Л\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra="updated_at: 2026-10-01\n"))
    c = make_client()
    h = hist(c, "AUD-L-1")
    cur = h["current_revision"]
    assert h["source"] == "local"
    assert cur["revision_date"] is None and cur["state"] == "not_verified" and cur["note"] == NOT_VERIFIED
    assert cur["merge_request_url"] is None and cur["approved_by"] is None and cur["proposed_by"] is None


def test_read_only_and_deterministic(make_client, workspace, settings_factory) -> None:
    write_doc(workspace, "AUD-RO-1.md", doc("AUD-RO-1", "# RO\n\nТекст синтетического документа аудитора для проверки истории решений.\n", extra=_sup("SEM-ARCH-001")))
    c = make_client()
    hist(c, "AUD-RO-1")  # warm-up (index build)
    st = c.app.state.container.settings
    dbs = [st.app_state_file, st.publication_state_file]
    before = (tree_hash(workspace), [sqlite_dump(p) for p in dbs])
    first = hist(c, "AUD-RO-1")
    second = hist(c, "AUD-RO-1")
    assert first == second
    assert (tree_hash(workspace), [sqlite_dump(p) for p in dbs]) == before


# --- A-G5-05: M-6 — only the current revision is claimed (payload + frontend strings) -----------------------------


def test_a05_payload_claims_only_the_current_revision(make_client, workspace) -> None:
    c = make_client()
    h = hist(c, "SEM-ARCH-001")
    assert set(h) == {"mode", "algorithm", "document_id", "document_title", "document_status", "document_type",
                      "source", "revision", "generation", "source_stale", "current_revision", "events", "summary",
                      "notes", "warnings"}
    assert not any(k in dump(h) for k in ('"revisions"', '"commits"', '"previous_', '"merged_by"', '"history"'))


def test_a05_frontend_never_claims_an_approver_or_a_full_history() -> None:
    comp = (TREE / "frontend/src/components/DecisionHistory.tsx").read_text(encoding="utf-8")
    page = (TREE / "frontend/src/pages/DocumentPage.tsx").read_text(encoding="utf-8")
    types = (TREE / "frontend/src/api/types.ts").read_text(encoding="utf-8")
    assert re.search(r"<dt>Утвердил \(merge\)</dt>\s*<dd>неизвестно</dd>", comp)
    assert "approved_by" not in comp  # never rendered
    assert "approved_by: null;" in types
    assert "MR текущей ревизии" in comp and "MR последней прочитанной ревизии" in comp
    assert "только текущую ревизию" in page  # M-6 said on the same «История» tab
    for claim in ("Все ревизии", "все ревизии", "полная история", "Полная история", "История ревизий", "Утвердил:"):
        assert claim not in comp, claim
