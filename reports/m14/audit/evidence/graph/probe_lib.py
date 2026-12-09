"""Shared helpers for the M14 graph audit probes (synthetic data only, written to the scratch dir).

Run from the backend of the tree under test:
  cd <tree>/backend && PYTHONPATH=. PYTHONPYCACHEPREFIX=$SCR/pycache ../.venv/bin/python $SCR/<probe>.py
"""

from __future__ import annotations

import asyncio
import inspect
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import yaml

SCR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCR))

from app.adapters.knowledge.base import KnowledgeSnapshot  # noqa: E402
from app.adapters.knowledge.local import LocalKnowledgeRepository  # noqa: E402
from app.adapters.search.sqlite_fts import SqliteFtsSearchProvider  # noqa: E402
from app.domain.assistant_tools import validate_call  # noqa: E402
from app.domain.models import DocStatus, UserContext  # noqa: E402
from app.domain.template_registry import TemplateRegistry  # noqa: E402
from app.domain.templates import DEFAULT_TEMPLATES_DIR  # noqa: E402
from app.services.assistant_tools import SystemToolExecutor, ToolContext  # noqa: E402
from app.services.graph import GraphService  # noqa: E402
from app.services.knowledge import KnowledgeService  # noqa: E402
from app.services.links import LinkService  # noqa: E402
from app.services.template_hub import TemplateHubService  # noqa: E402

OWNER = UserContext(user_id="owner", display_name="Owner")
APPROVED = frozenset({DocStatus.approved})
ALL = frozenset(DocStatus)


def doc(
    doc_id: str,
    *,
    title: str | None = None,
    type_: str = "integration",
    status: str = "approved",
    entities: list[dict[str, Any]] | None = None,
    entity_relations: list[dict[str, Any]] | None = None,
    relations: dict[str, list[str]] | None = None,
    related_ids: list[str] | None = None,
    body: str = "",
) -> tuple[str, str]:
    meta: dict[str, Any] = {
        "id": doc_id,
        "title": title or f"Синтетический документ {doc_id}",
        "type": type_,
        "status": status,
        "owner": "audit-team",
        "version": "1.0",
        "synthetic": True,
        "reviewed_at": "2026-11-20" if status == "approved" else None,
        "updated_at": "2026-11-20",
        "tags": ["audit", "synthetic"],
        "summary": f"Синтетический документ аудита {doc_id}.",
    }
    if related_ids:
        meta["related_ids"] = related_ids
    if relations:
        meta["relations"] = relations
    if entities:
        meta["entities"] = entities
    if entity_relations:
        meta["entity_relations"] = entity_relations
    text = (
        "---\n"
        + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
        + "---\n\n"
        + f"# {meta['title']}\n\n> Синтетический документ аудита.\n\n## Назначение\n\n"
        + (body or f"Документ {doc_id} описывает синтетический объект аудита для проверки графа.")
        + "\n"
    )
    return f"{doc_id}.md", text


def make_kb(name: str, docs: list[tuple[str, str]]) -> Path:
    root = SCR / "kb" / name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for rel, text in docs:
        (root / rel).write_text(text, encoding="utf-8")
    return root


