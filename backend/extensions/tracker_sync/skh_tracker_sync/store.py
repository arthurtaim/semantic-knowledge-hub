"""SQL of the M11 tracker tables in work.sqlite3 (migration v5). Plain functions over a connection the caller holds
inside `WorkDatabase.read()` / `.write()` — so the observer, the engine and the admin service compose them into ONE
transaction. Portable SQL only (no JSON1, no `INSERT OR REPLACE`); JSON is stored as TEXT and parsed in Python."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from app.work.store import new_id
from skh_tracker_sync.profile import MappingProfile

Row = sqlite3.Row


class LeaseLost(RuntimeError):
    """The worker's lease expired or was taken over: its writes must not commit (fencing)."""


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def loads(value: str | None, default: Any = None) -> Any:
    return default if value is None else json.loads(value)


def _insert(conn: sqlite3.Connection, table: str, row: Mapping[str, Any]) -> None:
    columns = ", ".join(row)
    placeholders = ", ".join(f":{k}" for k in row)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", dict(row))  # noqa: S608 - fixed names


def _update(conn: sqlite3.Connection, table: str, key: str, value: str, fields: Mapping[str, Any]) -> int:
    assignments = ", ".join(f"{name} = :{name}" for name in fields)
    cursor = conn.execute(
        f"UPDATE {table} SET {assignments} WHERE {key} = :_key",  # noqa: S608 - fixed names
        {**fields, "_key": value},
    )
    return int(cursor.rowcount)


# --- connections / bindings / profiles -------------------------------------------------------------------------
def insert_connection(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    _insert(conn, "tracker_connections", row)


def get_connection(conn: sqlite3.Connection, connection_id: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_connections WHERE id = ?", (connection_id,)
    ).fetchone()
    return row


def list_connections(conn: sqlite3.Connection) -> list[Row]:
    return list(conn.execute("SELECT * FROM tracker_connections ORDER BY created_at, id"))


def update_connection(conn: sqlite3.Connection, connection_id: str, fields: Mapping[str, Any]) -> int:
    return _update(conn, "tracker_connections", "id", connection_id, fields)


def insert_binding(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    _insert(conn, "tracker_project_bindings", row)


def get_binding(conn: sqlite3.Connection, binding_id: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_project_bindings WHERE id = ?", (binding_id,)
    ).fetchone()
    return row


def bindings_for_project(conn: sqlite3.Connection, project_id: str, states: Iterable[str]) -> list[Row]:
    wanted = list(states)
    marks = ", ".join("?" for _ in wanted)
    sql = (
        "SELECT b.* FROM tracker_project_bindings b JOIN tracker_connections c ON c.id = b.connection_id "  # noqa: S608
        f"WHERE b.project_id = ? AND b.state IN ({marks}) AND c.state <> 'disabled' "
        "AND c.mode <> 'disabled' ORDER BY b.created_at, b.id"
    )
    return list(conn.execute(sql, (project_id, *wanted)))


def bindings_for_connection(conn: sqlite3.Connection, connection_id: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_project_bindings WHERE connection_id = ? ORDER BY created_at, id",
            (connection_id,),
        )
    )


def binding_for(conn: sqlite3.Connection, connection_id: str, project_id: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_project_bindings WHERE connection_id = ? AND project_id = ?",
        (connection_id, project_id),
    ).fetchone()
    return row


def update_binding(conn: sqlite3.Connection, binding_id: str, fields: Mapping[str, Any]) -> int:
    return _update(conn, "tracker_project_bindings", "id", binding_id, fields)


def insert_profile(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    _insert(conn, "tracker_mapping_profiles", row)


def get_profile_row(conn: sqlite3.Connection, profile_id: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_mapping_profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    return row


def approved_profile(
    conn: sqlite3.Connection, binding_id: str, unit_type_id: str | None
) -> tuple[Row, MappingProfile] | None:
    if unit_type_id is None:
        return None
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_mapping_profiles WHERE binding_id = ? AND unit_type_id = ? AND state = 'approved'",
        (binding_id, unit_type_id),
    ).fetchone()
    if row is None:
        return None
    return row, MappingProfile.model_validate_json(row["profile_json"])


def profiles_for_binding(conn: sqlite3.Connection, binding_id: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_mapping_profiles WHERE binding_id = ? ORDER BY unit_type_id, version",
            (binding_id,),
        )
    )


def next_profile_version(conn: sqlite3.Connection, binding_id: str, unit_type_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM tracker_mapping_profiles WHERE binding_id = ? AND unit_type_id = ?",
        (binding_id, unit_type_id),
    ).fetchone()
    return int(row[0]) + 1


def update_profile(conn: sqlite3.Connection, profile_id: str, fields: Mapping[str, Any]) -> int:
    return _update(conn, "tracker_mapping_profiles", "id", profile_id, fields)


# --- links -----------------------------------------------------------------------------------------------------
def insert_link(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    _insert(conn, "tracker_task_links", row)


def get_link(conn: sqlite3.Connection, link_id: str) -> Row | None:
    row: Row | None = conn.execute("SELECT * FROM tracker_task_links WHERE id = ?", (link_id,)).fetchone()
    return row


def link_for_task(conn: sqlite3.Connection, connection_id: str, task_id: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_task_links WHERE connection_id = ? AND task_id = ?", (connection_id, task_id)
    ).fetchone()
    return row


def link_for_remote(
    conn: sqlite3.Connection, connection_id: str, space_id: str, remote_task_id: str
) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_task_links WHERE connection_id = ? AND remote_space_id = ? AND remote_task_id = ?",
        (connection_id, space_id, remote_task_id),
    ).fetchone()
    return row


def link_for_remote_any(conn: sqlite3.Connection, connection_id: str, remote_task_id: str) -> Row | None:
    """The link of a remote task in ANY binding / space of the connection (a moved task keeps its link)."""
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_task_links WHERE connection_id = ? AND remote_task_id = ? ORDER BY created_at LIMIT 1",
        (connection_id, remote_task_id),
    ).fetchone()
    return row


