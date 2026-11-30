"""DEF-53: M8 «Массовый импорт», the M9 entity graph and M10 relationship discovery can be switched off on a stand
without a release. A disabled feature answers an honest 503 `feature_disabled` naming its flag; the document graph
and the rest of the app keep working; M9 works without M10, M10 never runs without M9."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, security_violations

ONBOARDING = "/api/onboarding/capabilities"
ENTITIES = "/api/entity-graph/entities"
DISCOVERY = "/api/relationship-discovery/status"


def _codes(client: TestClient) -> dict[str, int]:
    return {
        path: client.get(path).status_code
        for path in (ONBOARDING, ENTITIES, DISCOVERY, "/api/graph/overview")
    }


def test_all_three_features_are_on_by_default(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    assert set(_codes(client).values()) == {200}
    features = client.get("/api/session").json()["features"]
    assert (features["onboarding"], features["entity_graph"], features["relationship_discovery"]) == (
        True,
        True,
        True,
    )


@pytest.mark.parametrize(
    ("settings", "off", "flag"),
    [
        ({"onboarding_enabled": False}, ONBOARDING, "ONBOARDING_ENABLED"),
        ({"relationship_discovery_enabled": False}, DISCOVERY, "RELATIONSHIP_DISCOVERY_ENABLED"),
        (
            {"relationship_discovery_enabled": False, "entity_graph_enabled": False},
            ENTITIES,
            "ENTITY_GRAPH_ENABLED",
        ),
    ],
)
def test_a_disabled_feature_answers_503_naming_its_flag(
    client_factory: Callable[..., TestClient], settings: dict[str, bool], off: str, flag: str
) -> None:
    client = client_factory(**settings)
    response = client.get(off)
    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "feature_disabled" and flag in body["message"]
    assert client.get("/api/graph/overview").status_code == 200  # the document graph is not an M9 feature


def test_the_entity_graph_works_without_relationship_discovery(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory(relationship_discovery_enabled=False)
    assert client.get(ENTITIES).status_code == 200
    assert client.get(DISCOVERY).status_code == 503
    features = client.get("/api/session").json()["features"]
    assert features["entity_graph"] is True and features["relationship_discovery"] is False


def test_writes_of_a_disabled_feature_are_refused_too(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(onboarding_enabled=False, relationship_discovery_enabled=False)
    assert client.post("/api/onboarding/batches").status_code == 503
    assert client.post("/api/relationship-discovery/runs", json={"mode": "rules"}).status_code == 503


def test_discovery_without_the_entity_graph_is_refused_at_start(
    settings_factory: Callable[..., Settings],
) -> None:
    problems = security_violations(settings_factory(entity_graph_enabled=False))
    assert any("RELATIONSHIP_DISCOVERY_ENABLED" in p and "ENTITY_GRAPH_ENABLED" in p for p in problems)
    both_off = settings_factory(entity_graph_enabled=False, relationship_discovery_enabled=False)
    assert not any("ENTITY_GRAPH_ENABLED" in p for p in security_violations(both_off))


def test_the_bulk_import_offers_no_relation_hypotheses_when_discovery_is_off(
    client_factory: Callable[..., TestClient],
) -> None:
    """DEF-53 part 2: the M8 import's relation hypotheses are M10 rule extraction; they follow its flag."""
    from tests.test_onboarding import batch_of, by_path
    from tests.test_onboarding_relations import DATASET_FILE, FLOW_FILE

    files = {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE}
    on = by_path(batch_of(client_factory(), files))
    assert on["flow.md"]["relations"] == 1  # the same files offer a hypothesis while discovery is on
    off = by_path(batch_of(client_factory(relationship_discovery_enabled=False), files))
    assert off["flow.md"]["relations"] == 0
    assert off["dataset.md"]["parse_status"] == "parsed"  # the import itself keeps working
