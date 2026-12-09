"""M12 audit helpers (own code). Synthetic documents only (prefix AUD-)."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.models import UserContext
from tests.support.work_identity import ServerSideTestIdentity


def doc(doc_id: str, body: str, *, status: str = "approved", typ: str = "process", extra: str = "",
        title: str | None = None, reviewed_at: str = "2026-11-02", synthetic: bool = True) -> str:
    syn = "synthetic: true\n" if synthetic else ""
    rv = f"reviewed_at: {reviewed_at}\n" if reviewed_at else ""
    return (
        f"---\nid: {doc_id}\ntitle: {title or 'Документ ' + doc_id}\ntype: {typ}\nstatus: {status}\nowner: aud-team\n"
        f"tags: [demo]\n{rv}{syn}{extra}---\n\n{body}"
    )


def as_reader(client: TestClient, user_id: str, hidden: set[str]) -> ServerSideTestIdentity:
    """Requests are made by `user_id`, whose REPOSITORY snapshot lacks `hidden` (the per-reader seam that every
    service reads through). Patch the repository, NOT the knowledge service — patching the service gives false
    results. `identity.hidden` is the live set: mutate it to revoke/restore access mid-test."""
    container = client.app.state.container  # type: ignore[attr-defined]
    repo = container.knowledge.repository
    original = getattr(repo, "_aud_original", None) or repo.snapshot
    repo._aud_original = original
    hidden_now = set(hidden)

    async def per_reader(user: UserContext) -> Any:
        full = await original(user)
        if user.user_id != user_id or not hidden_now:
            return full
        kept = [d for d in full.documents.values() if d.id not in hidden_now]
        return assemble_snapshot(kept, f"{full.version}-{user_id}-{len(kept)}-{','.join(sorted(hidden_now))}", [])

    repo.snapshot = per_reader  # type: ignore[method-assign]
    identity = ServerSideTestIdentity()
    identity.current = UserContext(user_id=user_id, display_name=user_id, roles=[], is_demo=True)
    container.identity = identity
    identity.hidden = hidden_now  # type: ignore[attr-defined]
    return identity


def act_as(identity: ServerSideTestIdentity, user_id: str) -> None:
    identity.current = UserContext(user_id=user_id, display_name=user_id, roles=[], is_demo=True)


def tree_hash(root: Path) -> str:
    """Hash of every file (path + bytes) under root — for before/after no-write checks."""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def sqlite_dump(path: Path) -> str:
    """Logical dump hash of a SQLite DB (schema + rows), '' if absent."""
    if not path.exists():
        return ""
    con = sqlite3.connect(path)
    try:
        return hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()
    finally:
        con.close()