def links_for_binding(conn: sqlite3.Connection, binding_id: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_task_links WHERE binding_id = ? ORDER BY created_at", (binding_id,)
        )
    )


def links_for_task(conn: sqlite3.Connection, task_id: str) -> list[Row]:
    return list(
        conn.execute("SELECT * FROM tracker_task_links WHERE task_id = ? ORDER BY created_at", (task_id,))
    )


def update_link(conn: sqlite3.Connection, link_id: str, fields: Mapping[str, Any]) -> int:
    return _update(conn, "tracker_task_links", "id", link_id, {**fields})


def delete_link(conn: sqlite3.Connection, link_id: str) -> None:
    conn.execute("DELETE FROM tracker_remote_snapshots WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM tracker_task_links WHERE id = ?", (link_id,))


def baseline(link: Row) -> tuple[dict[str, Any], dict[str, Any]]:
    return loads(link["last_common_local_json"], {}), loads(link["last_common_remote_json"], {})


def merge_baseline(
    link: Row, local: Mapping[str, Any], remote: Mapping[str, Any], fields: Iterable[str]
) -> tuple[str, str]:
    base_local, base_remote = baseline(link)
    for name in fields:
        base_local[name] = local.get(name)
        base_remote[name] = remote.get(name)
    return dumps(base_local), dumps(base_remote)


def put_snapshot(
    conn: sqlite3.Connection, link_id: str, snapshot_json: str, fingerprint: str, at: str
) -> None:
    conn.execute(
        "INSERT INTO tracker_remote_snapshots (link_id, snapshot_json, fingerprint, fetched_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (link_id) DO UPDATE SET snapshot_json = excluded.snapshot_json, "
        "fingerprint = excluded.fingerprint, fetched_at = excluded.fetched_at",
        (link_id, snapshot_json, fingerprint, at),
    )


def get_snapshot(conn: sqlite3.Connection, link_id: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_remote_snapshots WHERE link_id = ?", (link_id,)
    ).fetchone()
    return row


