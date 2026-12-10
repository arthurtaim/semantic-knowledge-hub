"""Shared builders of the M14.1 independent test pass (test_m141_te_*.py): tiny synthetic worlds written per test,
a client with an ACL double around the knowledge repository, and request helpers.

Synthetic data only (`synthetic: true`), no network, mock provider unless a test scripts one."""

from __future__ import annotations

import json
import re
import textwrap
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext
from tests.test_m14_graph_specialist import HidingRepository

H = {"X-SKH-Client": "test"}
M14_FLAGS: dict[str, Any] = {
    "m13_orchestration_enabled": True,
    "m14_graph_evidence_enabled": True,
    "entity_graph_enabled": True,
}
VOLATILE = {"operation_id", "duration_ms", "as_of", "elapsed_ms", "created_at", "answered_at", "request_id"}
VOLATILE |= {"retrieved_at", "ms", "conversation_id", "turn_id", "id"}


def doc(
    doc_id: str,
    title: str,
    *,
    status: str = "approved",
    doc_type: str = "integration",
    front: str = "",
    body: str = "",
    tags: str = "[тест]",
) -> str:
    """One synthetic document: front matter (`front` is extra YAML, already indented at column 0) and a body."""
    head = textwrap.dedent(
        f"""\
        ---
        id: {doc_id}
        title: "{title}"
        type: {doc_type}
        status: {status}
        owner: te-test
        version: "1.0"
        synthetic: true
        reviewed_at: 2026-12-01
        updated_at: 2026-12-01
        tags: {tags}
        summary: "{title}."
        """
    )
    return head + front + f"---\n\n# {title}\n\n## Назначение\n\n{body or title + '.'}\n"


def world(root: Path, docs: dict[str, str]) -> Path:
    """Write `docs` (id → text) into a fresh knowledge root and return it."""
    root.mkdir(parents=True, exist_ok=True)
    for doc_id, text in docs.items():
        (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
    return root


def client(factory: Callable[..., TestClient], kb: Path, *, m14: bool = True, **extra: Any) -> TestClient:
    """An app over `kb` with M13 orchestration, the entity graph and (by default) M14; the knowledge repository is
    wrapped in the ACL double (`repo(c).hidden` takes documents out of every later snapshot)."""
    flags = {**M14_FLAGS, "m14_graph_evidence_enabled": m14, **extra}
    made = factory(local_knowledge_dir=kb, **flags)
    container: Any = made.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = HidingRepository(container.knowledge._repository)
    return made


def container(c: TestClient) -> Any:
    return c.app.state.container  # type: ignore[attr-defined]


def repo(c: TestClient) -> HidingRepository:
    return container(c).knowledge._repository  # type: ignore[no-any-return]


def ask(c: TestClient, question: str, skill: str = "explain_graph", **extra: Any) -> dict[str, Any]:
    response = c.post(
        "/api/assistant/ask", json={"question": question, "skill_id": skill, **extra}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def stream(c: TestClient, question: str, skill: str = "explain_graph", **extra: Any) -> list[dict[str, Any]]:
    text = c.post(
        "/api/assistant/ask/stream", json={"question": question, "skill_id": skill, **extra}, headers=H
    ).text
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def final(events: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(next(e for e in events if e.get("type") == "final")["response"])


def norm(value: Any) -> Any:
    """A response without volatile fields; the double's snapshot label and per-app generation are normalised."""
    if isinstance(value, dict):
        return {k: norm(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [norm(v) for v in value]
    if isinstance(value, str):
        return re.sub(r"\bg\d+\b", "g", re.sub(r":-[A-Z0-9,-]+", "", value))
    return value


def text_of(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def quoted_docs(body: dict[str, Any]) -> set[str]:
    """Documents that have a verified quote in the answer (workflow evidence of a quote kind or a citation)."""
    out = {str(e.get("document_id")) for e in body["workflow"]["evidence"] if e.get("quote")}
    out |= {str(c.get("document_id") or c.get("source_id") or "") for c in body.get("citations") or []}
    return {d for d in out if d}


def with_specialist(c: TestClient, name: str, wrap: Callable[[Any], Any]) -> None:
    """Replace one orchestrator specialist by `wrap(original)`."""
    orch = container(c).orchestrator
    orch.specialists = {**orch.specialists, name: wrap(orch.specialists[name])}


def ids_in(text: str, ids: Iterable[str]) -> set[str]:
    return {i for i in ids if i in text}


# --- two actors over one generation (T04, T32, T36) ----------------------------------------------------------------------
OWNER = UserContext(
    user_id="te-owner", display_name="Owner", roles=["reader", "editor", "restricted"], is_demo=True
)
GUEST = UserContext(user_id="te-guest", display_name="Guest", roles=["reader", "editor"], is_demo=True)
BROWSER = {"X-SKH-Browser": "0123456789abcdef0123456789abcdef"}


class ReaderRepository:
    """ACL double, stricter than the version-changing ones: a document tagged `restricted` exists only for a reader with
    the `restricted` role, and the guest's snapshot keeps the SAME version label — no cache may rely on the version to
    tell two readers apart. `revoked` takes documents away from everybody (an ACL change, no new generation)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = inner.source
        self.revoked: set[str] = set()

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        docs = {
            k: d
            for k, d in snap.documents.items()
            if d.id not in self.revoked and ("restricted" in user.roles or "restricted" not in d.tags)
        }
        return KnowledgeSnapshot(
            version=snap.version, documents=docs, issues=snap.issues, duplicates=snap.duplicates
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def readers_client(factory: Callable[..., TestClient], kb: Path, **extra: Any) -> TestClient:
    """An M14 app whose repository is the `ReaderRepository`; the acting user is switched with `act_as`."""
    made = factory(local_knowledge_dir=kb, **{**M14_FLAGS, **extra})
    box: Any = container(made)
    box.knowledge._repository = ReaderRepository(box.knowledge._repository)
    act_as(made, OWNER)
    return made


def act_as(c: TestClient, user: UserContext) -> None:
    container(c).demo_user = lambda: user


def reader_repo(c: TestClient) -> ReaderRepository:
    return container(c).knowledge._repository  # type: ignore[no-any-return]