class Scoped:
    """ACL double: per-reader hidden documents (a smaller snapshot with its own version)."""

    def __init__(self, inner: Any, hidden: dict[str, frozenset[str]]) -> None:
        self._inner = inner
        self.hidden = hidden
        self.source = inner.source

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        full = await self._inner.snapshot(user)
        hidden = self.hidden.get(user.user_id, self.hidden.get("*", frozenset()))
        if not hidden:
            return full
        return KnowledgeSnapshot(
            version=f"{full.version}:{user.user_id}:{','.join(sorted(hidden))}",
            documents={k: d for k, d in full.documents.items() if d.id not in hidden},
            issues=full.issues,
            duplicates=full.duplicates,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class Harness:
    """The assistant's reader-scoped tool executor, wired as the M14 tests wire it (works on base and on M14)."""

    def __init__(self, root: Path, *, m14: bool, hidden: dict[str, frozenset[str]] | None = None) -> None:
        tag = root.name + ("-m14" if m14 else "-off")
        idx = SCR / "idx" / tag
        idx.mkdir(parents=True, exist_ok=True)
        inner = LocalKnowledgeRepository(root, max_document_bytes=5_000_000, refresh_seconds=0.0)
        self.search = SqliteFtsSearchProvider(idx / "s.sqlite3")
        self.repo = Scoped(inner, hidden or {})
        self.knowledge = KnowledgeService(cast(Any, self.repo), self.search, review_stale_days=180)
        self.registry = TemplateRegistry(DEFAULT_TEMPLATES_DIR, ":memory:")
        self.knowledge.template_registry_label = lambda: self.registry.label  # type: ignore[method-assign]
        authoring = SimpleNamespace(registry=self.registry, store=SimpleNamespace(list_rows=lambda *a: []))
        kwargs: dict[str, Any] = dict(
            knowledge=self.knowledge,
            links=LinkService(self.knowledge),
            graph=GraphService(self.knowledge, self.registry.graph_entries),
            templates=TemplateHubService(cast(Any, authoring), self.knowledge),
        )
        params = inspect.signature(SystemToolExecutor.__init__).parameters
        if "entity_graph" in params:
            from app.services.entity_graph import EntityGraphService

            self.entity_graph = EntityGraphService(self.knowledge)
            kwargs["entity_graph"] = self.entity_graph if m14 else None
            kwargs["m14"] = m14
        self.executor = SystemToolExecutor(**kwargs)

    def call(
        self, args: dict[str, Any], *, reader: UserContext = OWNER, allowed: frozenset[DocStatus] = APPROVED
    ) -> Any:
        ctx = ToolContext(user=reader, allowed_statuses=allowed)
        try:
            name, parsed = validate_call("graph_inspect", args, self.executor.available(ctx))
        except Exception as exc:  # noqa: BLE001
            return SimpleNamespace(outcome="validation_error", payload={"error": repr(exc)[:300]}, fact=None)
        return asyncio.run(self.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))

    def snapshot(self, reader: UserContext = OWNER) -> KnowledgeSnapshot:
        return asyncio.run(self.knowledge.snapshot(reader))

    def close(self) -> None:
        self.search.close()
        self.registry.close()


def ent(key: str, kind: str, name: str | None = None, aliases: list[str] | None = None, scope: str | None = None):
    out: dict[str, Any] = {"key": key, "kind": kind, "name": name or key}
    if aliases:
        out["aliases"] = aliases
    if scope:
        out["scope"] = scope
    return out


def rel(subject: str, predicate: str, obj: str, quote: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"subject": subject, "predicate": predicate, "object": obj}
    if quote:
        out["quote"] = quote
    return out


def show(title: str, value: Any) -> None:
    print(f"--- {title}")
    print(value)


def tree() -> str:
    import app

    return str(Path(app.__file__).resolve().parents[2].name)


os.environ.setdefault("SKH_AUDIT", "1")


def app_client(root: Path, *, m14: bool, tag: str, **overrides: Any) -> Any:
    """The full app (mock provider, no network) over a scratch knowledge root; all state in the scratch dir."""
    from datetime import date

    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    project = SCR / "apps" / tag
    if project.exists():
        shutil.rmtree(project)
    (project / "workspace").mkdir(parents=True)
    values: dict[str, Any] = {
        "app_env": "test",
        "project_root": project,
        "local_knowledge_dir": root,
        "fixtures_dir": Path(__file__).resolve().parent / "kb",  # never the worktree's fixtures
        "seed_fixtures": False,
        "search_index_path": project / "workspace" / "search.sqlite3",
        "app_state_path": project / "workspace" / "app_state.sqlite3",
        "publication_state_path": project / "workspace" / "publications.sqlite3",
        "work_state_path": project / "workspace" / "work.sqlite3",
        "repository_refresh_seconds": 0.0,
        "ai_provider": "mock",
        "confluence_connector": "disabled",
        "m13_orchestration_enabled": True,
        "entity_graph_enabled": True,
    }
    import inspect as _i

    if "m14_graph_evidence_enabled" in Settings.model_fields:
        values["m14_graph_evidence_enabled"] = m14
    values.update(overrides)
    app = create_app(Settings(_env_file=None, **values))  # type: ignore[call-arg]
    app.state.container.knowledge.today = lambda: date(2026, 11, 24)
    client = TestClient(app, base_url="http://localhost", headers={"X-SKH-Client": "test"})
    client.__enter__()
    return client


def ask(client: Any, question: str, skill: str = "explain_graph", **extra: Any) -> dict[str, Any]:
    r = client.post("/api/assistant/ask", json={"question": question, "skill_id": skill, **extra},
                    headers={"X-SKH-Client": "test"})
    assert r.status_code == 200, r.text[:500]
    return dict(r.json())