# --- outbox ----------------------------------------------------------------------------------------------------
def insert_outbox(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    _insert(conn, "work_sync_outbox", {"id": new_id(), **row})


def waiting_outbox_payload(
    conn: sqlite3.Connection, connection_id: str, task_id: str
) -> dict[str, Any] | None:
    """The payload of the newest item still WAITING to be sent (pending / in flight / blocked). Sent items do not
    count: a later return to an earlier value must be sent again."""
    row = conn.execute(
        "SELECT payload_json FROM work_sync_outbox WHERE connection_id = ? AND task_id = ? "
        "AND (state IN ('pending', 'in_flight') OR (state = 'blocked' AND last_error_code = 'group_preflight_failed')) "
        "ORDER BY seq DESC LIMIT 1",
        (connection_id, task_id),
    ).fetchone()
    return None if row is None else dict(loads(row["payload_json"], {}))


def has_waiting_create(conn: sqlite3.Connection, connection_id: str, task_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM work_sync_outbox WHERE connection_id = ? AND task_id = ? AND operation = 'create' "
        "AND (state IN ('pending', 'in_flight') OR (state = 'blocked' AND last_error_code = 'group_preflight_failed'))",
        (connection_id, task_id),
    ).fetchone()
    return row is not None


GROUP_BLOCKED = "group_preflight_failed"


def _waiting_groups(conn: sqlite3.Connection, connection_id: str, task_id: str) -> list[str]:
    out = []
    for row in conn.execute(
        "SELECT group_key, MIN(seq) AS first FROM work_sync_outbox WHERE connection_id = ? AND task_id = ? "
        "AND group_key IS NOT NULL AND state IN ('pending', 'blocked', 'dead') "
        "GROUP BY group_key ORDER BY first",
        (connection_id, task_id),
    ):
        size = conn.execute(
            "SELECT COUNT(DISTINCT task_id) FROM work_sync_outbox WHERE connection_id = ? AND group_key = ?",
            (connection_id, row["group_key"]),
        ).fetchone()[0]
        if int(size) >= 2:
            out.append(str(row["group_key"]))
    return out


def outbox_group_component(conn: sqlite3.Connection, connection_id: str, task_id: str) -> list[str] | None:
    """Every waiting group connected to this task through shared members (G1 = {T1, T2} and G2 = {T2, T3} are ONE
    unit): checked and sent together, so one failing member holds all of them."""
    keys = _waiting_groups(conn, connection_id, task_id)
    if not keys:
        return None
    seen_keys: list[str] = []
    seen_tasks: set[str] = {task_id}
    queue = list(keys)
    while queue:
        key = queue.pop(0)
        if key in seen_keys:
            continue
        seen_keys.append(key)
        for member in {
            r["task_id"]
            for r in group_items(conn, connection_id, key)
            if r["state"] in ("pending", "blocked", "dead")
        } - seen_tasks:
            seen_tasks.add(member)
            queue.extend(k for k in _waiting_groups(conn, connection_id, member) if k not in seen_keys)
    return seen_keys


def release_groups_of_task(
    conn: sqlite3.Connection,
    connection_id: str,
    task_id: str,
    at: str,
    *,
    skip_ids: Iterable[str] = (),
    exclude_create: bool = False,
    detach: bool = False,
) -> None:
    """After a person's decision on ONE item of a task (never more than that item):
    - `skip_ids`: exactly the refused items that item is about are closed (accepted as they are);
    - `exclude_create`: a task that never reached the tracker leaves its groups; its create waits, outside any group,
      until the task is edited again (then it is sent on its own) — never lost, never sent with the unit;
    - `detach`: the link is detached, so every waiting / refused item of the task is closed.
    Then every item held for the task's groups is released, so the rest of the unit is checked again."""
    keys = [
        r["group_key"]
        for r in conn.execute(
            "SELECT DISTINCT group_key FROM work_sync_outbox WHERE connection_id = ? AND task_id = ? "
            "AND group_key IS NOT NULL",
            (connection_id, task_id),
        )
    ]
    for item_id in skip_ids:
        conn.execute(
            "UPDATE work_sync_outbox SET state = 'skipped', last_error_code = 'dismissed_by_operator', done_at = ? "
            "WHERE id = ? AND connection_id = ? AND task_id = ? AND state IN ('blocked', 'dead')",
            (at, item_id, connection_id, task_id),
        )
    if exclude_create:
        conn.execute(
            "UPDATE work_sync_outbox SET state = 'blocked', last_error_code = 'excluded_from_group', group_key = NULL "
            "WHERE connection_id = ? AND task_id = ? AND operation = 'create' AND state IN ('pending', 'blocked', 'dead')",
            (connection_id, task_id),
        )
    if detach:
        conn.execute(
            "UPDATE work_sync_outbox SET state = 'skipped', last_error_code = 'detached', done_at = ? "
            "WHERE connection_id = ? AND task_id = ? AND state IN ('pending', 'blocked', 'dead')",
            (at, connection_id, task_id),
        )
    for key in keys:
        conn.execute(
            "UPDATE work_sync_outbox SET state = 'pending', next_attempt_at = ?, last_error_code = NULL "
            "WHERE connection_id = ? AND group_key = ? AND state = 'blocked' AND last_error_code = ?",
            (at, connection_id, key, GROUP_BLOCKED),
        )


def revive_excluded_create(conn: sqlite3.Connection, connection_id: str, task_id: str, at: str) -> bool:
    """A task excluded from its group by «Оставить как есть» is edited again: its create is sent on its own."""
    cursor = conn.execute(
        "UPDATE work_sync_outbox SET state = 'pending', next_attempt_at = ?, last_error_code = NULL, attempts = 0 "
        "WHERE connection_id = ? AND task_id = ? AND operation = 'create' AND state = 'blocked' "
        "AND last_error_code = 'excluded_from_group'",
        (at, connection_id, task_id),
    )
    return cursor.rowcount > 0


def item_fields(conn: sqlite3.Connection, item_ids: Iterable[str]) -> set[str]:
    names: set[str] = set()
    for item_id in item_ids:
        row = conn.execute("SELECT fields_json FROM work_sync_outbox WHERE id = ?", (item_id,)).fetchone()
        if row is not None:
            names.update(loads(row["fields_json"], []))
    return names


def group_items(conn: sqlite3.Connection, connection_id: str, group_key: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM work_sync_outbox WHERE connection_id = ? AND group_key = ? ORDER BY seq",
            (connection_id, group_key),
        )
    )


