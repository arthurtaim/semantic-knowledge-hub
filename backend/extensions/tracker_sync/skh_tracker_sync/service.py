"""The operator side of M11 (ADR §2, §8): connections to the synthetic trackers, project ↔ space bindings, versioned
mapping profiles, the initial-sync preview / confirmation, conflict resolution, status and task badges.

Every change here is a person's explicit action, checked on the server (`manage_tracker_sync`: the single local
operator, or a project admin in the team mode; never the read-only / shared-login demo stand, never the
integration principal). Enabling a binding copies NOTHING: only the rows a person selects in a fresh preview are
exported or imported (owner req. 7); demo tasks are never pre-selected and the screen says so."""

from __future__ import annotations

import asyncio
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.errors import ApiError
from app.work import store as work_store
from app.work.permissions import WorkAccessMode, WorkPrincipal
from app.work.service import WorkService
from skh_tracker_sync import errors as terr
from skh_tracker_sync import store as tstore
from skh_tracker_sync.adapters import FAKE_ADAPTERS, FakeTracker
from skh_tracker_sync.adapters.profiles import FAKE_PROFILES
from skh_tracker_sync.engine import SyncEngine, TickReport
from skh_tracker_sync.mapping import (
    baseline_conflicts,
    local_values,
    plan_create,
    project_inbound,
    remote_raw,
)
from skh_tracker_sync.models import RemoteScope, RemoteTaskSnapshot, fingerprint
from skh_tracker_sync.observer import bounded_snapshot
from skh_tracker_sync.port import TrackerPort
from skh_tracker_sync.profile import (
    INBOUND,
    OUTBOUND,
    MappingProfile,
    referenced_remote_fields,
    validate_profile,
)

FAKE_LABEL = "Тестовый трекер"
PREVIEW_TTL_SECONDS = 900
RESOLUTION_MARK = "__resolution__"
_UNCHECKED = object()  # «no freshness check applies to this decision»  # a baseline value that differs from anything real: «this side changed»
MAX_PREVIEW_ROWS = 2000

Direction = Literal["bidirectional", "inbound_only", "outbound_only"]
ResolveAction = Literal[
    "keep_local", "keep_remote", "retry", "dismiss", "detach", "link_remote", "confirm_not_created"
]


# --- requests ----------------------------------------------------------------------------------------------------
class ConnectionCreate(BaseModel):
    adapter_id: Literal["fake_a", "fake_b"]
    title: str | None = Field(default=None, max_length=120)


class BindingCreate(BaseModel):
    connection_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    remote_space_id: str = Field(min_length=1, max_length=120)
    direction: Direction = "bidirectional"
    create_unit_type_id: str = Field(min_length=1, max_length=120)
    auto_export_new: bool = True
    auto_import_new: bool = True


class ProfileCreate(BaseModel):
    unit_type_id: str = Field(min_length=1, max_length=120)
    profile: dict[str, Any] | None = None
    template: bool = False  # use the synthetic FAKE_ONLY template of the connection's adapter


