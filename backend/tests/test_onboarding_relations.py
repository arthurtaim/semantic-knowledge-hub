"""M8 × M10 (docs/RELATIONSHIP_DISCOVERY.md «Массовый импорт»): the batch analysis proposes entity relations across the
staged files; nothing is selected by default; a selected relation is written into the file's DRAFT as a declaration
with its exact quote — never into the graph. Synthetic files only."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.test_onboarding import batch_of, by_path, confirm, preview

DATASET_FILE = """---
id: DEMO-ZETA-DS
title: Синтетический датасет Zeta
type: dataset
status: draft
owner: demo-team
tags: [demo]
entities:
  - key: DATASET-ZETA-DEMO
    kind: dataset
    name: Датасет Zeta
---
# Датасет Zeta

Синтетический датасет для демонстрации связей между файлами пакета.
"""
FLOW_FILE = "# Поток Zeta\n\nINT-ZETA-DEMO writes `model_code` into dataset DATASET-ZETA-DEMO every night.\n"
DENIAL_FILE = "# Опровержение\n\nINT-ZETA-DEMO does not write into DATASET-ZETA-DEMO.\n"
AMBIGUOUS_FILE = (
    "---\nid: DEMO-STAGE-ZONES\ntitle: Зоны STAGE\ntype: dataset\nstatus: draft\nowner: demo-team\ntags: [demo]\n"
    "entities:\n  - key: STAGE-ARIS\n    kind: dataset\n    name: STAGE\n  - key: STAGE-CATIA\n    kind: dataset\n    name: STAGE\n"
    "---\n# Зоны\n\nДве промежуточные зоны с одним именем.\n"
)
AMBIGUOUS_USER = "# Пишет в зону\n\nINT-ZETA-DEMO writes into STAGE every night.\n"


def item_detail(client: TestClient, batch: dict[str, Any], path: str) -> dict[str, Any]:
    item = by_path(batch)[path]
    return client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}").json()  # type: ignore[no-any-return]


def test_relations_across_staged_files_are_unselected_hypotheses_with_quotes(client: TestClient) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE, "denial.md": DENIAL_FILE})
    detail = item_detail(client, batch, "flow.md")
    (rel,) = detail["relation_candidates"]
    assert (rel["subject"]["label"], rel["predicate"], rel["object"]["label"]) == (
        "INT-ZETA-DEMO",
        "writes_to",
        "DATASET-ZETA-DEMO",
    )
    assert (
        rel["object"]["resolution"] == "in_batch"
        and rel["object"]["entity_id"] == "ent:dataset:DATASET-ZETA-DEMO"
    )
    assert rel["subject"]["resolution"] == "new" and rel["subject"]["proposed_key"] == "INT-ZETA-DEMO"
    assert rel["excerpt"].startswith("INT-ZETA-DEMO writes") and rel["selectable"] is True
    assert rel["selected_by_user"] is False and rel["bound_to_entity_graph"] is False
    assert [c["path"] for c in rel["conflicts"]] == ["denial.md"]
    assert by_path(batch)["flow.md"]["relations"] == 1


def test_a_selected_relation_is_declared_in_the_draft_with_its_quote_and_nothing_is_verified(
    client: TestClient,
) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE})
    detail = item_detail(client, batch, "flow.md")
    rel_id = detail["relation_candidates"][0]["relation_id"]
    url = f"/api/onboarding/batches/{batch['batch_id']}/items/{detail['item_id']}"
    saved = client.patch(
        url, json={"expected_revision": detail["revision"], "selected_relations": [rel_id], "reviewed": True}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["relation_candidates"][0]["selected_by_user"] is True
    before = client.get("/api/entity-graph/entities", params={"status": "all"}).json()["fingerprint"]
    ids = [by_path(batch)["flow.md"]["item_id"], by_path(batch)["dataset.md"]["item_id"]]
    plan = preview(client, batch, ids)
    result = confirm(client, batch["batch_id"], plan, ids).json()
    outcome = result["outcomes"][by_path(batch)["flow.md"]["item_id"]]
    assert outcome["state"] == "draft_created", outcome
    draft = client.get(f"/api/drafts/{outcome['proposal_id']}").json()
    content = draft["proposed_content"]
    assert "entity_relations:" in content and "writes_to" in content and "DATASET-ZETA-DEMO" in content
    assert "key: INT-ZETA-DEMO" in content and "quote: INT-ZETA-DEMO writes" in content.replace(
        '"', ""
    ).replace("'", "")
    assert client.get("/api/entity-graph/entities", params={"status": "all"}).json()["fingerprint"] == before


def test_an_ambiguous_or_unknown_endpoint_cannot_be_selected(client: TestClient) -> None:
    batch = batch_of(client, {"zones.md": AMBIGUOUS_FILE, "user.md": AMBIGUOUS_USER})
    detail = item_detail(client, batch, "user.md")
    (rel,) = detail["relation_candidates"]
    assert rel["object"]["resolution"] == "ambiguous" and rel["selectable"] is False
    url = f"/api/onboarding/batches/{batch['batch_id']}/items/{detail['item_id']}"
    refused = client.patch(
        url, json={"expected_revision": detail["revision"], "selected_relations": [rel["relation_id"]]}
    )
    assert refused.status_code == 422 and refused.json()["code"] == "relation_unresolved"