def group_summaries(
    conn: sqlite3.Connection, connection_id: str, binding_ids: Iterable[str] | None = None
) -> list[dict[str, Any]]:
    """Unfinished multi-task groups: total tasks, completed (every item sent), blocked, waiting."""
    out: list[dict[str, Any]] = []
    keys = conn.execute(
        "SELECT group_key, MIN(created_at) AS first, MIN(binding_id) AS binding FROM work_sync_outbox "
        "WHERE connection_id = ? AND group_key IS NOT NULL GROUP BY group_key HAVING COUNT(DISTINCT task_id) >= 2 "
        "ORDER BY first",
        (connection_id,),
    ).fetchall()
    visible = None if binding_ids is None else set(binding_ids)
    for key in keys:
        if visible is not None and key["binding"] not in visible:
            continue
        per_task: dict[str, list[str]] = {}
        for item in group_items(conn, connection_id, key["group_key"]):
            per_task.setdefault(item["task_id"], []).append(item["state"])
        completed = sum(1 for states in per_task.values() if all(s in ("done", "skipped") for s in states))
        if completed == len(per_task):
            continue
        out.append(
            {
                "group_key": key["group_key"],
                "total": len(per_task),
                "completed": completed,
                "blocked": sum(1 for states in per_task.values() if "blocked" in states or "dead" in states),
                "waiting": sum(
                    1 for states in per_task.values() if "pending" in states or "in_flight" in states
                ),
                "since": key["first"],
            }
        )
    return out