class LinkPair(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    remote_task_id: str = Field(min_length=1, max_length=120)


class PreviewRequest(BaseModel):
    link_pairs: list[LinkPair] = Field(default_factory=list, max_length=200)


class ApplyRequest(BaseModel):
    preview_id: str = Field(min_length=1, max_length=64)
    fingerprint: str = Field(min_length=1, max_length=64)
    create_local: list[str] = Field(default_factory=list, max_length=MAX_PREVIEW_ROWS)
    create_remote: list[str] = Field(default_factory=list, max_length=MAX_PREVIEW_ROWS)
    link: list[LinkPair] = Field(default_factory=list, max_length=200)


class ResolveRequest(BaseModel):
    action: ResolveAction
    remote_task_id: str | None = Field(default=None, max_length=120)


# --- the port registry ---------------------------------------------------------------------------------------------
class FakeRegistry:
    """One synthetic tracker instance per connection (FAKE_ONLY). With a directory their state survives restarts
    (a separate file per connection: it represents ANOTHER system, so it never lives in work.sqlite3)."""

    def __init__(self, state_dir: Path | None) -> None:
        self.state_dir = state_dir
        self._instances: dict[str, FakeTracker] = {}

    def get(self, connection: sqlite3.Row) -> TrackerPort:
        return self.fake(str(connection["id"]), str(connection["adapter_id"]))

    def fake(self, connection_id: str, adapter_id: str) -> FakeTracker:
        if connection_id not in self._instances:
            cls = FAKE_ADAPTERS.get(adapter_id)
            if cls is None:
                raise ApiError(
                    422, "invalid_tracker", "Неизвестный тестовый трекер.", {"adapter_id": adapter_id}
                )
            path = None if self.state_dir is None else self.state_dir / f"fake-tracker-{connection_id}.json"
            self._instances[connection_id] = cls(state_path=path)
        return self._instances[connection_id]


class TrackerAdminService:
    def __init__(
        self, work: WorkService, registry: FakeRegistry, engine: SyncEngine, *, now: Callable[[], datetime]
    ) -> None:
        self.work = work
        self.registry = registry
        self.engine = engine
        self.now = now

    # --- authorization ----------------------------------------------------------------------------------------
    def _manage(
        self, conn: sqlite3.Connection, principal: WorkPrincipal, project_id: str | None = None
    ) -> None:
        if principal.integration is not None:
            raise ApiError(
                403, "forbidden", "Синхронизация не настраивает сама себя.", {"action": "manage_tracker_sync"}
            )
        mode = self.work.gate.effective_mode(principal)
        if mode == WorkAccessMode.local_operator and principal.user.is_demo:
            return
        if (
            mode == WorkAccessMode.membership
            and project_id is not None
            and not principal.user.is_demo
            and work_store.member_role(conn, project_id, principal.user.user_id) == "admin"
        ):
            return
        raise ApiError(
            403,
            "forbidden",
            "Настройка внешнего трекера доступна только оператору (в командном режиме — администратору проекта).",
            {"action": "manage_tracker_sync", "mode": mode.value},
        )

    def _stamp(self) -> str:
        return self.now().isoformat()

    def _write(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        with self.work.db.write() as conn:
            return fn(conn)

    def _read(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        with self.work.db.read() as conn:
            return fn(conn)

    def _connection(self, conn: sqlite3.Connection, connection_id: str) -> sqlite3.Row:
        row = tstore.get_connection(conn, connection_id)
        if row is None:
            raise ApiError(404, "not_found", "Подключение не найдено.")
        return row

    def _checked(self, conn: sqlite3.Connection, principal: WorkPrincipal, connection_id: str) -> sqlite3.Row:
        self._manage(conn, principal)
        return self._connection(conn, connection_id)

    def _binding(self, conn: sqlite3.Connection, binding_id: str) -> sqlite3.Row:
        row = tstore.get_binding(conn, binding_id)
        if row is None:
            raise ApiError(404, "not_found", "Привязка не найдена.")
        return row

    def _project(self, conn: sqlite3.Connection, ref: str) -> sqlite3.Row:
        project = work_store.get_project_by_key(conn, ref) or work_store.get_project(conn, ref)
        if project is None:
            raise ApiError(404, "not_found", "Проект не найден.")
        return project

    def _port(self, connection: sqlite3.Row) -> FakeTracker:
        return self.registry.fake(str(connection["id"]), str(connection["adapter_id"]))

    @staticmethod
    async def _remote(call: Any) -> Any:
        try:
            return await call
        except terr.TrackerError as error:
            raise ApiError(
                502,
                "tracker_error",
                "Тестовый трекер вернул ошибку.",
                {"code": error.code, "fake_only": True},
            ) from error

    # --- status (readable; secrets/errors are never exposed) ----------------------------------------------------
    def status(self, principal: WorkPrincipal) -> dict[str, Any]:
        def load(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            out = []
            visible = (
                set(work_store.member_project_ids(conn, principal.user.user_id))
                if self.work.gate.role_based()
                else None
            )
            for c in tstore.list_connections(conn):
                bindings = []
                for b in tstore.bindings_for_connection(conn, c["id"]):
                    if visible is not None and b["project_id"] not in visible:
                        continue  # another team's project: not even its key is shown
                    project = work_store.get_project(conn, b["project_id"])
                    profiles = [
                        {"unit_type_id": p["unit_type_id"], "version": p["version"], "state": p["state"]}
                        for p in tstore.profiles_for_binding(conn, b["id"])
                    ]
                    bindings.append(
                        {
                            "id": b["id"],
                            "project_id": b["project_id"],
                            "project_key": project["key"] if project else None,
                            "remote_space_id": b["remote_space_id"],
                            "direction": b["direction"],
                            "state": b["state"],
                            "pause_reason": b["pause_reason"],
                            "create_unit_type_id": b["create_unit_type_id"],
                            "auto_export_new": bool(b["auto_export_new"]),
                            "auto_import_new": bool(b["auto_import_new"]),
                            "activated_at": b["activated_at"],
                            "profiles": profiles,
                            "links": len(tstore.links_for_binding(conn, b["id"])),
                        }
                    )
                if visible is not None and not bindings:
                    continue
                shown_ids = None if visible is None else [b["id"] for b in bindings]
                cls = FAKE_ADAPTERS.get(c["adapter_id"])
                out.append(
                    {
                        "id": c["id"],
                        "title": c["title"],
                        "adapter_id": c["adapter_id"],
                        "adapter_label": cls.label if cls else FAKE_LABEL,
                        "kind": c["kind"],
                        "fake_only": True,
                        "mode": c["mode"],
                        "state": c["state"],
                        "pause_reason": c["pause_reason"],
                        "last_sync_at": c["last_sync_at"],
                        "queue_depth": tstore.outbox_depth(conn, c["id"], shown_ids),
                        "open_conflicts": tstore.count_open_conflicts(conn, c["id"], shown_ids),
                        # unfinished multi-task groups (AI plan, Gantt, change-set, initial export): «completed/total»
                        "groups": tstore.group_summaries(conn, c["id"], shown_ids),
                        "bindings": bindings,
                    }
                )
            return out

        return {
            "enabled": True,
            "mode": "fake",
            "fake_only": True,
            "label": f"{FAKE_LABEL} (FAKE_ONLY)",
            "real_tracker_connected": False,
            "message": "Синхронизация проверяется на тестовых трекерах; реальный внешний трекер не подключён.",
            "can_manage": self._can_manage(principal),
            "connections": self._read(load),
        }

    def _can_manage(self, principal: WorkPrincipal, project_id: str | None = None) -> bool:
        if principal.integration is not None:
            return False
        mode = self.work.gate.effective_mode(principal)
        if mode == WorkAccessMode.local_operator and principal.user.is_demo:
            return True
        if mode == WorkAccessMode.membership and project_id is not None and not principal.user.is_demo:
            role = self._read(lambda c: work_store.member_role(c, project_id, principal.user.user_id))
            return bool(role == "admin")
        return False

    # --- connections ----------------------------------------------------------------------------------------
    def create_connection(self, principal: WorkPrincipal, body: ConnectionCreate) -> dict[str, Any]:
        cls = FAKE_ADAPTERS[body.adapter_id]
        stamp = self._stamp()
        connection_id = work_store.new_id()

        def create(conn: sqlite3.Connection) -> None:
            self._manage(conn, principal)
            tstore.insert_connection(
                conn,
                {
                    "id": connection_id,
                    "title": body.title or cls.label,
                    "kind": "fake",
                    "adapter_id": body.adapter_id,
                    "mode": "fake_write",
                    "state": "active",
                    "created_by": principal.user.user_id,
                    "created_at": stamp,
                    "updated_by": principal.user.user_id,
                    "updated_at": stamp,
                },
            )
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=connection_id,
                operation="connection_created",
                outcome="fake_only",
                details={"adapter": body.adapter_id},
            )

        self._write(create)
        return {
            "id": connection_id,
            "title": body.title or cls.label,
            "adapter_id": body.adapter_id,
            "fake_only": True,
        }

    def set_connection_state(
        self, principal: WorkPrincipal, connection_id: str, state: str
    ) -> dict[str, Any]:
        if state not in ("active", "paused", "disabled"):
            raise ApiError(422, "invalid_state", "Недопустимое состояние подключения.")
        stamp = self._stamp()

        def change(conn: sqlite3.Connection) -> None:
            self._manage(conn, principal)
            current = self._connection(conn, connection_id)
            if current["state"] == "disabled":  # terminal: local edits were not queued meanwhile
                raise ApiError(
                    409,
                    "conflict",
                    "Выключенное подключение не включается снова — создайте новое.",
                    {"reason": "disabled"},
                )
            tstore.update_connection(
                conn,
                connection_id,
                {
                    "state": state,
                    "pause_reason": None if state == "active" else "operator",
                    "mode": "disabled" if state == "disabled" else "fake_write",
                    "updated_by": principal.user.user_id,
                    "updated_at": stamp,
                },
            )
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=connection_id,
                operation="connection_state",
                outcome=state,
            )

        self._write(change)
        return {"id": connection_id, "state": state}

    async def discover(self, principal: WorkPrincipal, connection_id: str) -> dict[str, Any]:
        connection = await asyncio.to_thread(self._read, lambda c: self._checked(c, principal, connection_id))
        port = self._port(connection)
        caps = await self._remote(port.capabilities())
        spaces = []
        for space in await self._remote(port.list_spaces()):
            types = []
            for unit in await self._remote(port.list_unit_types(space.id)):
                schema = await self._remote(port.schema(space.id, unit.id))
                workflow = await self._remote(port.workflow(space.id, unit.id))
                types.append(
                    {
                        "id": unit.id,
                        "title": unit.title,
                        "schema_version": schema.version,
                        "required_on_create": [f.name for f in schema.fields if f.required_on_create],
                        "fields": [
                            {
                                "name": f.name,
                                "type": f.type,
                                "required_on_create": f.required_on_create,
                                "max_length": f.max_length,
                                "values": list(f.values),
                                "read_only": f.read_only,
                            }
                            for f in schema.fields
                        ],
                        "states": list(workflow.states),
                        "initial_state": workflow.initial,
                        "actions": [
                            {
                                "code": a.code,
                                "from": a.source,
                                "to": a.target,
                                "required_fields": list(a.required_fields),
                            }
                            for a in workflow.actions
                        ],
                        "template_available": FAKE_PROFILES.get(connection["adapter_id"]) is not None
                        and FAKE_PROFILES[connection["adapter_id"]].unit_type_id == unit.id,
                    }
                )
            spaces.append({"id": space.id, "code": space.code, "title": space.title, "unit_types": types})
        return {
            "connection_id": connection_id,
            "fake_only": True,
            "capabilities": caps.to_dict(),
            "spaces": spaces,
        }

    # --- bindings and profiles ----------------------------------------------------------------------------------
    async def create_binding(self, principal: WorkPrincipal, body: BindingCreate) -> dict[str, Any]:
        def check(conn: sqlite3.Connection) -> tuple[sqlite3.Row, sqlite3.Row]:
            project = self._project(conn, body.project_id)
            self._manage(conn, principal, project["id"])
            return self._connection(conn, body.connection_id), project

        connection, project = await asyncio.to_thread(self._read, check)
        port = self._port(connection)
        spaces = {s.id: s for s in await self._remote(port.list_spaces())}
        if body.remote_space_id not in spaces:
            raise ApiError(422, "invalid_space", "Такого пространства в тестовом трекере нет.")
        units = {u.id for u in await self._remote(port.list_unit_types(body.remote_space_id))}
        if body.create_unit_type_id not in units:
            raise ApiError(422, "invalid_unit_type", "Такого типа задач в пространстве нет.")
        binding_id = work_store.new_id()
        stamp = self._stamp()

        def create(conn: sqlite3.Connection) -> None:
            self._manage(conn, principal, project["id"])
            if tstore.binding_for(conn, body.connection_id, project["id"]) is not None:
                raise ApiError(
                    409, "conflict", "Проект уже привязан к этому подключению.", {"reason": "already_bound"}
                )
            try:
                tstore.insert_binding(
                    conn,
                    {
                        "id": binding_id,
                        "connection_id": body.connection_id,
                        "project_id": project["id"],
                        "remote_space_id": body.remote_space_id,
                        "remote_space_code": spaces[body.remote_space_id].code,
                        "direction": body.direction,
                        "state": "draft",
                        "create_unit_type_id": body.create_unit_type_id,
                        "auto_export_new": int(body.auto_export_new),
                        "auto_import_new": int(body.auto_import_new),
                        "created_by": principal.user.user_id,
                        "created_at": stamp,
                        "updated_by": principal.user.user_id,
                        "updated_at": stamp,
                    },
                )
            except sqlite3.IntegrityError as exc:
                raise ApiError(
                    409,
                    "conflict",
                    "Это пространство уже привязано к другому проекту.",
                    {"reason": "space_already_bound"},
                ) from exc
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=body.connection_id,
                binding_id=binding_id,
                operation="binding_created",
                outcome="draft",
                details={"project": project["key"], "space": body.remote_space_id},
            )

        await asyncio.to_thread(self._write, create)
        return {"id": binding_id, "state": "draft", "project_key": project["key"]}

    async def propose_profile(
        self, principal: WorkPrincipal, binding_id: str, body: ProfileCreate
    ) -> dict[str, Any]:
        binding, connection = await asyncio.to_thread(
            self._read, lambda c: self._binding_ctx(c, principal, binding_id)
        )
        if body.template:
            template = FAKE_PROFILES.get(connection["adapter_id"])
            if template is None or template.unit_type_id != body.unit_type_id:
                raise ApiError(422, "no_template", "Для этого типа нет синтетического шаблона профиля.")
            profile = template
        else:
            try:
                profile = MappingProfile.model_validate(body.profile or {})
            except ValueError as exc:
                raise ApiError(
                    422, "invalid_profile", "Профиль сопоставления не прошёл проверку схемы."
                ) from exc
        if profile.unit_type_id != body.unit_type_id:
            raise ApiError(422, "invalid_profile", "Профиль относится к другому типу задач.")
        port = self._port(connection)
        schema = await self._remote(port.schema(binding["remote_space_id"], body.unit_type_id))
        workflow = await self._remote(port.workflow(binding["remote_space_id"], body.unit_type_id))
        report = validate_profile(profile, schema, workflow)
        profile_id = work_store.new_id()
        stamp = self._stamp()

        def store_draft(conn: sqlite3.Connection) -> int:
            self._manage(conn, principal, binding["project_id"])
            version = tstore.next_profile_version(conn, binding_id, body.unit_type_id)
            tstore.insert_profile(
                conn,
                {
                    "id": profile_id,
                    "binding_id": binding_id,
                    "unit_type_id": body.unit_type_id,
                    "version": version,
                    "state": "draft",
                    "profile_json": profile.canonical_json(),
                    "profile_hash": profile.hash,
                    "schema_fingerprint": schema.fingerprint,
                    "workflow_fingerprint": workflow.fingerprint,
                    "report_json": tstore.dumps(report.__dict__),
                    "created_by": principal.user.user_id,
                    "created_at": stamp,
                },
            )
            return version

        version = await asyncio.to_thread(self._write, store_draft)
        return {
            "id": profile_id,
            "version": version,
            "state": "draft",
            "unit_type_id": body.unit_type_id,
            "report": {"ok": report.ok, **report.__dict__},
            "profile": profile.model_dump(mode="json"),
        }

    def _binding_ctx(
        self, conn: sqlite3.Connection, principal: WorkPrincipal, binding_id: str
    ) -> tuple[sqlite3.Row, sqlite3.Row]:
        binding = self._binding(conn, binding_id)
        self._manage(conn, principal, binding["project_id"])
        return binding, self._connection(conn, binding["connection_id"])

    async def approve_profile(self, principal: WorkPrincipal, profile_id: str) -> dict[str, Any]:
        def load(conn: sqlite3.Connection) -> tuple[sqlite3.Row, sqlite3.Row, sqlite3.Row]:
            row = tstore.get_profile_row(conn, profile_id)
            if row is None:
                raise ApiError(404, "not_found", "Профиль не найден.")
            binding, connection = self._binding_ctx(conn, principal, row["binding_id"])
            return row, binding, connection

        row, binding, connection = await asyncio.to_thread(self._read, load)
        if row["state"] != "draft":
            raise ApiError(
                409,
                "conflict",
                "Одобрить можно только черновик профиля.",
                {"reason": f"profile_{row['state']}"},
            )
        profile = MappingProfile.model_validate_json(row["profile_json"])
        port = self._port(connection)
        schema = await self._remote(port.schema(binding["remote_space_id"], row["unit_type_id"]))
        workflow = await self._remote(port.workflow(binding["remote_space_id"], row["unit_type_id"]))
        report = validate_profile(
            profile, schema, workflow
        )  # against the CURRENT remote schema, not the draft's
        if not report.ok:
            raise ApiError(
                422,
                "profile_invalid",
                "Профиль не проходит проверку текущей схемы.",
                {"errors": report.errors},
            )
        if (
            schema.fingerprint != row["schema_fingerprint"]
            or workflow.fingerprint != row["workflow_fingerprint"]
        ):
            raise ApiError(
                409,
                "stale_profile",
                "Схема трекера изменилась после проверки — подготовьте профиль заново.",
                {"reason": "schema_changed"},
            )
        stamp = self._stamp()

        def approve(conn: sqlite3.Connection) -> str:
            self._manage(conn, principal, binding["project_id"])
            conn.execute(
                "UPDATE tracker_mapping_profiles SET state = 'superseded' WHERE binding_id = ? AND unit_type_id = ? "
                "AND state = 'approved'",
                (binding["id"], row["unit_type_id"]),
            )
            tstore.update_profile(
                conn,
                profile_id,
                {
                    "state": "approved",
                    "approved_by": principal.user.user_id,
                    "approved_at": stamp,
                    "report_json": tstore.dumps(report.__dict__),
                },
            )
            state = binding["state"]
            if state == "paused_schema_changed":
                # resume only when EVERY approved profile matches the remote again — checked by the next tick too
                tstore.update_binding(
                    conn,
                    binding["id"],
                    {
                        "state": "active",
                        "pause_reason": None,
                        "updated_at": stamp,
                        "updated_by": principal.user.user_id,
                    },
                )
                for conflict in tstore.list_conflicts(conn, [binding["id"]], "open"):
                    if conflict["kind"] == "schema_changed" and conflict["field"] == row["unit_type_id"]:
                        tstore.close_conflict(
                            conn,
                            conflict["id"],
                            "resolved",
                            principal.user.user_id,
                            stamp,
                            {"by": "profile_approved", "profile_id": profile_id},
                        )
                state = "active"
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=connection["id"],
                binding_id=binding["id"],
                operation="profile_approved",
                outcome=str(row["version"]),
                details={"unit_type": row["unit_type_id"], "lossiness": report.lossiness},
            )
            return str(state)

        try:
            state = await asyncio.to_thread(self._write, approve)
        except sqlite3.IntegrityError as exc:  # a concurrent approval of another version won
            raise ApiError(
                409,
                "conflict",
                "Профиль уже одобрен параллельно — обновите данные.",
                {"reason": "concurrent_approval"},
            ) from exc
        return {
            "id": profile_id,
            "state": "approved",
            "binding_state": state,
            "report": {"ok": True, **report.__dict__},
        }

    def set_binding_state(self, principal: WorkPrincipal, binding_id: str, state: str) -> dict[str, Any]:
        if state not in ("active", "paused", "disabled"):
            raise ApiError(422, "invalid_state", "Недопустимое состояние привязки.")
        stamp = self._stamp()

        def change(conn: sqlite3.Connection) -> None:
            binding = self._binding(conn, binding_id)
            self._manage(conn, principal, binding["project_id"])
            allowed = {
                "paused": binding["state"] == "active",
                # only an operator pause resumes here; the FIRST activation is the confirmed initial-sync preview
                "active": binding["state"] == "paused" and binding["activated_at"] is not None,
                "disabled": binding["state"]
                != "disabled",  # disabled is terminal: re-bind with a new preview
            }[state]
            if not allowed:
                raise ApiError(
                    409,
                    "conflict",
                    "Такой переход привязки недопустим: первое включение — только через предпросмотр, "
                    "выключенная привязка не включается снова.",
                    {"reason": binding["state"], "requested": state},
                )
            tstore.update_binding(
                conn,
                binding_id,
                {
                    "state": state,
                    "pause_reason": None if state == "active" else "operator",
                    "updated_at": stamp,
                    "updated_by": principal.user.user_id,
                },
            )
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=binding["connection_id"],
                binding_id=binding_id,
                operation="binding_state",
                outcome=state,
            )

        self._write(change)
        return {"id": binding_id, "state": state}

    # --- initial sync: preview and confirmation --------------------------------------------------------------
    async def _scan(self, port: TrackerPort, space: str, types: tuple[str, ...]) -> list[RemoteTaskSnapshot]:
        """The WHOLE scope or a refusal: a silently truncated preview would leave the tail to implicit import."""
        items: list[RemoteTaskSnapshot] = []
        cursor: str | None = None
        for _ in range(500):
            page = await self._remote(port.scan_scope(RemoteScope(space, types), cursor))
            items.extend(page.items)
            cursor = page.cursor
            if len(items) > MAX_PREVIEW_ROWS:
                break
            if cursor is None:
                return items
        raise ApiError(
            409,
            "scope_too_large",
            "В пространстве больше задач, чем помещается в предпросмотр первой синхронизации — сузьте область.",
            {"limit": MAX_PREVIEW_ROWS},
        )

    async def _compute_preview(
        self, principal: WorkPrincipal, binding_id: str, pairs: list[LinkPair]
    ) -> tuple[sqlite3.Row, list[dict[str, Any]], dict[str, RemoteTaskSnapshot], str]:
        def load(conn: sqlite3.Connection) -> tuple[Any, ...]:
            binding, connection = self._binding_ctx(conn, principal, binding_id)
            project = work_store.get_project(conn, binding["project_id"])
            approved = {
                p["unit_type_id"]: (p, MappingProfile.model_validate_json(p["profile_json"]))
                for p in tstore.profiles_for_binding(conn, binding_id)
                if p["state"] == "approved"
            }
            tasks = [
                t for t in work_store.project_tasks(conn, binding["project_id"]) if t["archived_at"] is None
            ]
            links = tstore.links_for_binding(conn, binding_id)
            return binding, connection, project, approved, tasks, links

        binding, connection, project, approved, tasks, links = await asyncio.to_thread(self._read, load)
        if binding["state"] != "draft":
            raise ApiError(
                409,
                "conflict",
                "Предпросмотр первой синхронизации — только для новой привязки.",
                {"reason": binding["state"]},
            )
        create_unit = approved.get(binding["create_unit_type_id"])
        if create_unit is None:
            raise ApiError(
                409,
                "conflict",
                "Сначала одобрите профиль сопоставления для типа задач привязки.",
                {"reason": "no_approved_profile"},
            )
        port = self._port(connection)
        types = tuple(u.id for u in await self._remote(port.list_unit_types(binding["remote_space_id"])))
        remote = await self._scan(port, binding["remote_space_id"], types)
        schemas = {}
        for unit in approved:
            schemas[unit] = (
                await self._remote(port.schema(binding["remote_space_id"], unit)),
                await self._remote(port.workflow(binding["remote_space_id"], unit)),
            )
        tz = project["timezone"] if project else "UTC"
        linked_remote = {lk["remote_task_id"] for lk in links}
        linked_tasks = {lk["task_id"] for lk in links}
        titles = (
            {t["title"].strip().casefold(): f"{project['key']}-{t['number']}" for t in tasks}
            if project
            else {}
        )
        rows: list[dict[str, Any]] = []
        by_remote = {s.remote_task_id: s for s in remote}
        inbound = binding["direction"] in ("bidirectional", "inbound_only")
        outbound = binding["direction"] in ("bidirectional", "outbound_only")
        for snap in remote:
            row: dict[str, Any] = {
                "side": "remote",
                "remote_task_id": snap.remote_task_id,
                "remote_code": snap.remote_code,
                "unit_type_id": snap.unit_type_id,
                "title": str(snap.fields.get(create_unit[1].rule("title").remote or "", ""))[:200],
            }
            same = titles.get(row["title"].strip().casefold())
            if same:
                row["same_title_as"] = same  # a hint only: never linked by title (T22)
            unit = approved.get(snap.unit_type_id)
            if snap.remote_task_id in linked_remote:
                row.update(action="skip", reason="already_linked")
            elif not inbound:
                row.update(action="skip", reason="direction_outbound_only")
            elif unit is None:
                row.update(action="mapping_required", reason="unknown_unit_type")
            else:
                projection = project_inbound(snap, unit[1], tz)
                if projection.issues:
                    row.update(
                        action="mapping_required",
                        reason=projection.issues[0].code,
                        issues=[i.to_dict() for i in projection.issues],
                    )
                else:
                    row.update(action="create_local", reason=None, selectable=True)
            rows.append(row)
        unit_profile = create_unit[1]
        schema, workflow = schemas[binding["create_unit_type_id"]]
        for task in tasks:
            key = f"{project['key']}-{task['number']}" if project else task["id"]
            row = {
                "side": "local",
                "task_id": task["id"],
                "task_key": key,
                "title": task["title"],
                "demo": bool(task["is_demo"]),
            }
            if task["id"] in linked_tasks:
                row.update(action="skip", reason="already_linked")
            elif not outbound:
                row.update(action="skip", reason="direction_inbound_only")
            else:
                plan = plan_create(task, unit_profile, schema, workflow, tz)
                if plan.blocked:
                    row.update(
                        action="mapping_required",
                        reason=plan.issues[0].code,
                        issues=[i.to_dict() for i in plan.issues],
                    )
                else:
                    # demo tasks are selectable only explicitly and are flagged (owner decision 9.6)
                    row.update(
                        action="create_remote",
                        reason="demo_task" if task["is_demo"] else None,
                        selectable=True,
                    )
            rows.append(row)
        task_by_id = {t["id"]: t for t in tasks}
        for pair in pairs:
            row = {"side": "link", "task_id": pair.task_id, "remote_task_id": pair.remote_task_id}
            task = task_by_id.get(pair.task_id)
            candidate = by_remote.get(pair.remote_task_id)
            if candidate is None:
                try:
                    candidate = await port.get_task(pair.remote_task_id)
                except terr.TrackerError:
                    candidate = None
            if task is None or pair.task_id in linked_tasks:
                row.update(action="unsupported", reason="task_not_linkable")
            elif (
                candidate is None
                or candidate.space_id != binding["remote_space_id"]
                or pair.remote_task_id in linked_remote
            ):
                row.update(action="unsupported", reason="remote_not_linkable")
            elif candidate.unit_type_id not in approved:
                row.update(action="mapping_required", reason="unknown_unit_type")
            else:
                conflicts, _, _ = baseline_conflicts(task, candidate, approved[candidate.unit_type_id][1], tz)
                row.update(
                    action="link_existing",
                    selectable=True,
                    task_key=f"{project['key']}-{task['number']}",
                    remote_code=candidate.remote_code,
                    differing_fields=[c.field for c in conflicts],
                )
                by_remote.setdefault(candidate.remote_task_id, candidate)
            rows.append(row)
        digest = fingerprint(
            {
                "binding": binding["version"],
                "rows": rows,
                "profiles": {u: p[0]["profile_hash"] for u, p in approved.items()},
            }
        )
        return binding, rows, by_remote, digest

    async def preview_initial_sync(
        self, principal: WorkPrincipal, binding_id: str, body: PreviewRequest
    ) -> dict[str, Any]:
        binding, rows, _, digest = await self._compute_preview(principal, binding_id, body.link_pairs)
        counts = Counter(r["action"] for r in rows)
        preview_id = work_store.new_id()
        stamp = self.now()

        def store_preview(conn: sqlite3.Connection) -> None:
            self._manage(conn, principal, binding["project_id"])
            tstore.insert_preview(
                conn,
                {
                    "id": preview_id,
                    "binding_id": binding_id,
                    "kind": "initial_sync",
                    "actor_id": principal.user.user_id,
                    "input_fingerprint": digest,
                    "result_json": tstore.dumps(rows),
                    "counts_json": tstore.dumps(counts),
                    "created_at": stamp.isoformat(),
                    "expires_at": (stamp + timedelta(seconds=PREVIEW_TTL_SECONDS)).isoformat(),
                },
            )

        await asyncio.to_thread(self._write, store_preview)
        return {
            "preview_id": preview_id,
            "fingerprint": digest,
            "counts": dict(counts),
            "rows": rows,
            "note": "Ничего не копируется без явного выбора строк и подтверждения.",
        }

    async def apply_initial_sync(
        self, principal: WorkPrincipal, binding_id: str, body: ApplyRequest
    ) -> dict[str, Any]:
        preview = await asyncio.to_thread(self._read, lambda c: tstore.get_preview(c, body.preview_id))
        if (
            preview is None
            or preview["binding_id"] != binding_id
            or preview["actor_id"] != principal.user.user_id
        ):
            raise ApiError(404, "not_found", "Предпросмотр не найден.")
        if preview["applied_at"] is not None:
            raise ApiError(
                409, "stale_preview", "Этот предпросмотр уже применён.", {"reason": "already_applied"}
            )
        if datetime.fromisoformat(preview["expires_at"]) < self.now():
            raise ApiError(
                409, "stale_preview", "Предпросмотр устарел — повторите его.", {"reason": "expired"}
            )
        if body.fingerprint != preview["input_fingerprint"]:
            raise ApiError(
                409,
                "stale_preview",
                "Подтверждение не соответствует предпросмотру.",
                {"reason": "fingerprint"},
            )
        stored_pairs = [
            LinkPair(task_id=r["task_id"], remote_task_id=r["remote_task_id"])
            for r in tstore.loads(preview["result_json"], [])
            if r["side"] == "link"
        ]
        binding, rows, by_remote, digest = await self._compute_preview(principal, binding_id, stored_pairs)
        if digest != preview["input_fingerprint"]:
            raise ApiError(
                409,
                "stale_preview",
                "Данные изменились после предпросмотра — повторите его.",
                {"reason": "changed"},
            )
        selectable = {
            (
                r["action"],
                r.get("remote_task_id")
                if r["action"] == "create_local"
                else r.get("task_id")
                if r["action"] == "create_remote"
                else f"{r.get('task_id')}|{r.get('remote_task_id')}",
            )
            for r in rows
            if r.get("selectable")
        }
        wanted = (
            [("create_local", rid) for rid in body.create_local]
            + [("create_remote", tid) for tid in body.create_remote]
            + [("link_existing", f"{p.task_id}|{p.remote_task_id}") for p in body.link]
        )
        if len(set(wanted)) != len(wanted):
            raise ApiError(
                422,
                "invalid_selection",
                "Одна и та же строка выбрана несколько раз.",
                {"reason": "duplicate"},
            )
        refused = [w for w in wanted if w not in selectable]
        if refused:
            raise ApiError(
                422,
                "invalid_selection",
                "Выбраны строки, недоступные для этого действия.",
                {"rows": [f"{a}:{k}" for a, k in refused][:20]},
            )
        stamp = self._stamp()

        def apply(conn: sqlite3.Connection) -> dict[str, int]:
            self._manage(conn, principal, binding["project_id"])
            current = self._binding(conn, binding_id)
            if current["state"] != "draft" or current["version"] != binding["version"]:
                raise ApiError(
                    409,
                    "stale_preview",
                    "Привязка изменилась — повторите предпросмотр.",
                    {"reason": "binding"},
                )
            if not tstore.mark_preview_applied(conn, body.preview_id, stamp):
                raise ApiError(
                    409, "stale_preview", "Этот предпросмотр уже применён.", {"reason": "already_applied"}
                )
            project = work_store.get_project(conn, binding["project_id"])
            tz = project["timezone"] if project else "UTC"
            approved = {
                p["unit_type_id"]: (p, MappingProfile.model_validate_json(p["profile_json"]))
                for p in tstore.profiles_for_binding(conn, binding_id)
                if p["state"] == "approved"
            }
            create_profile = approved[binding["create_unit_type_id"]]
            stored_fields = frozenset(
                f for _, prof in approved.values() for f in referenced_remote_fields(prof)
            )
            for task_id in body.create_remote:
                task = work_store.get_task(conn, task_id)
                assert task is not None
                allowed = create_profile[1].synced(OUTBOUND)
                values = local_values(task)
                tstore.insert_outbox(
                    conn,
                    {
                        "created_at": stamp,
                        "connection_id": binding["connection_id"],
                        "binding_id": binding_id,
                        "project_id": binding["project_id"],
                        "task_id": task_id,
                        "task_version": int(task["version"]),
                        "operation": "create",
                        "fields_json": tstore.dumps(allowed),
                        "payload_json": tstore.dumps({k: values[k] for k in allowed}),
                        "correlation_id": body.preview_id,
                        "group_key": body.preview_id if len(body.create_remote) > 1 else None,
                        "actor_id": principal.user.user_id,
                        "profile_id": create_profile[0]["id"],
                        "state": "pending",
                        "next_attempt_at": stamp,
                    },
                )
            for remote_id in body.create_local:
                snap = by_remote[remote_id]
                tstore.insert_inbox(
                    conn,
                    {
                        "connection_id": binding["connection_id"],
                        "binding_id": binding_id,
                        "remote_space_id": snap.space_id,
                        "remote_task_id": snap.remote_task_id,
                        "remote_revision": snap.revision,
                        "snapshot_fingerprint": snap.redacted(stored_fields).fingerprint,
                        "event_identity": f"{binding_id}:{snap.remote_task_id}@initial:{body.preview_id}",
                        "source": "initial_import",
                        "kind": "snapshot",
                        "selected": 1,
                        "snapshot_json": bounded_snapshot(snap.redacted(stored_fields)),
                        "state": "pending",
                        "next_attempt_at": stamp,
                        "received_at": stamp,
                    },
                )
            for pair in body.link:
                self._manual_link(conn, binding, pair, by_remote[pair.remote_task_id], approved, tz, stamp)
            chosen = set(body.create_local) | {p.remote_task_id for p in body.link}
            ignored = 0
            for (
                row
            ) in rows:  # everything seen now and NOT selected stays outside the sync (no implicit import)
                if (
                    row["side"] == "remote"
                    and row["action"] != "skip"
                    and row["remote_task_id"] not in chosen
                ):
                    tstore.ignore_remote(
                        conn, binding_id, row["remote_task_id"], "not_selected_initial", stamp
                    )
                    ignored += 1
            tstore.update_binding(
                conn,
                binding_id,
                {
                    "state": "active",
                    "initial_preview_id": body.preview_id,
                    "activated_at": stamp,
                    "activated_by": principal.user.user_id,
                    "updated_at": stamp,
                    "updated_by": principal.user.user_id,
                    "version": int(binding["version"]) + 1,
                },
            )
            result = {
                "create_remote": len(body.create_remote),
                "create_local": len(body.create_local),
                "link_existing": len(body.link),
                "ignored_remote": ignored,
            }
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=binding["connection_id"],
                binding_id=binding_id,
                operation="initial_sync_applied",
                outcome="active",
                correlation_id=body.preview_id,
                details=result,
            )
            return result

        result = await asyncio.to_thread(self._write, apply)
        return {"binding_id": binding_id, "state": "active", **result}

    def _manual_link(
        self,
        conn: sqlite3.Connection,
        binding: sqlite3.Row,
        pair: LinkPair,
        snap: RemoteTaskSnapshot,
        approved: dict[str, tuple[sqlite3.Row, MappingProfile]],
        tz: str,
        stamp: str,
    ) -> None:
        """An operator's explicit pair (verified ids, never a title match): equal fields become the baseline, every
        differing field is a conflict for a person (no side wins by default)."""
        task = work_store.get_task(conn, pair.task_id)
        assert task is not None
        prow, profile = approved[snap.unit_type_id]
        conflicts, base_local, base_remote = baseline_conflicts(task, snap, profile, tz)
        link_id = work_store.new_id()
        tstore.insert_link(
            conn,
            {
                "id": link_id,
                "connection_id": binding["connection_id"],
                "binding_id": binding["id"],
                "project_id": binding["project_id"],
                "task_id": task["id"],
                "remote_space_id": snap.space_id,
                "remote_task_id": snap.remote_task_id,
                "remote_code": snap.remote_code,
                "unit_type_id": snap.unit_type_id,
                "origin": "manual_link",
                "profile_id": prow["id"],
                "sync_state": "conflict" if conflicts else "linked",
                "last_local_version": int(task["version"]),
                "last_remote_revision": snap.revision,
                "last_common_local_json": tstore.dumps(base_local),
                "last_common_remote_json": tstore.dumps(base_remote),
                "last_synced_at": stamp,
                "created_at": stamp,
                "updated_at": stamp,
            },
        )
        allowed = frozenset(f for _, prof in approved.values() for f in referenced_remote_fields(prof))
        tstore.put_snapshot(conn, link_id, bounded_snapshot(snap.redacted(allowed)), snap.fingerprint, stamp)
        for c in conflicts:
            tstore.open_conflict(
                conn,
                {
                    "connection_id": binding["connection_id"],
                    "binding_id": binding["id"],
                    "link_id": link_id,
                    "task_id": task["id"],
                    "remote_task_id": snap.remote_task_id,
                    "kind": "field_conflict",
                    "field": c.field,
                    "fields_json": tstore.dumps([c.to_dict()]),
                    "detail_json": tstore.dumps({"reason": "manual_link_no_common_history"}),
                    "created_at": stamp,
                },
            )

    # --- conflicts ------------------------------------------------------------------------------------------
    def conflicts(
        self, principal: WorkPrincipal, binding_id: str | None, state: str | None
    ) -> list[dict[str, Any]]:
        def load(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            if binding_id is not None:
                binding = self._binding(conn, binding_id)
                self._manage(conn, principal, binding["project_id"])
                ids = [binding_id]
            else:
                self._manage(conn, principal)
                ids = [
                    b["id"]
                    for c in tstore.list_connections(conn)
                    for b in tstore.bindings_for_connection(conn, c["id"])
                ]
            out = []
            for row in tstore.list_conflicts(conn, ids, state):
                task = work_store.get_task(conn, row["task_id"]) if row["task_id"] else None
                project = work_store.get_project(conn, task["project_id"]) if task else None
                link = tstore.get_link(conn, row["link_id"]) if row["link_id"] else None
                out.append(
                    {
                        "id": row["id"],
                        "kind": row["kind"],
                        "state": row["state"],
                        "field": row["field"],
                        "values": tstore.loads(row["fields_json"], []),
                        "detail": tstore.loads(row["detail_json"], {}),
                        "task_id": row["task_id"],
                        "task_key": f"{project['key']}-{task['number']}" if task and project else None,
                        "task_title": task["title"] if task else None,
                        "remote_task_id": row["remote_task_id"],
                        "remote_code": link["remote_code"] if link else None,
                        "binding_id": row["binding_id"],
                        "connection_id": row["connection_id"],
                        "created_at": row["created_at"],
                        "resolved_by": row["resolved_by"],
                        "resolved_at": row["resolved_at"],
                        "resolution": tstore.loads(row["resolution_json"], None),
                        "actions": _actions_for(row["kind"]),
                    }
                )
            return out

        return list(self._read(load))

    async def resolve_conflict(
        self, principal: WorkPrincipal, conflict_id: str, body: ResolveRequest
    ) -> dict[str, Any]:
        def load(conn: sqlite3.Connection) -> tuple[sqlite3.Row, sqlite3.Row, sqlite3.Row]:
            row = tstore.get_conflict(conn, conflict_id)
            if row is None:
                raise ApiError(404, "not_found", "Конфликт не найден.")
            binding, connection = self._binding_ctx(conn, principal, row["binding_id"])
            if row["link_id"]:
                link = tstore.get_link(conn, row["link_id"])
                if link is not None and link["binding_id"] != row["binding_id"]:
                    raise ApiError(
                        409,
                        "conflict",
                        "Конфликт относится к другой привязке.",
                        {"reason": "binding_mismatch"},
                    )
            return row, binding, connection

        row, binding, connection = await asyncio.to_thread(self._read, load)
        if row["state"] != "open":
            raise ApiError(409, "conflict", "Конфликт уже закрыт.", {"reason": f"conflict_{row['state']}"})
        if body.action not in _actions_for(row["kind"]):
            raise ApiError(
                422,
                "invalid_action",
                "Это действие не подходит для такого конфликта.",
                {"allowed": _actions_for(row["kind"])},
            )
        verified: RemoteTaskSnapshot | None = None
        if body.action == "link_remote":
            if not body.remote_task_id:
                raise ApiError(422, "invalid_action", "Укажите идентификатор задачи в тестовом трекере.")
            verified = await self._remote(self._port(connection).get_task(body.remote_task_id))
            if verified.space_id != binding["remote_space_id"]:
                raise ApiError(422, "invalid_action", "Задача находится в другом пространстве трекера.")
        validated: Any = _UNCHECKED
        if row["kind"] == "field_conflict" and body.action in ("keep_local", "keep_remote", "dismiss"):
            validated = await self._ensure_fresh(row, binding, connection)
        stamp = self._stamp()

        def resolve(conn: sqlite3.Connection) -> str | None:
            self._manage(conn, principal, binding["project_id"])
            current = tstore.get_conflict(conn, conflict_id)
            if current is None or current["state"] != "open":
                raise ApiError(409, "conflict", "Конфликт уже закрыт.", {"reason": "closed"})
            link = tstore.get_link(conn, row["link_id"]) if row["link_id"] else None
            if validated is not _UNCHECKED and link is not None and row["field"]:
                task_now = work_store.get_task(conn, link["task_id"])
                if task_now is None or local_values(task_now).get(str(row["field"])) != validated:
                    return "stale"  # the SKH value changed after the freshness check: refuse, never overwrite
            self._apply_resolution(conn, binding, row, link, body, verified, stamp)
            task_id = link["task_id"] if link is not None else row["task_id"]
            if task_id:
                # a decision acts on THIS item only (its own refused outbox items and fields), never on another item
                own_ids = list(tstore.loads(row["detail_json"], {}).get("outbox_ids") or [])
                if not own_ids and row["source_outbox_id"]:  # an item recorded before its ids were stored
                    own_ids = [str(row["source_outbox_id"])]
                if body.action == "dismiss" and link is not None:
                    self._accept_as_is(conn, binding, link, row, own_ids, stamp)
                # a decision never leaves the member's groups stuck; only a task that never reached the tracker leaves
                # its groups (and is sent alone once edited) — a linked member stays in, its group change never alone
                tstore.release_groups_of_task(
                    conn,
                    binding["connection_id"],
                    task_id,
                    stamp,
                    skip_ids=own_ids if body.action == "dismiss" and link is not None else (),
                    exclude_create=body.action == "dismiss" and link is None,
                    detach=body.action == "detach",
                )
            tstore.close_conflict(
                conn,
                conflict_id,
                "dismissed" if body.action == "dismiss" else "resolved",
                principal.user.user_id,
                stamp,
                {"action": body.action, "remote_task_id": body.remote_task_id},
            )
            if link is not None:
                SyncEngine._refresh_link(conn, link["id"])
            tstore.log_event(
                conn,
                at=stamp,
                actor_id=principal.user.user_id,
                connection_id=binding["connection_id"],
                binding_id=binding["id"],
                task_id=row["task_id"],
                remote_task_id=row["remote_task_id"],
                operation="conflict_resolved",
                outcome=body.action,
                details={"kind": row["kind"], "field": row["field"]},
            )
            return None

        outcome = await asyncio.to_thread(self._write, resolve)
        if outcome == "stale":
            await self._ensure_fresh(row, binding, connection)  # refreshes the shown values and raises 409
            raise ApiError(
                409, "stale_conflict", "Значения изменились с момента показа — проверьте их и решите снова."
            )
        return {
            "id": conflict_id,
            "state": "dismissed" if body.action == "dismiss" else "resolved",
            "action": body.action,
        }

    async def _ensure_fresh(self, row: sqlite3.Row, binding: sqlite3.Row, connection: sqlite3.Row) -> Any:
        """A field conflict is resolved only on the values the person saw: if either side changed meanwhile, the
        item is refreshed with the current values and the decision is refused (409) — never applied to unseen data.
        Returns the validated SKH value (re-checked inside the decision's transaction)."""

        def load(conn: sqlite3.Connection) -> tuple[Any, ...]:
            link = tstore.get_link(conn, row["link_id"]) if row["link_id"] else None
            task = work_store.get_task(conn, link["task_id"]) if link is not None else None
            found = (
                tstore.approved_profile(conn, binding["id"], link["unit_type_id"])
                if link is not None
                else None
            )
            project = work_store.get_project(conn, binding["project_id"])
            return link, task, found, project["timezone"] if project else "UTC"

        link, task, found, tz = await asyncio.to_thread(self._read, load)
        if link is None or task is None or found is None or not row["field"] or not link["remote_task_id"]:
            return _UNCHECKED
        snapshot = await self._remote(self._port(connection).get_task(link["remote_task_id"]))
        snapshot = snapshot.redacted(frozenset(referenced_remote_fields(found[1])))
        field_name = str(row["field"])
        local_now = local_values(task).get(field_name)
        remote_now = remote_raw(snapshot, found[1]).get(field_name)
        shown = (tstore.loads(row["fields_json"], []) or [{}])[0]
        if shown.get("local") == local_now and shown.get("remote") == remote_now:
            stamp = self._stamp()
            await asyncio.to_thread(
                self._write,
                lambda c: tstore.put_snapshot(
                    c, link["id"], bounded_snapshot(snapshot), snapshot.fingerprint, stamp
                ),
            )
            return local_now
        remote_as_local = project_inbound(snapshot, found[1], tz).values.get(field_name)
        refreshed = [
            {
                **shown,
                "field": field_name,
                "local": local_now,
                "remote": remote_now,
                "remote_as_local": remote_as_local,
            }
        ]

        def refresh(conn: sqlite3.Connection) -> None:
            tstore.update_conflict_values(conn, row["id"], tstore.dumps(refreshed))
            tstore.put_snapshot(
                conn, link["id"], bounded_snapshot(snapshot), snapshot.fingerprint, self._stamp()
            )

        await asyncio.to_thread(self._write, refresh)
        raise ApiError(
            409,
            "stale_conflict",
            "Значения изменились с момента показа — проверьте их и решите снова.",
            {"values": refreshed},
        )

    def _accept_as_is(
        self,
        conn: sqlite3.Connection,
        binding: sqlite3.Row,
        link: sqlite3.Row,
        row: sqlite3.Row,
        own_ids: list[str],
        stamp: str,
    ) -> None:
        """«Оставить как есть» on a linked task: the refused / conflicting fields are accepted as they are now (the
        last common SKH value = the current one), and the current version counts as synced — nothing is re-sent until
        one side changes again (no drift resend, no refusal loop)."""
        task = work_store.get_task(conn, link["task_id"])
        if task is None:
            return
        local = local_values(task)
        # only this item's own refused fields (a field conflict: only its field) — never another item's refusal
        fields = tstore.item_fields(conn, own_ids) if row["kind"] != "field_conflict" else set()
        if row["field"]:
            fields.add(str(row["field"]))
        fresh = tstore.get_link(conn, link["id"])
        assert fresh is not None
        base_local, _ = tstore.baseline(fresh)
        for name in fields:
            if name in local:
                base_local[name] = local[name]
        tstore.update_link(
            conn,
            link["id"],
            {
                "last_common_local_json": tstore.dumps(base_local),
                "last_local_version": int(task["version"]),
                "updated_at": stamp,
            },
        )

    def _apply_resolution(
        self,
        conn: sqlite3.Connection,
        binding: sqlite3.Row,
        row: sqlite3.Row,
        link: sqlite3.Row | None,
        body: ResolveRequest,
        verified: RemoteTaskSnapshot | None,
        stamp: str,
    ) -> None:
        field_name = row["field"]
        if body.action in ("keep_local", "keep_remote", "dismiss") and link is not None and field_name:
            task = work_store.get_task(conn, link["task_id"])
            snap_row = tstore.get_snapshot(conn, link["id"])
            profile = tstore.approved_profile(conn, binding["id"], link["unit_type_id"])
            if task is not None and snap_row is not None and profile is not None:
                snapshot = RemoteTaskSnapshot.from_dict(tstore.loads(snap_row["snapshot_json"], {}))
                local = local_values(task).get(field_name)
                remote = remote_raw(snapshot, profile[1]).get(field_name)
                base_local, base_remote = tstore.baseline(link)
                if body.action == "keep_local":  # the SKH value wins: the next tick sends it
                    base_local[field_name], base_remote[field_name] = RESOLUTION_MARK, remote
                elif body.action == "keep_remote":  # the tracker value wins: re-read and apply it inbound
                    base_local[field_name], base_remote[field_name] = local, RESOLUTION_MARK
                else:  # accept both as they are: nothing moves until one side changes again
                    base_local[field_name], base_remote[field_name] = local, remote
                tstore.update_link(
                    conn,
                    link["id"],
                    {
                        "last_common_local_json": tstore.dumps(base_local),
                        "last_common_remote_json": tstore.dumps(base_remote),
                        "updated_at": stamp,
                    },
                )
        inbound_origin = row["source_inbox_id"] is not None  # retry the side the problem came from
        if (
            body.action == "keep_local" or (body.action == "retry" and not inbound_origin)
        ) and link is not None:
            self._requeue_outbound(conn, binding, link, stamp, field_name if body.action == "retry" else None)
        if (body.action == "keep_remote" or (body.action == "retry" and inbound_origin)) and (
            link is not None or row["remote_task_id"]
        ):
            remote_id = link["remote_task_id"] if link is not None else row["remote_task_id"]
            if remote_id:
                for item in conn.execute(
                    "SELECT id FROM tracker_inbox WHERE connection_id = ? AND binding_id = ? AND remote_task_id = ? "
                    "AND state IN ('needs_mapping', 'conflict', 'blocked', 'dead')",
                    (binding["connection_id"], binding["id"], remote_id),
                ):
                    tstore.set_inbox(
                        conn, item["id"], {"state": "pending", "attempts": 0, "next_attempt_at": stamp}
                    )
                if True:  # always re-read: a retried / kept remote value must be the CURRENT one
                    tstore.insert_inbox(
                        conn,
                        {
                            "connection_id": binding["connection_id"],
                            "binding_id": binding["id"],
                            "remote_space_id": binding["remote_space_id"],
                            "remote_task_id": remote_id,
                            "event_identity": f"{remote_id}@resync:{row['id']}",
                            "source": "resync",
                            "kind": "snapshot",
                            "snapshot_json": None,
                            "state": "pending",
                            "next_attempt_at": stamp,
                            "received_at": stamp,
                        },
                    )
        if body.action == "detach" and link is not None:
            tstore.update_link(conn, link["id"], {"sync_state": "detached", "updated_at": stamp})
        if body.action == "link_remote" and link is not None and verified is not None:
            if tstore.link_for_remote_any(conn, binding["connection_id"], verified.remote_task_id):
                raise ApiError(409, "conflict", "Эта задача трекера уже связана с другой задачей SKH.")
            found = tstore.approved_profile(conn, binding["id"], verified.unit_type_id)
            task = work_store.get_task(conn, link["task_id"])
            project = work_store.get_project(conn, binding["project_id"])
            if found is None or task is None:
                raise ApiError(422, "invalid_action", "Для типа этой задачи трекера нет одобренного профиля.")
            conflicts, base_local, base_remote = baseline_conflicts(
                task, verified, found[1], project["timezone"] if project else "UTC"
            )
            tstore.update_link(
                conn,
                link["id"],
                {
                    "remote_task_id": verified.remote_task_id,
                    "remote_code": verified.remote_code,
                    "unit_type_id": verified.unit_type_id,
                    "sync_state": "conflict" if conflicts else "linked",
                    "last_remote_revision": verified.revision,
                    "last_common_local_json": tstore.dumps(base_local),
                    "last_common_remote_json": tstore.dumps(base_remote),
                    "updated_at": stamp,
                },
            )
            allowed = frozenset(referenced_remote_fields(found[1]))
            tstore.put_snapshot(
                conn, link["id"], bounded_snapshot(verified.redacted(allowed)), verified.fingerprint, stamp
            )
            for c in conflicts:
                tstore.open_conflict(
                    conn,
                    {
                        "connection_id": binding["connection_id"],
                        "binding_id": binding["id"],
                        "link_id": link["id"],
                        "task_id": link["task_id"],
                        "remote_task_id": verified.remote_task_id,
                        "kind": "field_conflict",
                        "field": c.field,
                        "fields_json": tstore.dumps([c.to_dict()]),
                        "detail_json": tstore.dumps({"reason": "operator_link_no_common_history"}),
                        "created_at": stamp,
                    },
                )
            self._requeue_outbound(conn, binding, link, stamp, None)
        if body.action == "confirm_not_created" and link is not None:
            # the operator asserts the remote object does not exist: a NEW create (new operation key) is allowed
            items = tstore.outbox_items(conn, binding["connection_id"], link["task_id"], ["blocked"])
            tstore.delete_link(conn, link["id"])
            tstore.set_outbox(
                conn, [i["id"] for i in items], {"state": "pending", "attempts": 0, "next_attempt_at": stamp}
            )
        if body.action in ("link_remote", "confirm_not_created"):
            tstore.release_held_imports(conn, binding["id"], stamp)
        if (
            row["kind"]
            in (
                "validation_error",
                "mapping_required",
                "loss_requires_decision",
                "dead_letter",
                "permission_denied",
            )
            and body.action == "retry"
            and link is None
            and row["task_id"]
        ):
            # a create that never reached the tracker: queue it again with the current profile
            items = tstore.outbox_items(conn, binding["connection_id"], row["task_id"], ["blocked", "dead"])
            tstore.set_outbox(
                conn, [i["id"] for i in items], {"state": "pending", "attempts": 0, "next_attempt_at": stamp}
            )

    @staticmethod
    def _requeue_outbound(
        conn: sqlite3.Connection, binding: sqlite3.Row, link: sqlite3.Row, stamp: str, field_name: str | None
    ) -> None:
        items = tstore.outbox_items(conn, binding["connection_id"], link["task_id"], ["blocked", "dead"])
        tstore.set_outbox(
            conn, [i["id"] for i in items], {"state": "pending", "attempts": 0, "next_attempt_at": stamp}
        )
        if field_name is not None:  # retry: let the field be planned again against the current remote state
            fresh = tstore.get_link(conn, link["id"])
            assert fresh is not None
            base_local, _ = tstore.baseline(fresh)
            base_local[field_name] = RESOLUTION_MARK
            tstore.update_link(conn, link["id"], {"last_common_local_json": tstore.dumps(base_local)})
        task = work_store.get_task(conn, link["task_id"])
        if task is not None:
            tstore.insert_outbox(
                conn,
                {
                    "created_at": stamp,
                    "connection_id": binding["connection_id"],
                    "binding_id": binding["id"],
                    "project_id": binding["project_id"],
                    "task_id": task["id"],
                    "task_version": int(task["version"]),
                    "operation": "update",
                    "fields_json": tstore.dumps([field_name] if field_name else []),
                    "payload_json": "{}",
                    "correlation_id": f"resolution:{stamp}",
                    "actor_id": "system:tracker-sync",
                    "state": "pending",
                    "next_attempt_at": stamp,
                },
            )

    # --- links, badges, manual sync ------------------------------------------------------------------------------
    def task_badges(self, principal: WorkPrincipal, task_id: str) -> list[dict[str, Any]]:
        """For the task card: the remote code and a generic state; details only for someone who may manage."""
        task = self.work.get_task(principal, task_id)  # the reader's own visibility check
        can_manage = self._can_manage(
            principal, task.project_id
        )  # raw remote fields: managers of THIS project

        def load(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            out = []
            for link in tstore.links_for_task(conn, task.id):
                connection = tstore.get_connection(conn, link["connection_id"])
                if connection is None:
                    continue
                cls = FAKE_ADAPTERS.get(connection["adapter_id"])
                item: dict[str, Any] = {
                    "connection_title": connection["title"],
                    "adapter_label": cls.label if cls else FAKE_LABEL,
                    "fake_only": True,
                    "remote_code": link["remote_code"],
                    "remote_url": link["remote_url"],
                    "sync_state": link["sync_state"],
                    "last_synced_at": link["last_synced_at"],
                }
                if can_manage:
                    item["open_conflicts"] = len(tstore.open_conflicts_for_link(conn, link["id"]))
                    snap = tstore.get_snapshot(conn, link["id"])
                    if snap is not None:
                        data = tstore.loads(snap["snapshot_json"], {})
                        item["remote_state"] = data.get("state")
                        item["remote_fields"] = {
                            k: v
                            for k, v in (data.get("fields") or {}).items()
                            if isinstance(v, str | int | float | None)
                        }
                out.append(item)
            return out

        return list(self._read(load))

    def links(self, principal: WorkPrincipal, binding_id: str) -> list[dict[str, Any]]:
        def load(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            binding = self._binding(conn, binding_id)
            self._manage(conn, principal, binding["project_id"])
            project = work_store.get_project(conn, binding["project_id"])
            out = []
            for link in tstore.links_for_binding(conn, binding_id):
                task = work_store.get_task(conn, link["task_id"])
                out.append(
                    {
                        "id": link["id"],
                        "task_id": link["task_id"],
                        "task_key": f"{project['key']}-{task['number']}" if task and project else None,
                        "title": task["title"] if task else None,
                        "remote_task_id": link["remote_task_id"],
                        "remote_code": link["remote_code"],
                        "origin": link["origin"],
                        "sync_state": link["sync_state"],
                        "last_synced_at": link["last_synced_at"],
                    }
                )
            return out

        return list(self._read(load))

    async def sync_now(self, principal: WorkPrincipal, connection_id: str) -> TickReport:
        await asyncio.to_thread(self._read, lambda c: self._checked(c, principal, connection_id))
        return await self.engine.tick(connection_id)

    def history(self, principal: WorkPrincipal, task_id: str) -> list[dict[str, Any]]:
        task = self.work.get_task(principal, task_id)

        def load(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            self._manage(conn, principal, task.project_id)
            return [
                {
                    "at": r["at"],
                    "actor_id": r["actor_id"],
                    "operation": r["operation"],
                    "outcome": r["outcome"],
                    "details": tstore.loads(r["details_json"], {}),
                }
                for r in tstore.events_for_task(conn, task.id)
            ]

        return list(self._read(load))


def _actions_for(kind: str) -> list[str]:
    return {
        "field_conflict": ["keep_local", "keep_remote", "dismiss"],
        "remote_create_uncertain": ["link_remote", "confirm_not_created"],
        "external_missing": ["detach", "dismiss"],
        "remote_moved": ["detach", "dismiss"],
        "local_archived": ["detach", "dismiss"],
        "schema_changed": [],  # resolved by approving a new profile version
    }.get(kind, ["retry", "dismiss"])


__all__ = [
    "INBOUND",
    "ApplyRequest",
    "BindingCreate",
    "ConnectionCreate",
    "FakeRegistry",
    "LinkPair",
    "PreviewRequest",
    "ProfileCreate",
    "ResolveRequest",
    "TrackerAdminService",
]
