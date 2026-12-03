"""M8 bulk import and importance levels (docs/KNOWLEDGE_ONBOARDING.md): a valid source `importance` is the user's own
metadata and is kept, a missing one stays undefined, an invalid one is the item's validation error until the person
chooses a level in the item card. Never assigned by a model or an import rule, never one level for the whole batch by
itself; the confirm stays idempotent. Synthetic files only."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.ai.onboarding_protocol import parse_reply
from app.domain.importance import IMPORTANCE_VALUES, frontmatter_importance
from tests.test_onboarding import batch_of, by_path, confirm, preview


def yaml_file(doc_id: str, extra: str = "") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Синтетический импорт {doc_id}\ntype: integration\nstatus: draft\n"
        f"owner: demo-team\ntags: [demo]\n{extra}custom_key: kept\n---\n# Импорт {doc_id}\n"
        "Синтетический текст для проверки импорта достаточной длины. DEMO ONLY.\n"
    )


NO_YAML = "# Синтетический профиль\nДемо-набор данных без метаданных: обновляется ежедневно.\n"


def item_detail(client: TestClient, batch: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    response = client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def patch(client: TestClient, batch: dict[str, Any], item: dict[str, Any], **changes: Any) -> Any:
    detail = item_detail(client, batch, item)
    return client.patch(
        f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}",
        json={"expected_revision": detail["revision"], **changes},
    )


def drafts_of(client: TestClient, result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item_id: client.get(f"/api/drafts/{outcome['proposal_id']}").json()
        for item_id, outcome in result["outcomes"].items()
        if outcome["state"] == "draft_created"
    }


def test_old_markdown_without_the_field_is_imported_undefined(client: TestClient) -> None:
    batch = batch_of(client, {"a/DEMO-IMP-801.md": yaml_file("DEMO-IMP-801"), "a/plain.md": NO_YAML})
    items = by_path(batch)
    assert all(i["importance"] is None for i in items.values())
    ids = [i["item_id"] for i in items.values()]
    plan = preview(client, batch, ids)
    assert not plan["blocked"]
    result = confirm(client, batch["batch_id"], plan, ids).json()
    created = drafts_of(client, result)
    assert len(created) == 2
    for draft in created.values():
        assert draft["origin"] == "import" and draft["importance"] is None
        assert "importance" not in draft["proposed_content"]
        assert draft["importance_required"] is True  # a level before review, not before saving the draft
    kept = next(d for d in created.values() if d["document_id"] == "DEMO-IMP-801")
    assert "custom_key: kept" in kept["proposed_content"]


def test_an_explicit_valid_level_is_kept_verbatim(client: TestClient) -> None:
    content = yaml_file("DEMO-IMP-802", "importance: t2\n")
    batch = batch_of(client, {"DEMO-IMP-802.md": content})
    item = batch["items"][0]
    assert item["importance"] == "t2"
    field = next(f for f in item_detail(client, batch, item)["fields"] if f["field"] == "importance")
    assert field["value"] == "t2" and field["origin"] == "frontmatter"
    plan = preview(client, batch, [item["item_id"]])
    result = confirm(client, batch["batch_id"], plan, [item["item_id"]]).json()
    draft = next(iter(drafts_of(client, result).values()))
    assert draft["importance"] == "t2" and draft["proposed_content"].replace("\r\n", "\n") == content
    assert client.post(f"/api/drafts/{draft['id']}/mark-ready").status_code == 200


def test_an_invalid_level_is_the_items_error_until_the_person_chooses(client: TestClient) -> None:
    batch = batch_of(client, {"DEMO-IMP-803.md": yaml_file("DEMO-IMP-803", "importance: High\n")})
    item = batch["items"][0]
    assert item["importance"] is None and item["errors"] >= 1
    detail = item_detail(client, batch, item)
    diagnostic = next(d for d in detail["diagnostics"] if d["code"] == "invalid_importance")
    assert diagnostic["severity"] == "error" and all(v in diagnostic["message"] for v in IMPORTANCE_VALUES)
    assert detail["decisions"]["excluded"] is False  # the YAML is kept, only the level needs a decision
    plan = preview(client, batch, [item["item_id"]])
    assert [e["code"] for e in plan["blocked"][0]["errors"]] == ["invalid_importance"]
    wrong = patch(client, batch, item, fields={"importance": "T1"})
    assert wrong.status_code == 422 and all(v in wrong.json()["message"] for v in IMPORTANCE_VALUES)
    chosen = patch(client, batch, item, fields={"importance": "t1"})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["importance"] == "t1"
    plan = preview(client, batch, [item["item_id"]])
    assert not plan["blocked"]
    result = confirm(client, batch["batch_id"], plan, [item["item_id"]]).json()
    draft = next(iter(drafts_of(client, result).values()))
    assert draft["importance"] == "t1" and "custom_key: kept" in draft["proposed_content"]
    assert frontmatter_importance(draft["proposed_content"]) == "t1"


def test_undefined_is_a_choice_that_removes_an_invalid_value(client: TestClient) -> None:
    batch = batch_of(client, {"DEMO-IMP-804.md": yaml_file("DEMO-IMP-804", "importance: 2\n")})
    item = batch["items"][0]
    assert patch(client, batch, item, fields={"importance": None}).status_code == 200
    plan = preview(client, batch, [item["item_id"]])
    assert not plan["blocked"]
    draft = next(
        iter(drafts_of(client, confirm(client, batch["batch_id"], plan, [item["item_id"]]).json()).values())
    )
    assert draft["importance"] is None and "importance" not in draft["proposed_content"]


def test_the_card_sets_a_level_of_a_file_without_yaml_and_confirm_stays_idempotent(
    client: TestClient,
) -> None:
    batch = batch_of(
        client, {"notes/plain.md": NO_YAML, "notes/other.md": NO_YAML.replace("ежедневно", "раз в неделю")}
    )
    items = list(by_path(batch).values())
    # the person sets the level of ONE file; nothing gives the other file a level by itself
    assert patch(client, batch, items[0], fields={"importance": "t3"}).json()["importance"] == "t3"
    ids = [i["item_id"] for i in items]
    plan = preview(client, batch, ids)
    first = confirm(client, batch["batch_id"], plan, ids, key="importance-0001").json()
    again = confirm(client, batch["batch_id"], plan, ids, key="importance-0001").json()
    assert again["replayed"] is True and again["outcomes"] == first["outcomes"]
    created = drafts_of(client, first)
    assert sorted(d["importance"] or "" for d in created.values()) == ["", "t3"]
    assert len(client.get("/api/drafts").json()["items"]) == 2


def test_a_model_cannot_suggest_a_level() -> None:
    reply = parse_reply('{"doc_type": "guide", "importance": "t1", "tags": ["demo"]}')
    assert not hasattr(reply, "importance")


@pytest.mark.parametrize("value", ["t5", 1, ["t1"]])
def test_the_card_refuses_other_values(client: TestClient, value: Any) -> None:
    batch = batch_of(client, {"notes/plain.md": NO_YAML})
    response = patch(client, batch, batch["items"][0], fields={"importance": value})
    assert response.status_code == 422 and response.json()["code"] == "field_invalid"