def ready_outbox_tasks(conn: sqlite3.Connection, connection_id: str, now: str, limit: int) -> list[str]:
    """Tasks with at least one pending item due now, oldest first."""
    rows = conn.execute(
        "SELECT task_id, MIN(seq) AS first FROM work_sync_outbox WHERE connection_id = ? AND state = 'pending' "
        "AND next_attempt_at <= ? GROUP BY task_id ORDER BY first LIMIT ?",
        (connection_id, now, limit),
    )
    return [str(r["task_id"]) for r in rows]


def outbox_items(
    conn: sqlite3.Connection, connection_id: str, task_id: str, states: Iterable[str]
) -> list[Row]:
    wanted = list(states)
    marks = ", ".join("?" for _ in wanted)
    return list(
        conn.execute(
            f"SELECT * FROM work_sync_outbox WHERE connection_id = ? AND task_id = ? AND state IN ({marks}) "  # noqa: S608
            "ORDER BY seq",
            (connection_id, task_id, *wanted),
        )
    )


def set_outbox(conn: sqlite3.Connection, ids: Iterable[str], fields: Mapping[str, Any]) -> None:
    for item_id in ids:
        _update(conn, "work_sync_outbox", "id", item_id, fields)


def orphaned_in_flight(conn: sqlite3.Connection, connection_id: str, token: int) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM work_sync_outbox WHERE connection_id = ? AND state = 'in_flight' "
            "AND (lease_token IS NULL OR lease_token <> ?) ORDER BY seq",
            (connection_id, token),
        )
    )


def _binding_filter(binding_ids: Iterable[str] | None) -> tuple[str, list[str]]:
    if binding_ids is None:
        return "", []
    wanted = list(binding_ids) or [""]
    return f" AND binding_id IN ({', '.join('?' for _ in wanted)})", wanted


def outbox_depth(
    conn: sqlite3.Connection, connection_id: str, binding_ids: Iterable[str] | None = None
) -> int:
    where, params = _binding_filter(binding_ids)
    row = conn.execute(
        "SELECT COUNT(*) FROM work_sync_outbox WHERE connection_id = ? AND state IN ('pending', 'in_flight')"  # noqa: S608
        + where,
        (connection_id, *params),
    ).fetchone()
    return int(row[0])


# --- inbox / checkpoints / ignored -----------------------------------------------------------------------------
def insert_inbox(conn: sqlite3.Connection, row: Mapping[str, Any]) -> bool:
    """False when the same event (connection, identity) is already stored: a redelivery has no side effect."""
    columns = {"id": new_id(), **row}
    names = ", ".join(columns)
    marks = ", ".join(f":{k}" for k in columns)
    cursor = conn.execute(
        f"INSERT INTO tracker_inbox ({names}) VALUES ({marks}) ON CONFLICT DO NOTHING",  # noqa: S608
        columns,
    )
    return cursor.rowcount == 1


def ready_inbox(conn: sqlite3.Connection, connection_id: str, now: str, limit: int) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_inbox WHERE connection_id = ? AND state = 'pending' AND next_attempt_at <= ? "
            "ORDER BY seq LIMIT ?",
            (connection_id, now, limit),
        )
    )


def pending_inbox_for_remote(conn: sqlite3.Connection, connection_id: str, remote_task_id: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_inbox WHERE connection_id = ? AND remote_task_id = ? AND state = 'pending' "
            "ORDER BY seq",
            (connection_id, remote_task_id),
        )
    )


def uncertain_creates(conn: sqlite3.Connection, binding_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM tracker_task_links WHERE binding_id = ? "
        "AND sync_state IN ('create_pending', 'needs_reconciliation')",
        (binding_id,),
    ).fetchone()
    return int(row[0])


