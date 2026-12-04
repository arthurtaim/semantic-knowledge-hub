"""M12-G4 structured tables through the API (docs/ADR_M12_STRUCTURED_TABLES.md): the STRUCTURED_TABLES_ENABLED flag
(default OFF), the draft validator (an invalid block is a validation error, «Готово к ревью» answers 422), the bulk
import (M8) keeping the block, and the GitLab TEST DOUBLE round-trip (draft → MR → merge → sync → reopen) — in-process,
no network; passing here is not evidence about a real GitLab. Synthetic data only."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_doc, write_doc
from tests.support.gitlab_env import BASE_URL, DOC, DOC_PATH, GITLAB_SETTINGS, Env, patch_gitlab_transport
from tests.support.gitlab_mock import GitLabMock, MockState
from tests.test_onboarding import batch_of, by_path, confirm, preview

DOC_ID = "SEM-INT-ARIS-001"
BLOCK = (
    "```skh-table\n"
    '{"schema":"skh-table/1","rows":3,"columns":2,"cells":[\n'
    '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Сводка выгрузки",'
    '"merged_from":[{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Сводка"},'
    '{"id":"h2","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"выгрузки"}]},\n'
    '{"id":"a","r":1,"c":0,"rowspan":2,"colspan":1,"text":"Синтетический модуль"},\n'
    '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Частота: ежедневно"},\n'
    '{"id":"c","r":2,"c":1,"rowspan":1,"colspan":1,"text":"Ключ: `demo_key`"}\n'
    "]}\n"
    "```"
)
GFM = "| Поле | Описание |\n| :--- | ---: |\n| id | Ключ **записи** |\n"


def with_tables(raw: str, block: str = BLOCK) -> str:
    """The document with a GFM table and a structured table appended (blank lines around both)."""
    return raw.rstrip("\n") + f"\n\n## Синтетические таблицы\n\n{GFM}\n{block}\n\nПосле таблиц.\n"


def doc(client: TestClient, doc_id: str = DOC_ID) -> dict[str, Any]:
    response = client.get(f"/api/documents/{doc_id}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def draft(client: TestClient, content: str, doc_id: str = DOC_ID) -> dict[str, Any]:
    response = client.post(
        "/api/drafts",
        json={
            "document_id": doc_id,
            "base_revision": doc(client, doc_id)["revision"],
            "proposed_content": content,
            "reason": "Синтетическая таблица с объединёнными ячейками",
        },
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


# --- M12-G4-12: the flag ----------------------------------------------------------------------------------------------
def test_the_flag_is_off_by_default_and_named_in_the_session(
    client_factory: Callable[..., TestClient],
) -> None:
    off = client_factory()
    assert off.get("/api/session").json()["features"]["structured_tables"] is False
    on = client_factory(structured_tables_enabled=True)
    assert on.get("/api/session").json()["features"]["structured_tables"] is True


def test_flag_off_changes_nothing_in_preview_and_the_draft(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    created = draft(client, with_tables(doc(client)["raw"]))
    assert created["validation"] == [] and created["can_mark_ready"] is True
    check = client.post(
        "/api/authoring/check",
        json={"metadata": {"title": "Синтетика"}, "body": f"# Синтетика\n\n{BLOCK}\n", "origin": "manual"},
    ).json()
    assert (
        '<pre><code class="language-skh-table">' in check["preview_html"]
        and "<table" not in check["preview_html"]
    )


def test_flag_on_renders_the_table_in_the_editor_preview(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(structured_tables_enabled=True)
    check = client.post(
        "/api/authoring/check",
        json={"metadata": {"title": "Синтетика"}, "body": f"# Синтетика\n\n{BLOCK}\n", "origin": "manual"},
    ).json()
    html = check["preview_html"]
    assert (
        '<th colspan="2">Сводка выгрузки</th>' in html and '<td rowspan="2">Синтетический модуль</td>' in html
    )
    assert check["error_count"] == 0


# --- M12-G4-01 / M12-G4-03 / M12-G4-04: drafts ------------------------------------------------------------------------
def test_a_draft_keeps_gfm_and_structured_tables_byte_for_byte(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory(structured_tables_enabled=True)
    content = with_tables(doc(client)["raw"])
    created = draft(client, content)
    assert created["validation"] == []
    stored = client.get(f"/api/drafts/{created['id']}").json()
    assert stored["proposed_content"] == content
    assert GFM in stored["proposed_content"] and BLOCK in stored["proposed_content"]


@pytest.mark.parametrize(
    ("broken", "words"),
    [
        (BLOCK.replace('"id":"b","r":1,"c":1', '"id":"b","r":1,"c":0'), ("перекрываются", "«a»", "«b»")),
        (BLOCK.replace('"rowspan":2', '"rowspan":0'), ("rowspan", "от 1 до 20")),
        (BLOCK.replace('"rowspan":2', '"rowspan":21'), ("rowspan", "от 1 до 20")),
    ],
    ids=["overlap", "span_0", "span_21"],
)
def test_an_invalid_block_is_a_draft_error_and_mark_ready_answers_422(
    client_factory: Callable[..., TestClient], broken: str, words: tuple[str, ...]
) -> None:
    client = client_factory(structured_tables_enabled=True)
    content = with_tables(doc(client)["raw"], broken)
    created = draft(client, content)
    issues = [i for i in created["validation"] if i["code"] == "structured_table_invalid"]
    assert len(issues) == 1 and issues[0]["severity"] == "error" and issues[0]["field"] == "body"
    assert all(w in issues[0]["message"] for w in words), issues[0]["message"]
    assert created["can_mark_ready"] is False
    response = client.post(f"/api/drafts/{created['id']}/mark-ready")
    assert response.status_code == 422
    assert response.json()["code"] == "validation_failed"
    # nothing is rewritten or "repaired": the person's text is stored as typed
    assert client.get(f"/api/drafts/{created['id']}").json()["proposed_content"] == content


def test_a_new_document_check_reports_the_table_error(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(structured_tables_enabled=True)
    broken = BLOCK.replace('"colspan":2', '"colspan":0')
    check = client.post(
        "/api/authoring/check",
        json={"metadata": {"title": "Синтетика"}, "body": f"# Синтетика\n\n{broken}\n", "origin": "manual"},
    ).json()
    assert check["error_count"] >= 1
    message = next(i["message"] for i in check["validation"] if i["code"] == "structured_table_invalid")
    assert message.startswith("Таблица skh-table № 1: ") and "от 1 до 20" in message
    assert "<table" not in check["preview_html"] and "не показана" in check["preview_html"]


# --- M12-G4-11: bulk import keeps the block ---------------------------------------------------------------------------
IMPORTED = (
    "---\nid: DEMO-IMP-TBL-1\ntitle: Синтетический импорт таблицы\ntype: guide\nstatus: draft\nowner: demo-team\n"
    "tags: [demo]\nsynthetic: true\n---\n# Импорт таблицы\n\nСинтетический текст для проверки импорта. DEMO ONLY.\n\n"
    f"{BLOCK}\n\nПосле таблицы.\n"
)


def test_bulk_import_keeps_the_structured_block_intact(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(structured_tables_enabled=True)
    batch = batch_of(client, {"tables/DEMO-IMP-TBL-1.md": IMPORTED})
    item = by_path(batch)["tables/DEMO-IMP-TBL-1.md"]
    detail = client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}").json()
    assert '<td rowspan="2">Синтетический модуль</td>' in detail["preview_html"]
    plan = preview(client, batch, [item["item_id"]])
    assert not plan["blocked"]
    result = confirm(client, batch["batch_id"], plan, [item["item_id"]]).json()
    outcome = result["outcomes"][item["item_id"]]
    assert outcome["state"] == "draft_created", outcome
    stored = client.get(f"/api/drafts/{outcome['proposal_id']}").json()
    assert BLOCK in stored["proposed_content"]
    assert not [i for i in stored["validation"] if i["severity"] == "error"]


def test_bulk_import_names_an_invalid_block_in_the_item_diagnostics(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory(structured_tables_enabled=True)
    broken = IMPORTED.replace('"rowspan":2', '"rowspan":0')
    batch = batch_of(client, {"tables/DEMO-IMP-TBL-1.md": broken})
    item = by_path(batch)["tables/DEMO-IMP-TBL-1.md"]
    detail = client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}").json()
    found = [d for d in detail["diagnostics"] if d["code"] == "structured_table_invalid"]
    assert len(found) == 1 and found[0]["severity"] == "error", detail["diagnostics"]
    assert "rowspan" in found[0]["message"] and "от 1 до 20" in found[0]["message"]
    assert "<table" not in detail["preview_html"] and "не показана" in detail["preview_html"]


# --- M12-G4-07: GitLab test double round-trip ------------------------------------------------------------------------
@pytest.fixture
def gitlab_tables(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Env]:
    mock = GitLabMock(MockState(base_url=BASE_URL))
    patch_gitlab_transport(monkeypatch, mock)
    client = client_factory(**GITLAB_SETTINGS, structured_tables_enabled=True)
    yield Env(client, mock)
    assert mock.state.protected_write_attempts == 0


def test_gitlab_round_trip_keeps_the_block_and_reopens_as_a_table(gitlab_tables: Env) -> None:
    env = gitlab_tables
    before = env.doc()
    content = with_tables(before["raw"])
    created = draft(env.client, content, DOC)
    env.ready(created["id"])
    submitted = env.submit(created["id"])
    assert submitted.status_code == 200, submitted.text
    branch = submitted.json()["branch_name"]
    on_branch = env.state.commits[env.state.branches[branch]].files[DOC_PATH]
    assert on_branch == content  # what reaches GitLab is exactly the reviewed text
    # not knowledge before the merge
    assert "Сводка выгрузки" not in env.doc()["content_html"]
    iid = int(submitted.json()["merge_request"]["iid"])
    merged = TestClient(env.mock, base_url=BASE_URL).post(f"/__mock__/merge-requests/{iid}/merge")
    assert merged.status_code == 200, merged.text
    status = env.client.post(f"/api/drafts/{created['id']}/refresh-status").json()
    assert status["status"] == "merged"

    reopened = env.doc()
    assert reopened["raw"] == content and BLOCK in reopened["content_markdown"]
    html = reopened["content_html"]
    assert (
        '<th colspan="2">Сводка выгрузки</th>' in html and '<td rowspan="2">Синтетический модуль</td>' in html
    )
    assert "<th>Поле</th>" in html.replace(' class="md-align-left"', "")  # the GFM table is still a GFM table
    section = next(s for s in reopened["sections"] if s["heading"] == "Синтетические таблицы")
    assert "Частота: ежедневно" in section["text"] and "rowspan" not in section["text"]
    hits = env.client.get("/api/search", params={"q": "Частота ежедневно"}).json()["items"]
    assert DOC in [h["id"] for h in hits]

    # reopen → edit again: a second proposal on the merged text keeps the block byte for byte
    again = draft(env.client, reopened["raw"].replace("После таблиц.", "После таблиц (уточнено)."), DOC)
    stored = env.client.get(f"/api/drafts/{again['id']}").json()["proposed_content"]
    assert BLOCK in stored and GFM in stored
    assert len(re.findall(r"```skh-table", stored)) == 1


def test_the_local_workspace_file_is_untouched_by_a_draft(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    client = client_factory(structured_tables_enabled=True)
    source = workspace / f"{DOC_ID}.md"
    before = source.read_bytes()
    draft(client, with_tables(doc(client)["raw"]))
    assert source.read_bytes() == before


# --- G4 review F1: a deeply nested block is an error of THAT block, never a broken knowledge base ---------------------
DEEP = "```skh-table\n" + "[" * 20000 + "]" * 20000 + "\n```"


def test_a_deeply_nested_block_never_breaks_the_knowledge_base(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    root = tmp_path / "deep" / "knowledge"
    write_doc(
        root, "DEEP-X-001.md", make_doc("DEEP-X-001", body=f"# Глубокий блок\n\nСинтетика.\n\n{DEEP}\n")
    )
    write_doc(root, "PLAIN-X-002.md", make_doc("PLAIN-X-002", title="Обычный документ"))
    client = client_factory(local_knowledge_dir=root)  # the flag is OFF: the parser still runs on every block
    assert client.get("/api/documents/PLAIN-X-002").status_code == 200
    assert client.get("/api/documents/DEEP-X-001").status_code == 200
    assert client.get("/api/search", params={"q": "Обычный"}).status_code == 200
    check = client.post(
        "/api/authoring/check",
        json={"metadata": {"title": "Синтетика"}, "body": f"# Синтетика\n\n{DEEP}\n", "origin": "manual"},
    )
    assert check.status_code == 200, check.text
    assert any(i["code"] == "structured_table_invalid" for i in check.json()["validation"])
