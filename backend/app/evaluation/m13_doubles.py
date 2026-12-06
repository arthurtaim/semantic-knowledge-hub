"""Test doubles of the M13 evaluation harness (synthetic corpus only; never installed by the application itself).

`RestrictedTagRepository` stands in for a real permission-aware repository (GitLab, an SSO-backed source): a document
tagged `restricted` exists only for a reader with the `restricted` role. Real repositories return only what the
reader may read; the reader's snapshot is the boundary, so everything downstream (search, graph, assistant, M13
workflows) must behave as if the hidden document did not exist.
"""

from __future__ import annotations

from typing import Any

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext

RESTRICTED_TAG = "restricted"


class RestrictedTagRepository:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = inner.source

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        if RESTRICTED_TAG in user.roles:
            return snap
        docs = {k: d for k, d in snap.documents.items() if RESTRICTED_TAG not in d.tags}
        return KnowledgeSnapshot(
            version=f"{snap.version}:scoped", documents=docs, issues=snap.issues, duplicates=snap.duplicates
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