def release_held_imports(conn: sqlite3.Connection, binding_id: str, at: str) -> None:
    """After a reconciliation: inbound events held back because of an uncertain create are evaluated again."""
    if uncertain_creates(conn, binding_id):
        return
    conn.execute(
        "UPDATE tracker_inbox SET state = 'pending', next_attempt_at = ? WHERE binding_id = ? AND state = 'blocked' "
        "AND result_code = 'held_uncertain_create'",
        (at, binding_id),
    )


def latest_inbox_fingerprint(
    conn: sqlite3.Connection, connection_id: str, binding_id: str, remote_task_id: str
) -> str | None:
    row = conn.execute(
        "SELECT snapshot_fingerprint FROM tracker_inbox WHERE connection_id = ? AND binding_id = ? "
        "AND remote_task_id = ? ORDER BY seq DESC LIMIT 1",
        (connection_id, binding_id, remote_task_id),
    ).fetchone()
    return None if row is None else row["snapshot_fingerprint"]


def purge_processed(conn: sqlite3.Connection, connection_id: str, cutoff: str) -> None:
    """Retention: sent outbox items are deleted (the history is `tracker_sync_events`); processed inbox rows keep
    their identity and fingerprint (deduplication) but lose the stored snapshot."""
    conn.execute(
        "DELETE FROM work_sync_outbox WHERE connection_id = ? AND state IN ('done', 'skipped') AND done_at < ?",
        (connection_id, cutoff),
    )
    conn.execute(
        "UPDATE tracker_inbox SET snapshot_json = NULL WHERE connection_id = ? AND state IN ('applied', 'no_change') "
        "AND processed_at < ? AND snapshot_json IS NOT NULL",
        (connection_id, cutoff),
    )


def get_inbox(conn: sqlite3.Connection, inbox_id: str) -> Row | None:
    row: Row | None = conn.execute("SELECT * FROM tracker_inbox WHERE id = ?", (inbox_id,)).fetchone()
    return row


def set_inbox(conn: sqlite3.Connection, inbox_id: str, fields: Mapping[str, Any]) -> int:
    return _update(conn, "tracker_inbox", "id", inbox_id, fields)


def get_checkpoint(conn: sqlite3.Connection, binding_id: str, scope_key: str) -> Row | None:
    row: Row | None = conn.execute(
        "SELECT * FROM tracker_checkpoints WHERE binding_id = ? AND scope_key = ?", (binding_id, scope_key)
    ).fetchone()
    return row


def put_checkpoint(
    conn: sqlite3.Connection,
    binding_id: str,
    scope_key: str,
    mode: str,
    cursor: str | None,
    generation: int,
    at: str,
) -> None:
    conn.execute(
        "INSERT INTO tracker_checkpoints (binding_id, scope_key, mode, cursor, scan_generation, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (binding_id, scope_key) DO UPDATE SET mode = excluded.mode, "
        "cursor = excluded.cursor, scan_generation = excluded.scan_generation, updated_at = excluded.updated_at",
        (binding_id, scope_key, mode, cursor, generation, at),
    )


def ignore_remote(
    conn: sqlite3.Connection, binding_id: str, remote_task_id: str, reason: str, at: str
) -> None:
    conn.execute(
        "INSERT INTO tracker_ignored_remote (binding_id, remote_task_id, reason, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT DO NOTHING",
        (binding_id, remote_task_id, reason, at),
    )


def is_ignored(conn: sqlite3.Connection, binding_id: str, remote_task_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM tracker_ignored_remote WHERE binding_id = ? AND remote_task_id = ?",
        (binding_id, remote_task_id),
    ).fetchone()
    return row is not None


def unignore_remote(conn: sqlite3.Connection, binding_id: str, remote_task_id: str) -> None:
    conn.execute(
        "DELETE FROM tracker_ignored_remote WHERE binding_id = ? AND remote_task_id = ?",
        (binding_id, remote_task_id),
    )


# --- conflicts (everything that needs a person) ----------------------------------------------------------------
def open_conflict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> bool:
    """Opens an item unless the same one (binding, link/remote, kind, field) is already open."""
    columns = {"id": new_id(), "state": "open", **row}
    names = ", ".join(columns)
    marks = ", ".join(f":{k}" for k in columns)
    cursor = conn.execute(
        f"INSERT INTO tracker_conflicts ({names}) VALUES ({marks}) ON CONFLICT DO NOTHING",  # noqa: S608
        columns,
    )
    return cursor.rowcount == 1


