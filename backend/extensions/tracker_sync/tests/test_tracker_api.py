"""M11 over HTTP: disabled by default with no behaviour change (T20), the public-stand guard that blocks ONLY enabling
M11 (owner req. 5), FAKE_ONLY status and labels that never claim a real tracker (T24), and T16 through the REAL
write paths of the API — chat card / manual create, Kanban PATCH, «AI план» apply and the M7 change-set apply —
with the scripted model double (no real model, no sockets)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from skh_tracker_sync import store as tstore
from skh_tracker_sync.mapping import local_values

from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
from app.authz import Action
from app.config import InsecureConfigurationError, Settings
from app.main import create_app
from app.work import store as work_store
from tests.support.scripted_model import Recorder, openai_transport

Factory = Callable[..., TestClient]
FAKE = {"tracker_sync": "fake", "tracker_sync_interval_seconds": 0}


def _bind(client: TestClient, project: str, adapter: str = "fake_a", space_index: int = 0) -> tuple[str, str]:
    connection = client.post("/api/tracker/connections", json={"adapter_id": adapter})
    assert connection.status_code == 201, connection.text
    cid = connection.json()["id"]
    found = client.get(f"/api/tracker/connections/{cid}/discovery").json()
    space = found["spaces"][space_index]
    unit = space["unit_types"][0]["id"]
    binding = client.post(
        "/api/tracker/bindings",
        json={
            "connection_id": cid,
            "project_id": project,
            "remote_space_id": space["id"],
            "create_unit_type_id": unit,
        },
    )
    assert binding.status_code == 201, binding.text
    bid = binding.json()["id"]
    profile = client.post(
        f"/api/tracker/bindings/{bid}/profiles", json={"unit_type_id": unit, "template": True}
    ).json()
    assert client.post(f"/api/tracker/profiles/{profile['id']}/approve").status_code == 200
    preview = client.post(f"/api/tracker/bindings/{bid}/initial-sync/preview", json={}).json()
    applied = client.post(
        f"/api/tracker/bindings/{bid}/initial-sync/apply",
        json={
            "preview_id": preview["preview_id"],
            "fingerprint": preview["fingerprint"],
        },
    )
    assert applied.status_code == 200, applied.text
    return cid, bid


def _outbox(client: TestClient) -> list[dict[str, Any]]:
    with client.app.state.container.work.db.read() as conn:  # type: ignore[attr-defined]
        return [dict(r) for r in conn.execute("SELECT * FROM work_sync_outbox ORDER BY seq")]


def _link(client: TestClient, task_id: str, binding_id: str, remote_id: str) -> None:
    """A synced link (baseline = current values) — the capture of UPDATEs needs a linked task."""
    with client.app.state.container.work.db.write() as conn:  # type: ignore[attr-defined]
        task = work_store.get_task(conn, task_id)
        binding = tstore.get_binding(conn, binding_id)
        assert task is not None and binding is not None
        values = tstore.dumps(local_values(task))
        tstore.insert_link(
            conn,
            {
                "id": work_store.new_id(),
                "connection_id": binding["connection_id"],
                "binding_id": binding_id,
                "project_id": task["project_id"],
                "task_id": task_id,
                "remote_space_id": binding["remote_space_id"],
                "remote_task_id": remote_id,
                "unit_type_id": binding["create_unit_type_id"],
                "origin": "manual_link",
                "sync_state": "linked",
                "last_common_local_json": values,
                "last_common_remote_json": values,
                "created_at": "2026-11-30T00:00:00+00:00",
                "updated_at": "2026-11-30T00:00:00+00:00",
            },
        )


# --- disabled by default --------------------------------------------------------------------------------------------
def test_t20_disabled_by_default_nothing_of_m11_runs(client_factory: Factory) -> None:
    client = client_factory()
    container = client.app.state.container  # type: ignore[attr-defined]
    assert container.extensions.runtime("tracker_sync") is None and container.work.observer is None
    status = client.get("/api/tracker/status").json()
    assert (status["enabled"], status["mode"], status["real_tracker_connected"]) == (False, "disabled", False)
    for method, url in (("post", "/api/tracker/connections"), ("get", "/api/tracker/conflicts")):
        response = (
            getattr(client, method)(url, json={"adapter_id": "fake_a"})
            if method == "post"
            else client.get(url)
        )
        assert response.status_code == 503 and response.json()["code"] == "feature_unavailable"
    task = client.post("/api/projects/ARIS/tasks", json={"title": "Как раньше"})
    assert task.status_code == 201
    assert client.get(f"/api/tasks/{task.json()['id']}/tracker").json() == []
    with container.work.db.read() as conn:  # installed but disabled: not even the module's schema is created
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert not {n for n in names if n.startswith(("tracker_", "work_sync_", "work_extension_"))}
    extensions = client.get("/api/extensions").json()["items"]
    assert [(e["id"], e["installed"], e["enabled"], e["state"]) for e in extensions] == [
        ("tracker_sync", True, False, "disabled")
    ]
    item = next(
        i for i in client.get("/api/integrations/status").json()["items"] if i["name"] == "task_tracker_sync"
    )
    assert (item["state"], item["target"], item["access"]) == ("disabled", "none", "none")


def test_owner_req5_a_public_stand_starts_unchanged_while_m11_is_disabled(client_factory: Factory) -> None:
    client = client_factory(work_public_exposure=True)
    assert client.get("/api/work/capabilities").json()["mode"] == "read_only"
    assert client.get("/api/tracker/status").json()["enabled"] is False


def test_owner_req5_enabling_m11_on_a_public_stand_is_refused(
    settings_factory: Callable[..., Settings],
) -> None:
    with pytest.raises(InsecureConfigurationError, match="TRACKER_SYNC=fake запрещён на публичном стенде"):
        create_app(settings_factory(work_public_exposure=True, **FAKE))
    with pytest.raises(InsecureConfigurationError, match="TASK_SYSTEM"):
        create_app(settings_factory(task_system="disabled", **FAKE))
    with pytest.raises(InsecureConfigurationError, match="TRACKER_SYNC=real"):
        create_app(
            settings_factory(tracker_sync="real")
        )  # no real adapter exists: the module refuses the start


# --- FAKE_ONLY labels and status (T24) --------------------------------------------------------------------------------
def test_t24_fake_mode_is_labelled_fake_only_and_never_claims_a_real_tracker(client_factory: Factory) -> None:
    client = client_factory(**FAKE)
    cid, _ = _bind(client, "ARIS")
    task = client.post("/api/projects/ARIS/tasks", json={"title": "Задача для тестового трекера"}).json()
    report = client.post(f"/api/tracker/connections/{cid}/sync").json()
    assert report["acquired"] and report["outbound"].get("created") == 1
    status = client.get("/api/tracker/status").json()
    assert status["fake_only"] is True and status["real_tracker_connected"] is False
    assert status["label"] == "Тестовый трекер (FAKE_ONLY)"
    assert status["connections"][0]["adapter_label"] == "Тестовый трекер A"
    [badge] = client.get(f"/api/tasks/{task['id']}/tracker").json()
    assert badge["adapter_label"] == "Тестовый трекер A" and badge["fake_only"] is True
    assert badge["remote_code"].startswith("ALPHA-") and badge["sync_state"] == "linked"
    item = next(
        i for i in client.get("/api/integrations/status").json()["items"] if i["name"] == "task_tracker_sync"
    )
    assert (item["state"], item["target"]) == ("mock", "mock")
    assert item["details"]["real_tracker_connected"] == "false"
    everything = json.dumps([status, badge, item], ensure_ascii=False)
    assert "SberTrack подключ" not in everything and "подключён к SberTrack" not in everything
    assert '"connected"' not in json.dumps(item)


def test_owner_req4_http_never_yields_the_integration_principal(client_factory: Factory) -> None:
    client = client_factory(**FAKE)
    _bind(client, "ARIS")
    headers = {"X-SKH-Integration": "conn", "X-SKH-Actor": "tracker:conn", "X-SKH-Role": "admin"}
    created = client.post(
        "/api/projects/ARIS/tasks", json={"title": "Обычная задача"}, headers=headers
    ).json()
    with client.app.state.container.work.db.read() as conn:  # type: ignore[attr-defined]
        actor = conn.execute(
            "SELECT actor_id FROM work_audit_events WHERE task_id = ?", (created["id"],)
        ).fetchone()[0]
    assert actor == "local-demo-user"  # the server identity, whatever the headers claim
    exposed = client.post(
        "/api/tracker/connections", json={"adapter_id": "fake_b"}, headers={"X-SKH-Exposure": "public"}
    )
    assert exposed.status_code == 403


# --- T16 through the real HTTP write paths ---------------------------------------------------------------------------
def test_t16_every_real_write_path_of_the_api_feeds_the_outbox_once(client_factory: Factory) -> None:
    client = client_factory(**FAKE, work_seed_demo=True)
    container = client.app.state.container  # type: ignore[attr-defined]
    provider = OpenAICompatibleAIProvider(
        base_url="https://ai.example.test/v1",
        model="scripted",
        api_key=SecretStr(""),
        timeout_seconds=10,
        allowed_hosts=["ai.example.test"],
        transport=openai_transport(Recorder()),
        instructions=container.instructions,
    )
    container.assistant._provider = provider
    container.work_ai._ai = provider
    container.work_changes._ai = provider
    container.work.ai_planning = container.work_ai.available
    client.post("/api/projects", json={"key": "PLN", "title": "Проект для плана"})
    _, plan_binding = _bind(client, "PLN", "fake_a", 0)
    _, aris_binding = _bind(client, "ARIS", "fake_b", 0)

    card = client.post(
        "/api/projects/PLN/tasks", json={"title": "Из карточки чата «Создать задачу»"}
    )  # chat card
    assert card.status_code == 201
    [created] = _outbox(client)
    assert (created["operation"], created["task_id"]) == ("create", card.json()["id"])

    _link(client, card.json()["id"], plan_binding, "900")
    kanban = client.patch(
        f"/api/tasks/{card.json()['id']}",
        json={"expected_version": card.json()["version"], "status": "in_progress"},
    )
    assert kanban.status_code == 200
    assert [(r["operation"], json.loads(r["fields_json"])) for r in _outbox(client)][-1] == (
        "update",
        ["status"],
    )

    proposal = client.post(
        "/api/work-ai/proposals",
        json={
            "project_id": "PLN",
            "request": "Подготовь задачи по архитектуре и стандарту",
            "document_ids": ["SEM-ARCH-001", "SEM-STD-001"],
        },
    )
    assert proposal.status_code == 201, proposal.text
    p = proposal.json()
    applied = client.post(
        f"/api/work-ai/proposals/{p['id']}/apply",
        json={
            "expected_plan_revision": p["base_plan_revision"],
            "client_request_id": "apply-req-0001",
        },
    )
    assert applied.status_code == 200, applied.text
    plan_rows = [r for r in _outbox(client) if r["correlation_id"] == p["id"]]
    created_ids = [t["id"] for t in applied.json()["created_tasks"]]
    assert sorted(r["task_id"] for r in plan_rows) == sorted(created_ids) and all(
        r["operation"] == "create" for r in plan_rows
    )
    replay = client.post(
        f"/api/work-ai/proposals/{p['id']}/apply",
        json={
            "expected_plan_revision": p["base_plan_revision"],
            "client_request_id": "apply-req-0001",
        },
    )
    assert replay.json()["replayed"] is True
    assert len([r for r in _outbox(client) if r["correlation_id"] == p["id"]]) == len(
        created_ids
    )  # no duplicates

    for key in ("ARIS-6", "ARIS-8", "ARIS-14"):
        task = client.get(f"/api/tasks/{key}").json()
        _link(client, task["id"], aris_binding, f"unit-{key}")
    wcp = client.post(
        "/api/work-ai/change-proposals",
        json={
            "project_id": "ARIS",
            "request": "ARIS-6 на ревью, ARIS-8 высокий приоритет, ARIS-14 срок 2027-01-20",
        },
    )
    assert wcp.status_code == 201, wcp.text
    w = wcp.json()
    done = client.post(
        f"/api/work-ai/change-proposals/{w['id']}/apply",
        json={
            "operation_ids": [c["operation_id"] for c in w["changes"]],
            "expected_plan_revision": w["base_plan_revision"],
            "client_request_id": "wcp-apply-0001",
        },
    )
    assert done.status_code == 200, done.text
    change_rows = [r for r in _outbox(client) if r["correlation_id"] == w["id"]]
    assert sorted(json.loads(r["fields_json"])[0] for r in change_rows) == ["due_date", "priority", "status"]
    assert all(r["operation"] == "update" and r["source"] == "SKH" for r in change_rows)


def test_the_module_routes_declare_their_actions(client_factory: Factory) -> None:
    """The module's routes (registered only when it is installed): labels and status are readable like tasks, every
    other route is an operator action."""
    from tests.test_authz import _actions, api_routes

    client = client_factory()
    seen = {
        (m, r.path): _actions(r.dependant)
        for r in api_routes(client)
        for m in r.methods
        if r.endpoint.__module__.startswith("skh_tracker_sync.")
    }
    readable = {("GET", "/api/tracker/status"), ("GET", "/api/tasks/{task_id}/tracker")}
    assert readable <= set(seen) and len(seen) >= 15
    for key, actions in seen.items():
        assert actions == ({Action.view_tasks} if key in readable else {Action.manage_tracker_sync}), key


def test_def2_the_module_owns_its_modes_and_refuses_one_it_does_not_have(
    settings_factory: Callable[..., Settings],
) -> None:
    """A new mode (e.g. a real adapter later) needs no core change: the core takes the value, the module judges it."""
    settings = settings_factory(tracker_sync="real")  # the core accepts any well-formed value
    with pytest.raises(InsecureConfigurationError, match="TRACKER_SYNC=real"):
        create_app(settings)
    with pytest.raises(ValueError):
        settings_factory(tracker_sync="Real Tracker!")  # still a plain, well-formed token
