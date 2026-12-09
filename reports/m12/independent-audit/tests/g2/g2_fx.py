"""G2 audit helpers (own code, synthetic AUD- documents only)."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from audit_fx import doc, sqlite_dump, tree_hash
from tests.conftest import write_doc

D = "AUD-TGT-001"

D_BODY = (
    "# Документ цели\n"
    "\n"
    "## Обмен\n"
    "\n"
    "Модуль Альфа ежедневно передаёт метаданные в модуль Бета. Подробнее: [[AUD-OUT-001]].\n"
    "\n"
    "## Контроль\n"
    "\n"
    "Сверка выполняется оператором вручную.\n"
)
D_ENTITIES = (
    "entities:\n"
    "  - key: AUD-DS-ALPHA\n"
    "    kind: dataset\n"
    "    name: Альфа набор\n"
)


def d_text(body: str = D_BODY, entities: str = D_ENTITIES, extra: str = "", status: str = "approved",
           title: str | None = None) -> str:
    return doc(D, body, status=status, extra=entities + extra, title=title)


# the proposed text: «ежедневно» → «еженедельно», the section «Контроль» goes, the entity AUD-DS-ALPHA goes
D_PROPOSED_BODY = (
    "# Документ цели\n"
    "\n"
    "## Обмен\n"
    "\n"
    "Модуль Альфа еженедельно передаёт метаданные в модуль Бета. Подробнее: [[AUD-OUT-001]].\n"
)


def d_proposed(entities: str = "", extra: str = "", body: str = D_PROPOSED_BODY) -> str:
    return doc(D, body, extra=entities + extra)


L1_BODY = (
    "# Связанный регламент\n"
    "\n"
    "## Порядок\n"
    "\n"
    "Первая строка без ссылок.\n"
    "Сверка описана в [[AUD-TGT-001#Контроль|разделе контроля]], выполняется ежедневно.\n"
    "\n"
    "## Прочее\n"
    "\n"
    "Отчёт формируется ежедневно к девяти часам. Второе предложение без термина.\n"
)
L2_BODY = "# Справка\n\nТекст без изменённых слов, только справка.\n"
L3_BODY = "# Зависимый процесс\n\nПроцесс опирается на документ цели.\n"
L4_EXTRA = (
    "entities:\n"
    "  - key: AUD-BE-CLIENT\n"
    "    kind: business_entity\n"
    "    name: Клиент аудита\n"
    "entity_relations:\n"
    "  - subject: AUD-DS-ALPHA\n"
    "    predicate: represents\n"
    "    object: AUD-BE-CLIENT\n"
)
OUT_BODY = "# Внешний\n\nДокумент, на который ссылается цель (исходящая связь).\n"


def base_corpus() -> dict[str, str]:
    return {
        D: d_text(),
        "AUD-LNK-001": doc("AUD-LNK-001", L1_BODY),
        "AUD-LNK-002": doc("AUD-LNK-002", L2_BODY, extra="related_ids: [AUD-TGT-001]\n"),
        "AUD-LNK-003": doc("AUD-LNK-003", L3_BODY, extra="relations:\n  depends_on: [AUD-TGT-001]\n"),
        "AUD-LNK-004": doc("AUD-LNK-004", "# Модель\n\nМодель клиента аудита.\n", extra=L4_EXTRA),
        "AUD-OUT-001": doc("AUD-OUT-001", OUT_BODY),
    }


def negative_corpus() -> dict[str, str]:
    """Documents that share words, titles, tags, names or a plain-text id with D — but no explicit link to D."""
    return {
        # same words (incl. the removed one), same title, same tags — no link
        "AUD-NEG-001": doc(
            "AUD-NEG-001",
            "# Документ цели\n\n## Обмен\n\nМодуль Альфа ежедневно передаёт метаданные в модуль Бета.\n\n"
            "## Контроль\n\nСверка выполняется оператором вручную.\n",
            title="Документ AUD-TGT-001",
        ),
        # a neighbour of a neighbour: links only to AUD-LNK-001
        "AUD-NEG-002": doc("AUD-NEG-002", "# Сосед\n\nСм. [[AUD-LNK-001]]; обновляется ежедневно.\n"),
        # the id of D as plain text, not a WikiLink; the section name too
        "AUD-NEG-003": doc("AUD-NEG-003", "# Упоминание\n\nДокумент AUD-TGT-001, раздел Контроль, ежедневно.\n"),
        # D's entity name in prose, no declaration
        "AUD-NEG-005": doc("AUD-NEG-005", "# Проза\n\nАльфа набор ежедневно пополняется.\n"),
        # D links TO it (outgoing) — never an incoming impact
        "AUD-NEG-006": doc("AUD-NEG-006", "# Цель исходящей ссылки\n\nТекст ежедневно.\n"),
    }


def write_corpus(root: Path, docs: dict[str, str]) -> None:
    for doc_id, text in docs.items():
        write_doc(root, f"{doc_id}.md", text)


def world(make_client: Callable[..., TestClient], base: Path, name: str, docs: dict[str, str],
          with_core: bool = False, **overrides: Any) -> tuple[TestClient, Path]:
    """An isolated app (own knowledge dir and own state DBs) over `docs`."""
    home = base / name
    knowledge = home / "knowledge"
    knowledge.mkdir(parents=True)
    write_corpus(knowledge, docs)
    client = make_client(
        project_root=home,
        local_knowledge_dir=knowledge,
        search_index_path=home / "search.sqlite3",
        app_state_path=home / "app_state.sqlite3",
        publication_state_path=home / "publications.sqlite3",
        work_state_path=home / "work.sqlite3",
        work_seed_demo=False,
        **overrides,
    )
    return client, knowledge


def rev(client: TestClient, doc_id: str) -> str:
    r = client.get(f"/api/documents/{doc_id}")
    assert r.status_code == 200, r.text
    return str(r.json()["revision"])


def raw(client: TestClient, doc_id: str) -> dict[str, Any]:
    r = client.get(f"/api/documents/{doc_id}")
    assert r.status_code == 200, r.text
    return dict(r.json())


def impact(client: TestClient, doc_id: str, content: str, base: str | None = None, depth: int | None = None) -> Any:
    body: dict[str, Any] = {"base_revision": base or rev(client, doc_id), "proposed_content": content}
    if depth is not None:
        body["depth"] = depth
    return client.post(f"/api/documents/{doc_id}/impact", json=body)


def ok(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    return dict(response.json())


def docs_of(result: dict[str, Any], depth: int | None = None) -> dict[str, dict[str, Any]]:
    return {
        i["id"]: i
        for i in result["potentially_affected"]
        if i["kind"] == "document" and (depth is None or i["depth"] == depth)
    }


VOLATILE = ("snapshot_fingerprint", "generation")


def normalise(result: dict[str, Any]) -> str:
    data = copy.deepcopy(result)
    for key in VOLATILE:
        data.pop(key, None)
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def state_digest(tmp_root: Path, knowledge: Path) -> dict[str, str]:
    """Every SQLite DB under tmp_root (logical dump), the knowledge tree, and every other non-DB file."""
    out: dict[str, str] = {"knowledge": tree_hash(knowledge)}
    for p in sorted(tmp_root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(tmp_root))
        if p.suffix == ".sqlite3":
            out[rel] = sqlite_dump(p)
        elif re.search(r"\.sqlite3-(wal|shm|journal)$", p.name):
            continue
        elif knowledge in p.parents:
            continue
        else:
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def body_lines(text_with_front: str) -> list[str]:
    """The body lines as the app numbers them (front matter cut, leading blank lines stripped)."""
    normalized = text_with_front.replace("\r\n", "\n")
    end = normalized.find("\n---", 4)
    body = normalized[end + 4 :].lstrip("\n")
    return body.splitlines()