def open_conflicts_for_link(conn: sqlite3.Connection, link_id: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_conflicts WHERE link_id = ? AND state = 'open' ORDER BY created_at",
            (link_id,),
        )
    )


def open_conflicts_for_task(conn: sqlite3.Connection, connection_id: str, task_id: str) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_conflicts WHERE connection_id = ? AND task_id = ? AND state = 'open' "
            "ORDER BY created_at",
            (connection_id, task_id),
        )
    )


def get_conflict(conn: sqlite3.Connection, conflict_id: str) -> Row | None:
    row: Row | None = conn.execute("SELECT * FROM tracker_conflicts WHERE id = ?", (conflict_id,)).fetchone()
    return row


def list_conflicts(conn: sqlite3.Connection, binding_ids: Iterable[str], state: str | None) -> list[Row]:
    wanted = list(binding_ids)
    if not wanted:
        return []
    marks = ", ".join("?" for _ in wanted)
    sql = f"SELECT * FROM tracker_conflicts WHERE binding_id IN ({marks})"  # noqa: S608
    params: list[Any] = list(wanted)
    if state is not None:
        sql += " AND state = ?"
        params.append(state)
    return list(conn.execute(sql + " ORDER BY created_at DESC, id LIMIT 500", params))


def close_conflict(
    conn: sqlite3.Connection, conflict_id: str, state: str, by: str, at: str, resolution: Any
) -> bool:
    cursor = conn.execute(
        "UPDATE tracker_conflicts SET state = ?, resolved_by = ?, resolved_at = ?, resolution_json = ? "
        "WHERE id = ? AND state = 'open'",
        (state, by, at, dumps(resolution), conflict_id),
    )
    return cursor.rowcount == 1


def count_open_conflicts(
    conn: sqlite3.Connection, connection_id: str, binding_ids: Iterable[str] | None = None
) -> int:
    where, params = _binding_filter(binding_ids)
    row = conn.execute(
        "SELECT COUNT(*) FROM tracker_conflicts WHERE connection_id = ? AND state = 'open'" + where,  # noqa: S608
        (connection_id, *params),
    ).fetchone()
    return int(row[0])


def update_conflict_values(conn: sqlite3.Connection, conflict_id: str, fields_json: str) -> None:
    conn.execute(
        "UPDATE tracker_conflicts SET fields_json = ? WHERE id = ? AND state = 'open'",
        (fields_json, conflict_id),
    )


def drifted_links(conn: sqlite3.Connection, binding_id: str) -> list[Row]:
    """Linked tasks whose SKH version moved on without anything waiting to be sent — e.g. edited while the sync
    was switched off (no observer then): the next tick compares them with the last common state."""
    return list(
        conn.execute(
            "SELECT l.* FROM tracker_task_links l JOIN work_tasks t ON t.id = l.task_id "
            "WHERE l.binding_id = ? AND l.sync_state IN ('linked', 'conflict') AND t.archived_at IS NULL "
            "AND (l.last_local_version IS NULL OR t.version > l.last_local_version) "
            "AND NOT EXISTS (SELECT 1 FROM work_sync_outbox o WHERE o.connection_id = l.connection_id "
            "AND o.task_id = l.task_id AND (o.state IN ('pending', 'in_flight') OR o.state = 'blocked'))",
            (binding_id,),
        )
    )


