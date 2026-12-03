"""M11 API — synchronisation with an external task tracker (FAKE_ONLY in M11-A; docs/M11_TRACKER_SYNC_ARCHITECTURE.md).

Status and task badges are readable wherever tasks are; every other route is an operator action
(`manage_tracker_sync`, re-checked by `TrackerAdminService` against the work access mode) and answers 503 while
TRACKER_SYNC=disabled. No route builds or accepts an integration principal; nothing here reports a real tracker."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.deps import get_container
from app.api.work import acting
from app.authz import Action
from app.container import Container
from app.errors import ApiError
from app.work.permissions import WorkPrincipal
from skh_tracker_sync.module import TrackerModule
from skh_tracker_sync.service import (
    ApplyRequest,
    BindingCreate,
    ConnectionCreate,
    PreviewRequest,
    ProfileCreate,
    ResolveRequest,
)

router = APIRouter(prefix="/api", tags=["tracker"])
ContainerDep = Annotated[Container, Depends(get_container)]
Viewer = Annotated[WorkPrincipal, Depends(acting(Action.view_tasks))]
Operator = Annotated[WorkPrincipal, Depends(acting(Action.manage_tracker_sync))]

DISABLED_STATUS: dict[str, Any] = {
    "enabled": False,
    "mode": "disabled",
    "fake_only": False,
    "real_tracker_connected": False,
    "label": "Синхронизация выключена",
    "message": "Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled). Реальный трекер не подключён.",
    "can_manage": False,
    "connections": [],
}


class StateChange(BaseModel):
    state: Literal["active", "paused", "disabled"]


def _active(container: Container) -> TrackerModule | None:
    """The module's runtime from the core's extension host (None while TRACKER_SYNC=disabled)."""
    runtime = container.extensions.runtime("tracker_sync")
    return runtime if isinstance(runtime, TrackerModule) else None


def _module(container: Container) -> TrackerModule:
    runtime = _active(container)
    if runtime is None:
        raise ApiError(
            503,
            "feature_unavailable",
            "Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled).",
            {"feature": "tracker_sync"},
        )
    return runtime


@router.get("/tracker/status")
def tracker_status(container: ContainerDep, principal: Viewer) -> dict[str, Any]:
    runtime = _active(container)
    if runtime is None:
        return dict(DISABLED_STATUS)
    return runtime.admin.status(principal)


@router.post("/tracker/connections", status_code=201)
def create_connection(container: ContainerDep, principal: Operator, body: ConnectionCreate) -> dict[str, Any]:
    return _module(container).admin.create_connection(principal, body)


@router.get("/tracker/connections/{connection_id}/discovery")
async def discover(container: ContainerDep, principal: Operator, connection_id: str) -> dict[str, Any]:
    return await _module(container).admin.discover(principal, connection_id)


@router.post("/tracker/connections/{connection_id}/state")
def connection_state(
    container: ContainerDep, principal: Operator, connection_id: str, body: StateChange
) -> dict[str, Any]:
    return _module(container).admin.set_connection_state(principal, connection_id, body.state)


@router.post("/tracker/connections/{connection_id}/sync")
async def sync_now(container: ContainerDep, principal: Operator, connection_id: str) -> dict[str, Any]:
    report = await _module(container).admin.sync_now(principal, connection_id)
    return report.to_dict()


@router.post("/tracker/bindings", status_code=201)
async def create_binding(container: ContainerDep, principal: Operator, body: BindingCreate) -> dict[str, Any]:
    return await _module(container).admin.create_binding(principal, body)


@router.post("/tracker/bindings/{binding_id}/state")
def binding_state(
    container: ContainerDep, principal: Operator, binding_id: str, body: StateChange
) -> dict[str, Any]:
    return _module(container).admin.set_binding_state(principal, binding_id, body.state)


@router.post("/tracker/bindings/{binding_id}/profiles", status_code=201)
async def propose_profile(
    container: ContainerDep, principal: Operator, binding_id: str, body: ProfileCreate
) -> dict[str, Any]:
    return await _module(container).admin.propose_profile(principal, binding_id, body)


@router.post("/tracker/profiles/{profile_id}/approve")
async def approve_profile(container: ContainerDep, principal: Operator, profile_id: str) -> dict[str, Any]:
    return await _module(container).admin.approve_profile(principal, profile_id)


@router.post("/tracker/bindings/{binding_id}/initial-sync/preview")
async def preview_initial_sync(
    container: ContainerDep, principal: Operator, binding_id: str, body: PreviewRequest
) -> dict[str, Any]:
    return await _module(container).admin.preview_initial_sync(principal, binding_id, body)


@router.post("/tracker/bindings/{binding_id}/initial-sync/apply")
async def apply_initial_sync(
    container: ContainerDep, principal: Operator, binding_id: str, body: ApplyRequest
) -> dict[str, Any]:
    return await _module(container).admin.apply_initial_sync(principal, binding_id, body)


@router.get("/tracker/bindings/{binding_id}/links")
def binding_links(container: ContainerDep, principal: Operator, binding_id: str) -> list[dict[str, Any]]:
    return _module(container).admin.links(principal, binding_id)


@router.get("/tracker/conflicts")
def list_conflicts(
    container: ContainerDep,
    principal: Operator,
    binding_id: Annotated[str | None, Query(max_length=64)] = None,
    state: Annotated[Literal["open", "resolved", "dismissed"] | None, Query()] = "open",
) -> list[dict[str, Any]]:
    return _module(container).admin.conflicts(principal, binding_id, state)


@router.post("/tracker/conflicts/{conflict_id}/resolve")
async def resolve_conflict(
    container: ContainerDep, principal: Operator, conflict_id: str, body: ResolveRequest
) -> dict[str, Any]:
    return await _module(container).admin.resolve_conflict(principal, conflict_id, body)


@router.get("/tasks/{task_id}/tracker")
def task_tracker(container: ContainerDep, principal: Viewer, task_id: str) -> list[dict[str, Any]]:
    """The task card's external labels; empty while the sync is off (the card works exactly as before)."""
    runtime = _active(container)
    if runtime is None:
        container.work.get_task(principal, task_id)  # the usual visibility check / 404
        return []
    return runtime.admin.task_badges(principal, task_id)


@router.get("/tasks/{task_id}/tracker/history")
def task_tracker_history(container: ContainerDep, principal: Operator, task_id: str) -> list[dict[str, Any]]:
    return _module(container).admin.history(principal, task_id)
