"""Post-audit remediation of the targeted re-audit at 4e5336c (synthetic data only).

R-4 / DEF-05 — validation diagnostics that ECHO values of a staged file (an invalid relation target, an unknown
relation type, an unknown entity kind or entity field) are live while the batch is reviewed and are neutralised when
the batch closes (cancel / TTL): no echoed value survives in any table, in the bytes of the app-state file or in the
API; code, severity and a schema field name stay (a non-schema "field", e.g. an unknown YAML key, is dropped). The
person's saved free-text decisions (an accepted summary quotes the file) go too. A likely secret in a kept value (the
path, the title, a duplicate notice, a link's file) is masked; an ordinary file name is kept until the purge.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_onboarding import batch_of, by_path

API = "/api/onboarding"

# --- R-4 / DEF-05 -------------------------------------------------------------------------------------------------
MK = "QZPP" + secrets.token_hex(4).upper()
ECHO = {
    "reltgt": f"{MK}_reltgt_Z",
    "reltype": f"{MK}_reltype_Z",
    "yamlkey": f"{MK}_yamlkey_Z",
    "kind": f"{MK}_kind_Z",
    "entfield": f"{MK}_entfield_Z",
}


def _yaml_file(doc_id: str, extra: str) -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Файл {doc_id}\ntype: integration\nstatus: draft\nowner: demo-team\n"
        f"tags: [demo]\nsynthetic: true\n{extra}---\n# Файл {doc_id}\n\nSYNTHETIC текст файла с эхом YAML.\n"
    )


ECHO_FILES = {
    "reltgt.md": _yaml_file(
        "DEMO-PPE-1", f'relations:\n  depends_on: ["{ECHO["reltgt"]} целая фраза из файла про выгрузку"]\n'
    ),
    "reltype.md": _yaml_file(
        "DEMO-PPE-2", f'relations:\n  "{ECHO["reltype"]} фраза как тип": [SEM-STD-001]\n'
    ),
    "yamlkey.md": _yaml_file("DEMO-PPE-3", f'"{ECHO["yamlkey"]} фраза как ключ": 1\n'),
    "kind.md": _yaml_file(
        "DEMO-PPE-4",
        f'entities:\n  - key: ENT-PPE-KIND\n    kind: "{ECHO["kind"]} фраза"\n    name: Сущность\n',
    ),
    "entfield.md": _yaml_file(
        "DEMO-PPE-5",
        f'entities:\n  - key: ENT-PPE-FIELD\n    kind: system\n    name: Сущность\n    "{ECHO["entfield"]}": 1\n',
    ),
}


def _db(client: TestClient) -> Path:
    return Path(client.app.state.container.settings.app_state_file)  # type: ignore[attr-defined]


def _cell_hits(path: Path, markers: dict[str, str]) -> dict[str, list[str]]:
    hits: dict[str, set[str]] = {}
    conn = sqlite3.connect(str(path))
    try:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            cursor = conn.execute(f'SELECT * FROM "{table}"')  # noqa: S608
            columns = [d[0] for d in cursor.description]
            for row in cursor:
                for column, value in zip(columns, row, strict=True):
                    text = value.decode("latin-1") if isinstance(value, bytes) else str(value)
                    for name, marker in markers.items():
                        if marker in text:
                            hits.setdefault(name, set()).add(f"{table}.{column}")
    finally:
        conn.close()
    return {k: sorted(v) for k, v in hits.items()}


def _byte_hits(path: Path, markers: dict[str, str]) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for f in sorted(path.parent.glob(path.name + "*")):  # the file and any -journal / -wal / -shm sidecar
        data = f.read_bytes()
        for name, marker in markers.items():
            if marker.encode() in data:
                hits.setdefault(name, []).append(f.name)
    return hits


def _api_text(client: TestClient, batch: dict[str, Any]) -> str:
    bid = batch["batch_id"]
    parts = [client.get(f"{API}/batches/{bid}").json(), client.get(f"{API}/batches").json()]
    parts += [client.get(f"{API}/batches/{bid}/items/{i['item_id']}").json() for i in batch["items"]]
    return json.dumps(parts, ensure_ascii=False)


def _diagnostics(client: TestClient, batch: dict[str, Any], item_id: str) -> list[dict[str, Any]]:
    item = client.get(f"{API}/batches/{batch['batch_id']}/items/{item_id}")
    assert item.status_code == 200, item.text
    return item.json()["diagnostics"]  # type: ignore[no-any-return]


def _close(client: TestClient, batch: dict[str, Any], how: str) -> None:
    service = client.app.state.container.onboarding  # type: ignore[attr-defined]
    if how == "cancel":
        response = client.post(f"{API}/batches/{batch['batch_id']}/cancel")
        assert response.status_code == 200 and response.json()["state"] == "rejected", response.text
    else:  # the real TTL path: the service clock passes expires_at, the next request runs the sweep
        real = service._clock
        service._clock = lambda: real() + timedelta(hours=73)
        assert client.get(f"{API}/batches").status_code == 200
        assert client.get(f"{API}/batches/{batch['batch_id']}").json()["state"] == "expired"


@pytest.mark.parametrize("how", ["cancel", "expire"])
def test_r4_echoed_yaml_values_are_live_in_review_and_gone_after_close(client: TestClient, how: str) -> None:
    batch = batch_of(client, ECHO_FILES)
    items = by_path(batch)
    before: dict[str, list[dict[str, Any]]] = {}
    for name, item in items.items():
        before[name] = _diagnostics(client, batch, item["item_id"])
    # control: during review every echo really is in the live message (people need it to fix the file); an unknown
    # top-level key is only a warning of a valid file, which the import does not list — it lives in the text only
    for case in ("reltgt", "reltype", "kind", "entfield"):
        assert any(ECHO[case] in d["message"] for d in before[f"{case}.md"]), (case, before[f"{case}.md"])
    assert set(_cell_hits(_db(client), ECHO)) == set(
        ECHO
    )  # stored before the close (else the probe proves nothing)

    _close(client, batch, how)

    report = {
        "cells": _cell_hits(_db(client), ECHO),
        "bytes": _byte_hits(_db(client), ECHO),
        "api": sorted(n for n, m in ECHO.items() if m in _api_text(client, batch)),
    }
    assert not any(report.values()), report
    for name, item in items.items():
        after = _diagnostics(client, batch, item["item_id"])
        # the reviewer still sees WHAT was wrong (code, severity, a known field), never the file's value
        assert [(d["severity"], d["code"]) for d in after] == [
            (d["severity"], d["code"]) for d in before[name]
        ]
        for old, new in zip(before[name], after, strict=True):
            assert new["message"] and MK not in new["message"]
            if old["field"] in ("relations", "entities", "id", "title"):
                assert new["field"] == old["field"], (old, new)
    summary = client.get(f"{API}/batches/{batch['batch_id']}").json()["items"]
    assert [(i["errors"], i["warnings"]) for i in summary] == [
        (i["errors"], i["warnings"]) for i in batch["items"]
    ]


def test_r4_the_scrub_keeps_only_server_vocabulary_of_a_diagnostic() -> None:
    """Defence in depth for values that may reach a diagnostic later: a field that is not a schema field name (e.g.
    an unknown YAML key) and a code that is not a server code word are dropped; the message is always replaced."""
    from app.services.onboarding.store import _scrub

    diagnostics = [
        {
            "severity": "warning",
            "code": "unknown_field",
            "message": f"Поле `{MK} фраза`",
            "field": f"{MK} фраза",
        },
        {
            "severity": "error",
            "code": "invalid_relation_target",
            "message": f"ID `{MK}`",
            "field": "relations",
        },
        {"severity": "error", "code": "invalid_list", "message": "x", "field": "relations.depends_on"},
        {
            "severity": "error",
            "code": "invalid_entity_aliases",
            "message": "x",
            "field": "entities[3].aliases",
        },
        {"severity": "error", "code": "invalid_list", "message": "x", "field": f"relations.{MK.lower()}"},
        {"severity": "error", "code": f"{MK} фраза", "message": "x", "field": None},
    ]
    kept = _scrub({"diagnostics": diagnostics})["diagnostics"]
    assert [d["field"] for d in kept] == [
        None,
        "relations",
        "relations.depends_on",
        "entities[3].aliases",
        None,
        None,
    ]
    assert [d["code"] for d in kept][:5] == [d["code"] for d in diagnostics][:5]
    assert kept[5]["code"] == "diagnostic"
    assert all(MK not in json.dumps(d, ensure_ascii=False) and d["message"] for d in kept)


SECRET_NAME = "reports/" + "glpat-" + "PpScrub9Xw8Vu7Ts6Rq5" + "-plan.md"  # synthetic, assembled at runtime
SECRET_TOKEN = "glpat-" + "PpScrub9Xw8Vu7Ts6Rq5"


@pytest.mark.parametrize("how", ["cancel", "expire"])
def test_r4_a_likely_secret_in_a_kept_value_is_masked_at_close_an_ordinary_name_is_kept(
    client: TestClient, how: str
) -> None:
    text = "SYNTHETIC обычный текст без заголовка, имя файла станет названием.\n"  # no heading: title ← file name
    batch = batch_of(
        client, {SECRET_NAME: text, "copy.md": text, "plain-name.md": "# Обычный\n\nSYNTHETIC текст.\n"}
    )
    items = by_path(batch)
    assert SECRET_NAME in items  # during review the person sees the real name (to find the file)
    assert "secret_detected" in {
        d["code"] for d in _diagnostics(client, batch, items[SECRET_NAME]["item_id"])
    }
    assert _cell_hits(_db(client), {"t": SECRET_TOKEN})

    _close(client, batch, how)

    assert not _cell_hits(_db(client), {"t": SECRET_TOKEN})
    assert not _byte_hits(_db(client), {"t": SECRET_TOKEN})
    assert SECRET_TOKEN not in _api_text(client, batch)
    after = client.get(f"{API}/batches/{batch['batch_id']}").json()["items"]
    paths = sorted(i["path"] for i in after)
    assert "plain-name.md" in paths and "copy.md" in paths  # documented: kept until the purge (audit trail)
    masked = [p for p in paths if p not in ("plain-name.md", "copy.md")]
    assert len(masked) == 1 and masked[0].startswith("reports/") and masked[0].endswith(".md"), masked


@pytest.mark.parametrize("how", ["cancel", "expire"])
def test_r4_a_person_s_saved_quote_of_the_file_is_gone_after_close_the_kept_decisions_stay(
    client: TestClient, how: str
) -> None:
    """An accepted suggestion becomes a decision of the person (`origin: user`): a summary is a verbatim quote of the
    file, a reason may quote it too. A closed batch keeps the decisions that say what happened (excluded, reviewed,
    operation, title / type / template), not the quotes."""
    quote = f"{MK}_decision_Z синтетическая фраза файла о ежедневной выгрузке"
    batch = batch_of(client, {"note.md": f"# Заметка\n\n{quote}.\n"})
    (item,) = batch["items"]
    response = client.patch(
        f"{API}/batches/{batch['batch_id']}/items/{item['item_id']}",
        json={
            "expected_revision": item["revision"],
            "fields": {"summary": quote, "title": "Заметка о выгрузке", "owner": f"{MK}_owner_Z"},
            "reviewed": True,
        },
    )
    assert response.status_code == 200, response.text
    assert _cell_hits(_db(client), {"q": MK})

    _close(client, batch, how)

    report = {"cells": _cell_hits(_db(client), {"q": MK}), "bytes": _byte_hits(_db(client), {"q": MK})}
    assert not any(report.values()) and MK not in _api_text(client, batch), report
    detail = client.get(f"{API}/batches/{batch['batch_id']}/items/{item['item_id']}").json()
    assert detail["title"] == "Заметка о выгрузке"  # a title is documented as kept
    assert detail["status"] == "reviewed"
