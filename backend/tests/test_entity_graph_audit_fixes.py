"""M9 entity graph — fixes from the independent M8–M10 audit (b86da94): paging, cursor validation, provenance,
mention spans, reader-scoped projection caches and declaration quotes. Synthetic documents only."""

from __future__ import annotations

import base64
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import write_doc

API = "/api/entity-graph"


def doc_text(
    doc_id: str, extra: str, body: str, *, status: str = "approved", owner: str = "demo-team"
) -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: integration\nstatus: {status}\nowner: {owner}\n"
        f"tags: [demo]\nsynthetic: true\nreviewed_at: 2026-11-01\n{extra}---\n\n{body}"
    )


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(f"{API}{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --- DEF-18: a cursor is validated, never a 500 ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        b'[1e400,"a","b"]',
        b'[Infinity,"a","b"]',
        b'[-Infinity,"a","b"]',
        b'[NaN,"a","b"]',
        b'[1.5,"a","b"]',
        b'[true,"a","b"]',
        b'["0","a","b"]',
        b'[0,1,"b"]',
        b'[0,"a",null]',
        b'[0,"a","b","extra"]',
        b'{"0":0}',
        b"[0]",
        b"\xff\xfe",
        b"not json",
    ],
)
def test_def18_a_malformed_cursor_is_a_422_never_a_500(
    client_factory: Callable[..., TestClient], workspace: Path, raw: bytes
) -> None:
    write_doc(
        workspace,
        "DEMO-PG-1.md",
        doc_text(
            "DEMO-PG-1",
            "entities:\n  - key: SYS-PG\n    kind: system\n    name: Система PG\n",
            "# PG\n\nСинтетический текст для проверки курсора страниц.\n",
        ),
    )
    client = client_factory()
    cursor = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    response = client.get(f"{API}/entities", params={"cursor": cursor})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_cursor"


def test_def18_a_cursor_from_the_server_still_pages(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    ents = "".join(f"  - key: SYS-PG-{i}\n    kind: system\n    name: Система {i}\n" for i in range(5))
    write_doc(
        workspace,
        "DEMO-PG-2.md",
        doc_text(
            "DEMO-PG-2", "entities:\n" + ents, "# PG\n\nСинтетический текст для проверки курсора страниц.\n"
        ),
    )
    client = client_factory()
    first = get(client, "/entities", limit=2)
    seen = [e["id"] for e in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        page = get(client, "/entities", limit=2, cursor=cursor)
        seen += [e["id"] for e in page["items"]]
        cursor = page["next_cursor"]
    assert len(seen) == len(set(seen)) == 5
