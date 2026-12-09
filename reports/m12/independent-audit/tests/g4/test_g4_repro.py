"""M12-G4 independent audit — `test_repro_*` reproducers that ASSERT THE DEFECTIVE behaviour (they pass while the defect
exists). Run on tip (af0da2f) and on phase-g5 (f90c8e7, pre-G4) to see where a defect first appears.
Synthetic AUD-* documents only."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from audit_fx import doc
from tests.conftest import write_doc

SURROGATE_BLOCK = '```skh-table\n{"schema":"\\ud800","rows":1,"columns":1,"cells":[]}\n```\n'
BROKEN_BLOCK = ('```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,'
                '"rowspan":0,"colspan":1,"text":"x"}]}\n```\n')


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return buf.getvalue()


# --- F1: a `\ud800` escape echoed by the validator into messages -------------------------------------------------------
@pytest.mark.parametrize("flag", [False, True])
def test_repro_surrogate_echo_breaks_global_issue_list_and_document_page(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    write_doc(workspace, "AUD-G4-SUR.md", doc("AUD-G4-SUR", "# Т\n\nАбзац.\n\n" + SURROGATE_BLOCK))
    c = make_client(structured_tables_enabled=flag)
    assert c.get("/api/documents").status_code == 200  # the catalog survives
    assert c.get("/api/knowledge/issues").status_code == 500  # global list (Integrations page) — for everyone
    assert c.get("/api/documents/AUD-G4-SUR").status_code == 500  # the document itself


def test_repro_surrogate_echo_rejects_whole_m8_batch_flag_off(
    make_client: Callable[..., TestClient], workspace: Path
) -> None:
    c = make_client()  # flag OFF
    files = {"t/AUD-G4-OK.md": doc("AUD-G4-OK1", "# Т\n\nНормальный файл пакета.\n", status="draft"),
             "t/AUD-G4-SUR.md": doc("AUD-G4-SUR2", "# Т\n\nАбзац.\n\n" + SURROGATE_BLOCK, status="draft")}
    r = c.post("/api/onboarding/batches", files=[("files", ("b.zip", _zip(files), "application/zip"))],
               data={"source_kind": "zip"})
    assert r.status_code == 500  # the valid file of the same batch is lost too
    assert c.get("/api/onboarding/batches").json() == []


@pytest.mark.parametrize("flag", [False, True])
def test_repro_surrogate_echo_draft_and_check_500(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    write_doc(workspace, "AUD-G4-D.md", doc("AUD-G4-D", "# Т\n\nАбзац черновика.\n"))
    c = make_client(structured_tables_enabled=flag)
    d = c.get("/api/documents/AUD-G4-D").json()
    r = c.post("/api/drafts", json={"document_id": "AUD-G4-D", "base_revision": d["revision"],
                                    "proposed_content": d["raw"] + "\n" + SURROGATE_BLOCK, "reason": "Синтетика"})
    assert r.status_code == 500
    r = c.post("/api/authoring/check", json={"metadata": {"title": "Т"}, "body": "# Т\n\nТекст.\n\n" + SURROGATE_BLOCK,
                                             "origin": "manual"})
    assert r.status_code == 500


# --- F2: a valid-YAML import with an invalid block is refused as «invalid importance» ---------------------------------
def _valid_yaml_with_broken_block(doc_id: str) -> str:
    return doc(doc_id, "# Т\n\nСинтетический импорт.\n\n" + BROKEN_BLOCK, status="draft")


@pytest.mark.parametrize("flag", [False, True])
def test_repro_import_with_invalid_block_answers_invalid_importance(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    c = make_client(structured_tables_enabled=flag)
    r = c.post("/api/documents/import", json={"content": _valid_yaml_with_broken_block("AUD-G4-IMP"),
                                              "keep_original_metadata": True, "reason": "Синтетический импорт"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_importance"
    assert r.json()["details"] == {"field": "importance"}


@pytest.mark.parametrize("flag", [False, True])
def test_repro_m8_confirm_reports_invalid_importance_for_a_table_error(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    c = make_client(structured_tables_enabled=flag)
    files = {"t/AUD-G4-M8.md": _valid_yaml_with_broken_block("AUD-G4-M8")}
    batch = c.post("/api/onboarding/batches", files=[("files", ("b.zip", _zip(files), "application/zip"))],
                   data={"source_kind": "zip"}).json()
    item = batch["items"][0]
    plan = c.post(f"/api/onboarding/batches/{batch['batch_id']}/preview", json={"item_ids": [item["item_id"]]}).json()
    assert plan["blocked"] == []  # the planner does not stop it
    res = c.post(f"/api/onboarding/batches/{batch['batch_id']}/confirm",
                 json={"expected_revision": plan["revision"], "fingerprint": plan["fingerprint"],
                       "item_ids": [item["item_id"]], "idempotency_key": "aud-g4-repro-1"}).json()
    outcome = res["outcomes"][item["item_id"]]
    assert outcome["state"] == "draft_failed" and outcome["proposal_id"] is None
    assert "invalid_importance" in str(outcome) and "structured_table" not in str(outcome)


# --- F3: unknown / duplicate JSON keys echoed whole --------------------------------------------------------------------
def test_repro_long_key_echoed_whole_into_issue(make_client: Callable[..., TestClient], workspace: Path) -> None:
    write_doc(workspace, "AUD-G4-LK.md",
              doc("AUD-G4-LK", "# Т\n\nАбзац.\n\n```skh-table\n{\"" + "k" * 60_000 + "\":1}\n```\n"))
    c = make_client()
    msg = next(i["message"] for i in c.get("/api/knowledge/issues").json() if i["document_id"] == "AUD-G4-LK")
    assert len(msg) > 60_000


# --- F6: flag OFF — a pre-M12 code block with language skh-table blocks every edit -----------------------------------
def test_repro_legacy_skh_table_code_block_blocks_edit_flag_off(
    make_client: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "AUD-G4-LEG.md",
              doc("AUD-G4-LEG", "# Наследный\n\nТекст.\n\n```skh-table\nпример кода до M12\n```\n"))
    c = make_client()
    d = c.get("/api/documents/AUD-G4-LEG").json()
    r = c.post("/api/drafts", json={"document_id": "AUD-G4-LEG", "base_revision": d["revision"],
                                    "proposed_content": d["raw"] + "\nНовая строка.\n", "reason": "Синтетика"})
    assert r.status_code == 201 and r.json()["can_mark_ready"] is False
    assert c.post(f"/api/drafts/{r.json()['id']}/mark-ready").status_code == 422


# --- F5 (G2 × G4): impact reports a JSON key as a «removed term» --------------------------------------------------------
def test_repro_impact_reports_json_key_as_removed_term(make_client: Callable[..., TestClient], workspace: Path) -> None:
    block = ('```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[\n'
             '{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Подписьячейки"}\n]}\n```\n')
    write_doc(workspace, "AUD-G4-IA.md", doc("AUD-G4-IA", "# Источник\n\nАбзац источника.\n\n" + block))
    write_doc(workspace, "AUD-G4-IB.md", doc("AUD-G4-IB", "# Читатель\n\nСмотри [[AUD-G4-IA]]. Поле header описано.\n"))
    c = make_client()
    d = c.get("/api/documents/AUD-G4-IA").json()
    r = c.post("/api/documents/AUD-G4-IA/impact",
               json={"base_revision": d["revision"], "proposed_content": d["raw"].replace(block, "")})
    assert r.status_code == 200
    hit = next(a for a in r.json()["potentially_affected"] if a["id"] == "AUD-G4-IB")
    assert any(q["term"] == "header" for q in hit["quotes"]), hit