# --- previews ---------------------------------------------------------------------------------------------------
def insert_preview(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    _insert(conn, "tracker_previews", row)


def get_preview(conn: sqlite3.Connection, preview_id: str) -> Row | None:
    row: Row | None = conn.execute("SELECT * FROM tracker_previews WHERE id = ?", (preview_id,)).fetchone()
    return row


def mark_preview_applied(conn: sqlite3.Connection, preview_id: str, at: str) -> bool:
    cursor = conn.execute(
        "UPDATE tracker_previews SET applied_at = ? WHERE id = ? AND applied_at IS NULL", (at, preview_id)
    )
    return cursor.rowcount == 1


# --- leases (one active worker per connection, fencing token) --------------------------------------------------
def acquire_lease(
    conn: sqlite3.Connection, name: str, owner: str, now: datetime, ttl_seconds: float
) -> int | None:
    """The lease token when `owner` holds the lease now (renewed, or taken over after expiry); None when another
    live owner holds it. A takeover increments the token, so the previous holder's writes are fenced off."""
    from datetime import timedelta

    stamp, expires = now.isoformat(), (now + timedelta(seconds=ttl_seconds)).isoformat()
    conn.execute(
        "INSERT INTO tracker_worker_leases (name, token) VALUES (?, 0) ON CONFLICT DO NOTHING", (name,)
    )
    row = conn.execute("SELECT * FROM tracker_worker_leases WHERE name = ?", (name,)).fetchone()
    if row["owner"] == owner and row["expires_at"] is not None and row["expires_at"] > stamp:
        conn.execute("UPDATE tracker_worker_leases SET expires_at = ? WHERE name = ?", (expires, name))
        return int(row["token"])
    if row["owner"] is not None and row["expires_at"] is not None and row["expires_at"] > stamp:
        return None
    conn.execute(
        "UPDATE tracker_worker_leases SET owner = ?, token = token + 1, acquired_at = ?, expires_at = ? WHERE name = ?",
        (owner, stamp, expires, name),
    )
    return int(conn.execute("SELECT token FROM tracker_worker_leases WHERE name = ?", (name,)).fetchone()[0])


def assert_lease(
    conn: sqlite3.Connection, name: str, token: int, now: datetime, renew_seconds: float | None = None
) -> None:
    """Fencing: the lease must still be ours (same token, not expired). With `renew_seconds` every write also renews
    it, so a long tick keeps its lease while a stalled worker loses it."""
    row = conn.execute(
        "SELECT token, expires_at FROM tracker_worker_leases WHERE name = ?", (name,)
    ).fetchone()
    if (
        row is None
        or int(row["token"]) != token
        or row["expires_at"] is None
        or row["expires_at"] <= now.isoformat()
    ):
        raise LeaseLost(name)
    if renew_seconds is not None:
        from datetime import timedelta

        conn.execute(
            "UPDATE tracker_worker_leases SET expires_at = ? WHERE name = ? AND token = ?",
            ((now + timedelta(seconds=renew_seconds)).isoformat(), name, token),
        )


def release_lease(conn: sqlite3.Connection, name: str, token: int) -> None:
    conn.execute(
        "UPDATE tracker_worker_leases SET owner = NULL, expires_at = NULL WHERE name = ? AND token = ?",
        (name, token),
    )


# --- the append-only sync log ----------------------------------------------------------------------------------
def log_event(
    conn: sqlite3.Connection,
    *,
    at: str,
    actor_id: str,
    connection_id: str,
    operation: str,
    outcome: str,
    binding_id: str | None = None,
    task_id: str | None = None,
    remote_task_id: str | None = None,
    correlation_id: str | None = None,
    details: Mapping[str, Any] | None = None,
) -> None:
    _insert(
        conn,
        "tracker_sync_events",
        {
            "id": new_id(),
            "at": at,
            "actor_id": actor_id,
            "connection_id": connection_id,
            "binding_id": binding_id,
            "task_id": task_id,
            "remote_task_id": remote_task_id,
            "operation": operation,
            "outcome": outcome,
            "correlation_id": correlation_id,
            "details_json": dumps(details or {}),
        },
    )


def events_for_task(conn: sqlite3.Connection, task_id: str, limit: int = 50) -> list[Row]:
    return list(
        conn.execute(
            "SELECT * FROM tracker_sync_events WHERE task_id = ? ORDER BY seq DESC LIMIT ?", (task_id, limit)
        )
    )
