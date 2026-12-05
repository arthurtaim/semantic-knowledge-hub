"""DEF-M12-020 (M12 audit): importing a file whose YAML is valid but whose ```skh-table block is invalid — the
keep-original-metadata import (`POST /api/documents/import`) and the M8 confirm of such a file — answered
`invalid_importance`: `create_imported` treated ANY load-tolerated error as the importance level, a leftover from
when `invalid_importance` was the only one. The refusal now names the table (`structured_table_invalid`, the block's
number and the reason); an invalid level still answers `invalid_importance` (checked first, as before).
Synthetic data only."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from .conftest import make_doc

FLAGS = [False, True]
BROKEN = (
    '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":0,'
    '"colspan":1,"text":"x"}]}\n```\n'
)


def _content(doc_id: str, *, extra: str = "", block: str = BROKEN) -> str:
    return make_doc(
        doc_id,
        status="draft",
        extra=f"synthetic: true\n{extra}",
        body=f"# Импорт\n\nСинтетический текст импорта таблицы.\n\n{block}\nПосле блока.\n",
    )


def _import(client: TestClient, content: str) -> Any:
    return client.post(
        "/api/documents/import",
        json={"content": content, "keep_original_metadata": True, "reason": "Синтетический импорт"},
    )


@pytest.mark.parametrize("flag", FLAGS)
def test_keep_original_import_names_the_invalid_table(
    client_factory: Callable[..., TestClient], flag: bool
) -> None:
    client = client_factory(structured_tables_enabled=flag)
    response = _import(client, _content("DEMO-DEF020-A"))
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "structured_table_invalid", body
    assert body["message"].startswith("Таблица skh-table № 1: ") and "rowspan" in body["message"], body
    assert body["details"]["field"] == "body"


def test_an_invalid_level_is_still_reported_first(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    response = _import(client, _content("DEMO-DEF020-B", extra="importance: T9\n"))
    assert response.status_code == 422 and response.json()["code"] == "invalid_importance"
    valid_table = _content("DEMO-DEF020-C", extra="importance: T9\n", block="")
    response = _import(client, valid_table)
    assert response.status_code == 422 and response.json()["code"] == "invalid_importance"


def test_a_valid_file_still_imports(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    response = _import(client, _content("DEMO-DEF020-D", block=""))
    assert response.status_code in (200, 201), response.text


@pytest.mark.parametrize("flag", FLAGS)
def test_m8_confirm_reports_the_table_not_the_importance(
    client_factory: Callable[..., TestClient], flag: bool
) -> None:
    client = client_factory(structured_tables_enabled=flag)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("t/DEMO-DEF020-M8.md", _content("DEMO-DEF020-M8"))
    batch = client.post(
        "/api/onboarding/batches",
        files=[("files", ("batch.zip", buf.getvalue(), "application/zip"))],
        data={"source_kind": "zip"},
    ).json()
    item = batch["items"][0]
    plan = client.post(
        f"/api/onboarding/batches/{batch['batch_id']}/preview", json={"item_ids": [item["item_id"]]}
    ).json()
    assert not plan["blocked"], plan["blocked"]
    result = client.post(
        f"/api/onboarding/batches/{batch['batch_id']}/confirm",
        json={
            "expected_revision": plan["revision"],
            "fingerprint": plan["fingerprint"],
            "item_ids": [item["item_id"]],
            "idempotency_key": "def020-confirm-0001",
        },
    ).json()
    outcome = result["outcomes"][item["item_id"]]
    assert outcome["state"] == "draft_failed", outcome
    assert outcome["code"] == "structured_table_invalid", outcome
    assert outcome["message"].startswith("Таблица skh-table № 1: "), outcome
