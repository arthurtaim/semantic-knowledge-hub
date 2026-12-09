"""M12-G4 independent audit — byte retention through drafts / single-line YAML edits / M8 import / GitLab test double,
validation of invalid blocks with the flag OFF, fence-detection edge cases (A-G4-03, A-G4-13, A-CROSS-07, extras).
Synthetic AUD-* documents only; in-process; GitLab is the in-process TEST DOUBLE."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit_fx import tree_hash
from tests.conftest import write_doc
from tests.support.gitlab_env import BASE_URL, GITLAB_SETTINGS, Env, patch_gitlab_transport
from tests.support.gitlab_mock import GitLabMock, MockState

TARGET = "SEM-ARCH-001"  # a core synthetic document present in both the local workspace and the GitLab double

# An odd but valid GFM table (no outer pipes on one row, escaped pipe, trailing spaces, alignment, WikiLink in a cell)
GFM = (
    "| Поле | Ссылка  |   Описание |\n"
    "|:-----|:------:|-----------:|\n"
    "| a \\| b | [[" + TARGET + "]] | текст   |\n"
    "c | [[" + TARGET + "|подпись]] | конец\n"
)
# A valid, NON-canonical skh-table block (spaces, key order, ~~~~ fence with an extra info word)
NONCANON = (
    "~~~~skh-table заметка\n"
    '{ "cells": [ {"text":"Ячейкаодин","colspan":1,"rowspan":1,"c":0,"r":0,"id":"x1"},\n'
    '   {"id":"x2","r":0,"c":1,"rowspan":1,"colspan":1,"text":"Ячейкадва", "align":"right"} ],\n'
    '  "rows": 1, "columns": 2, "schema": "skh-table/1" }\n'
    "~~~~\n"
)


def aud_doc(doc_id: str, *, body_extra: str = "", status: str = "approved", yaml_extra: str = "") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: {status}\nowner: aud-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-02\nsynthetic: true\nx_custom_key: оставить как есть   \n"
        f"{yaml_extra}---\n\n# Документ {doc_id}\n\nСинтетический абзац для проверки байтов.\n\n"
        f"## Таблицы\n\n{GFM}\n{NONCANON}\nПосле таблиц.   \n{body_extra}"
    )


def body_of(raw: str) -> str:
    return raw.split("\n---\n", 1)[1]


def _draft(c: TestClient, doc_id: str, content: str) -> dict[str, Any]:
    d = c.get(f"/api/documents/{doc_id}").json()
    r = c.post(
        "/api/drafts",
        json={"document_id": doc_id, "base_revision": d["revision"], "proposed_content": content,
              "reason": "Синтетическая правка аудита"},
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


# --- A-G4-03 / A-CROSS-07: single-line YAML edits and drafts keep every other byte -----------------------------------
@pytest.mark.parametrize("flag", [False, True])
def test_importance_and_freshness_edits_keep_body_bytes(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    raw = aud_doc("AUD-G4-B1")
    write_doc(workspace, "AUD-G4-B1.md", raw)
    c = make_client(structured_tables_enabled=flag)
    d = c.get("/api/documents/AUD-G4-B1").json()
    assert d["raw"] == raw
    r = c.post("/api/documents/AUD-G4-B1/importance",
               json={"importance": "t2", "reason": "Синтетическая важность", "base_revision": d["revision"]})
    assert r.status_code == 201, r.text
    proposed = c.get(f"/api/drafts/{r.json()['id']}").json()["proposed_content"]
    assert body_of(proposed) == body_of(raw)
    assert "x_custom_key: оставить как есть   \n" in proposed and "importance: t2" in proposed
    assert [ln for ln in proposed.splitlines() if not ln.startswith("importance:")] == raw.splitlines()
    fr = c.get("/api/documents/AUD-G4-B1/freshness").json()
    r = c.post("/api/documents/AUD-G4-B1/freshness/confirm",
               json={"base_revision": d["revision"], "policy_version": fr["freshness"]["policy_version"],
                     "reason": "Синтетическое подтверждение"})
    assert r.status_code == 201, r.text
    proposed = c.get(f"/api/drafts/{r.json()['id']}").json()["proposed_content"]
    assert body_of(proposed) == body_of(raw)
    # a manual draft is stored exactly as typed and the WikiLinks in the GFM table stay edges/backlinks
    content = raw + "\nДобавленный абзац.\n"
    created = _draft(c, "AUD-G4-B1", content)
    assert c.get(f"/api/drafts/{created['id']}").json()["proposed_content"] == content
    assert created["validation"] == [] or all(i["severity"] != "error" for i in created["validation"])
    links = c.get(f"/api/documents/{TARGET}/links").json()
    assert "AUD-G4-B1" in str(links), links


# --- validation with the flag OFF (question of the lead) -------------------------------------------------------------
LEGACY = (
    "---\nid: AUD-G4-LEG\ntitle: Наследный документ\ntype: process\nstatus: approved\nowner: aud-team\n"
    "tags: [demo]\nreviewed_at: 2026-11-02\nsynthetic: true\n---\n\n# Наследный\n\nТекст наследного документа.\n\n"
    "```skh-table\nэто был просто пример кода с языком skh-table до M12\n```\n"
)


def test_repro_flag_off_legacy_skh_table_code_block_blocks_any_edit(
    make_client: Callable[..., TestClient], workspace: Path
) -> None:
    """Observed behaviour (test_repro_*): a pre-M12 document that merely has a code block with language `skh-table`
    loads (tolerated) but ANY edit of it — even an unrelated one — cannot be marked ready, with the flag OFF."""
    write_doc(workspace, "AUD-G4-LEG.md", LEGACY)
    c = make_client()  # flag OFF
    d = c.get("/api/documents/AUD-G4-LEG")
    assert d.status_code == 200
    created = _draft(c, "AUD-G4-LEG", d.json()["raw"] + "\nНовая строка, не про таблицу.\n")
    codes = [i["code"] for i in created["validation"] if i["severity"] == "error"]
    assert codes == ["structured_table_invalid"], created["validation"]
    assert created["can_mark_ready"] is False
    r = c.post(f"/api/drafts/{created['id']}/mark-ready")
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"
    # importance single-line edit (YAML only) is blocked the same way
    r = c.post("/api/documents/AUD-G4-LEG/importance",
               json={"importance": "t3", "reason": "Синтетическая важность", "base_revision": d.json()["revision"]})
    assert r.status_code == 201
    assert c.post(f"/api/drafts/{r.json()['id']}/mark-ready").status_code == 422


# --- fences inside fences -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "body", "expect_error"),
    [
        ("quad", "````md\n```skh-table\nне json\n```\n````\n", False),
        ("tilde_outer", "~~~\n```skh-table\nне json\n```\n~~~\n", False),
        ("indented4", "    ```skh-table\n    не json\n    ```\n", False),
        ("tilde_skh", "~~~skh-table\nне json\n~~~\n", True),
        ("blockquote", "> ```skh-table\n> не json\n> ```\n", True),
        ("list_item", "- ```skh-table\n  не json\n  ```\n", True),
        ("inline_code", "Текст `skh-table` и ``` ```skh-table ``` внутри строки.\n", False),
        ("upper", "```SKH-TABLE\nне json\n```\n", False),
        ("html_comment", "<!--\n```skh-table\nне json\n```\n-->\n", True),
    ],
)
def test_nested_fence_detection(
    make_client: Callable[..., TestClient], workspace: Path, name: str, body: str, expect_error: bool
) -> None:
    """Records how the server classifies `skh-table` fences in nested contexts (html=False: an HTML comment is text,
    so a fence inside it is still a fence — documented CommonMark behaviour)."""
    doc_id = f"AUD-G4-N-{name.upper().replace('_', '-')}"
    write_doc(workspace, f"{doc_id}.md",
              f"---\nid: {doc_id}\ntitle: Вложенный {name}\ntype: process\nstatus: approved\nowner: aud-team\n"
              f"tags: [demo]\nreviewed_at: 2026-11-02\nsynthetic: true\n---\n\n# Вложенный\n\nАбзац текста.\n\n{body}")
    c = make_client()
    assert c.get(f"/api/documents/{doc_id}").status_code == 200
    issues = [i for i in c.get("/api/knowledge/issues").json() if i.get("document_id") == doc_id]
    assert any(i["code"] == "structured_table_invalid" for i in issues) is expect_error, issues


# --- A-G4-13: M8 import -----------------------------------------------------------------------------------------------
def zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def upload(c: TestClient, files: dict[str, str]) -> Any:
    return c.post("/api/onboarding/batches", files=[("files", ("batch.zip", zip_bytes(files), "application/zip"))],
                  data={"source_kind": "zip"})


BROKEN = '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":0,"colspan":1,"text":"x"}]}\n```\n'


def _m8_files() -> dict[str, str]:
    good = aud_doc("AUD-G4-M8-GOOD", status="draft")
    bad = aud_doc("AUD-G4-M8-BAD", status="draft", body_extra="\n" + BROKEN)
    noyaml = "# Без YAML\n\nСинтетический импорт без метаданных.\n\n" + GFM + "\n" + NONCANON
    return {"t/AUD-G4-M8-GOOD.md": good, "t/AUD-G4-M8-BAD.md": bad, "t/noyaml.md": noyaml}


@pytest.mark.parametrize("flag", [False, True])
def test_m8_import_keeps_blocks_and_names_invalid_block(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    c = make_client(structured_tables_enabled=flag)
    files = _m8_files()
    r = upload(c, files)
    assert r.status_code == 201, r.text
    batch = r.json()
    items = {i["path"]: i for i in batch["items"]}
    diag = {}
    for path, item in items.items():
        detail = c.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}").json()
        diag[path] = [x["code"] for x in detail["diagnostics"] if x["severity"] == "error"]
    assert "structured_table_invalid" in diag["t/AUD-G4-M8-BAD.md"], diag
    assert "structured_table_invalid" not in diag["t/AUD-G4-M8-GOOD.md"], diag
    ids = [items[p]["item_id"] for p in ("t/AUD-G4-M8-GOOD.md", "t/noyaml.md")]
    plan = c.post(f"/api/onboarding/batches/{batch['batch_id']}/preview", json={"item_ids": ids}).json()
    assert not plan["blocked"], plan["blocked"]
    res = c.post(f"/api/onboarding/batches/{batch['batch_id']}/confirm",
                 json={"expected_revision": plan["revision"], "fingerprint": plan["fingerprint"], "item_ids": ids,
                       "idempotency_key": "aud-g4-confirm-1"}).json()
    good = res["outcomes"][items["t/AUD-G4-M8-GOOD.md"]["item_id"]]
    assert good["state"] == "draft_created", good
    stored = c.get(f"/api/drafts/{good['proposal_id']}").json()["proposed_content"]
    assert GFM in stored and NONCANON in stored and "x_custom_key: оставить как есть   \n" in stored
    noy = res["outcomes"][items["t/noyaml.md"]["item_id"]]
    assert noy["state"] == "draft_created", noy
    stored = c.get(f"/api/drafts/{noy['proposal_id']}").json()["proposed_content"]
    assert GFM in stored and NONCANON in stored


@pytest.mark.parametrize("flag", [False, True])
def test_m8_confirm_of_valid_yaml_file_with_invalid_block_reports_the_table(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    """A-G4-13: a file with VALID YAML and an invalid `skh-table` block is reported per file with the TABLE problem —
    not as an invalid `importance` (the file has no `importance` at all)."""
    c = make_client(structured_tables_enabled=flag)
    batch = upload(c, _m8_files()).json()
    item = next(i for i in batch["items"] if i["path"] == "t/AUD-G4-M8-BAD.md")
    plan = c.post(f"/api/onboarding/batches/{batch['batch_id']}/preview", json={"item_ids": [item["item_id"]]}).json()
    if plan["blocked"]:
        codes = [e["code"] for e in plan["blocked"][0]["errors"]]
        assert "invalid_importance" not in codes, codes
        return
    res = c.post(f"/api/onboarding/batches/{batch['batch_id']}/confirm",
                 json={"expected_revision": plan["revision"], "fingerprint": plan["fingerprint"],
                       "item_ids": [item["item_id"]], "idempotency_key": "aud-g4-confirm-2"}).json()
    outcome = res["outcomes"][item["item_id"]]
    assert "importance" not in str(outcome).lower(), outcome


@pytest.mark.parametrize("flag", [False, True])
def test_import_keep_original_metadata_with_invalid_block_reports_the_table(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    """POST /api/documents/import (keep_original_metadata): the refusal names the table, not `importance`."""
    c = make_client(structured_tables_enabled=flag)
    content = aud_doc("AUD-G4-IMP-BAD", status="draft", body_extra="\n" + BROKEN)
    prev = c.post("/api/documents/import/preview", json={"content": content}).json()
    assert any(i["code"] == "structured_table_invalid" for i in prev["issues"]), prev["issues"]
    r = c.post("/api/documents/import",
               json={"content": content, "keep_original_metadata": True, "reason": "Синтетический импорт"})
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["code"] != "invalid_importance", body


@pytest.mark.parametrize("flag", [False, True])
def test_m8_upload_with_surrogate_echo_block_is_not_a_500(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    c = make_client(structured_tables_enabled=flag)
    block = '```skh-table\n{"schema":"\\ud800","rows":1,"columns":1,"cells":[]}\n```\n'
    r = upload(c, {"t/AUD-G4-SUR.md": aud_doc("AUD-G4-SUR", status="draft", body_extra="\n" + block)})
    assert r.status_code == 201, (r.status_code, r.text[:300])


@pytest.mark.parametrize("flag", [False, True])
def test_draft_with_surrogate_echo_block_is_not_a_500(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    write_doc(workspace, "AUD-G4-B2.md", aud_doc("AUD-G4-B2"))
    c = make_client(structured_tables_enabled=flag)
    block = '```skh-table\n{"schema":"\\ud800","rows":1,"columns":1,"cells":[]}\n```\n'
    d = c.get("/api/documents/AUD-G4-B2").json()
    r = c.post("/api/drafts", json={"document_id": "AUD-G4-B2", "base_revision": d["revision"],
                                    "proposed_content": d["raw"] + "\n" + block, "reason": "Синтетика аудита"})
    assert r.status_code in (201, 422), (r.status_code, r.text[:300])
    r = c.post("/api/authoring/check", json={"metadata": {"title": "Синтетика"}, "body": "# T\n\nТекст.\n\n" + block,
                                             "origin": "manual"})
    assert r.status_code in (200, 422), (r.status_code, r.text[:300])


# --- GitLab test double: the same as local -----------------------------------------------------------------------------
@pytest.fixture
def gl(client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    mock = GitLabMock(MockState(base_url=BASE_URL))
    patch_gitlab_transport(monkeypatch, mock)
    mtc = TestClient(mock, base_url=BASE_URL)
    r = mtc.post("/__mock__/commit", json={"branch": "main", "path": "docs/AUD-G4-GL.md",
                                           "content": aud_doc("AUD-G4-GL"), "message": "aud seed"})
    assert r.status_code == 200, r.text
    r = mtc.post("/__mock__/commit", json={"branch": "main", "path": "docs/AUD-G4-GLLEG.md",
                                           "content": LEGACY.replace("AUD-G4-LEG", "AUD-G4-GLLEG"),
                                           "message": "aud seed 2"})
    assert r.status_code == 200, r.text
    client = client_factory(**GITLAB_SETTINGS, structured_tables_enabled=True)
    yield Env(client, mock)
    assert mock.state.protected_write_attempts == 0


def test_gitlab_importance_edit_round_trip_keeps_bytes(gl: Env) -> None:
    raw = aud_doc("AUD-G4-GL")
    d = gl.doc("AUD-G4-GL")
    assert d["raw"] == raw
    r = gl.client.post("/api/documents/AUD-G4-GL/importance",
                       json={"importance": "t1", "reason": "Синтетическая важность", "base_revision": d["revision"]})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    proposed = gl.detail(pid)["proposed_content"]
    gl.ready(pid)
    sub = gl.submit(pid)
    assert sub.status_code == 200, sub.text
    branch = sub.json()["branch_name"]
    on_branch = gl.state.commits[gl.state.branches[branch]].files["docs/AUD-G4-GL.md"]
    assert on_branch == proposed and body_of(on_branch) == body_of(raw)
    iid = int(sub.json()["merge_request"]["iid"])
    assert TestClient(gl.mock, base_url=BASE_URL).post(f"/__mock__/merge-requests/{iid}/merge").status_code == 200
    gl.client.post(f"/api/drafts/{pid}/refresh-status")
    after = gl.doc("AUD-G4-GL")
    assert after["raw"] == proposed and body_of(after["raw"]) == body_of(raw)
    assert "<td" in after["content_html"] and "Ячейкаодин" in after["content_html"]
    links = gl.client.get(f"/api/documents/{TARGET}/links").json()
    assert "AUD-G4-GL" in str(links)


def test_gitlab_invalid_block_blocks_mark_ready_like_local(gl: Env) -> None:
    d = gl.doc("AUD-G4-GLLEG")
    r = gl.client.post("/api/drafts", json={"document_id": "AUD-G4-GLLEG", "base_revision": d["revision"],
                                            "proposed_content": d["raw"] + "\nСтрока.\n", "reason": "Синтетика аудита"})
    assert r.status_code == 201
    assert r.json()["can_mark_ready"] is False
    assert gl.client.post(f"/api/drafts/{r.json()['id']}/mark-ready").status_code == 422


# --- impact (G2) × G4: JSON keys are not «removed terms» ----------------------------------------------------------------
def test_impact_removed_terms_do_not_include_json_keys(make_client: Callable[..., TestClient], workspace: Path) -> None:
    block = ('```skh-table\n{"schema":"skh-table/1","rows":1,"columns":2,"cells":[\n'
             '{"id":"a","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Подписьячейки",'
             '"merged_from":[{"id":"o1","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Подписьячейки"},'
             '{"id":"o2","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":""}]}\n]}\n```\n')
    write_doc(workspace, "AUD-G4-IA.md",
              "---\nid: AUD-G4-IA\ntitle: Источник\ntype: process\nstatus: approved\nowner: aud-team\ntags: [demo]\n"
              "reviewed_at: 2026-11-02\nsynthetic: true\n---\n\n# Источник\n\nАбзац источника.\n\n" + block)
    write_doc(workspace, "AUD-G4-IB.md",
              "---\nid: AUD-G4-IB\ntitle: Читатель\ntype: process\nstatus: approved\nowner: aud-team\ntags: [demo]\n"
              "reviewed_at: 2026-11-02\nsynthetic: true\n---\n\n# Читатель\n\nСмотри [[AUD-G4-IA]]. "
              "Поле header и merged_from и rowspan и colspan описаны в schema этой команды.\n")
    c = make_client()
    d = c.get("/api/documents/AUD-G4-IA").json()
    r = c.post("/api/documents/AUD-G4-IA/impact",
               json={"base_revision": d["revision"], "proposed_content": d["raw"].replace(block, "")})
    assert r.status_code == 200, r.text
    text = str(r.json())
    for key in ("merged_from", "rowspan", "colspan", "header", "schema"):
        assert f"'term': '{key}'" not in text, (key, [x for x in r.json().get("affected", [])][:2])


@pytest.mark.parametrize("flag", [False, True])
def test_apply_template_preview_keeps_tables(make_client: Callable[..., TestClient], workspace: Path, flag: bool) -> None:
    """A-G4-03 / A-CROSS-07: applying a template (preview) moves sections around but keeps the GFM table and the
    `skh-table` block byte for byte."""
    write_doc(workspace, "AUD-G4-TA.md", aud_doc("AUD-G4-TA"))
    c = make_client(structured_tables_enabled=flag)
    templates = [t["id"] for t in c.get("/api/authoring/templates").json()]
    checked = 0
    for tid in templates[:6]:
        r = c.post("/api/documents/AUD-G4-TA/apply-template/preview", json={"template_id": tid})
        if r.status_code != 200:
            continue
        body = r.json()
        content = body["content_after"]
        assert content, list(body)
        assert GFM in content and NONCANON in content, (tid, content[:400])
        checked += 1
    assert checked >= 1, templates
