"""Post-audit remediation of the targeted re-audit at 4e5336c (synthetic data only).

R-4 / DEF-05 — validation diagnostics that ECHO values of a staged file (an invalid relation target, an unknown
relation type, an unknown entity kind or entity field) are live while the batch is reviewed and are neutralised when
the batch closes (cancel / TTL): no echoed value survives in any table, in the bytes of the app-state file or in the
API; code, severity and a schema field name stay (a non-schema "field", e.g. an unknown YAML key, is dropped). The
person's saved free-text decisions (an accepted summary quotes the file) go too. A likely secret in a kept value (the
path, the title, a duplicate notice, a link's file) is masked; an ordinary file name is kept until the purge.

R-7 / DEF-19 — entity-graph provenance names the merge request that approved the source revision ONLY on an exact
match: the reader's snapshot revision equals the `merged_revision` of exactly one merged draft of that document, the
document text at that revision is exactly the draft's proposed text, and the reader may read that draft (DEF-36).
Otherwise the fields are null — never guessed. Decorated per request (no stale value in the cached projection).
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import write_doc
from tests.support.gitlab_env import BASE_URL, Env
from tests.test_onboarding import batch_of, by_path

API = "/api/onboarding"
EG = "/api/entity-graph"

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


# --- R-7 / DEF-19 -------------------------------------------------------------------------------------------------
APPROVAL_FIELDS = ("merge_request_url", "merge_proposal_id", "merge_synced_at")
PP_EXTRA = (
    "entities:\n"
    "  - key: SYS-PPM\n    kind: system\n    name: Система PPM\n"
    "  - key: INT-PPM-FLOW\n    kind: integration\n    name: Поток PPM\n"
    "entity_relations:\n"
    "  - subject: SYS-PPM\n    predicate: exposes\n    object: INT-PPM-FLOW\n"
    '    quote: "Система PPM предоставляет поток PPM"\n'
)
PP_DOC = (
    "---\nid: DEMO-PPM-1\ntitle: Документ PPM\ntype: integration\nstatus: approved\nowner: demo-team\n"
    f"tags: [demo]\nsynthetic: true\nreviewed_at: 2026-11-01\n{PP_EXTRA}---\n\n"
    "# PPM\n\nСистема PPM предоставляет поток PPM для синтетической витрины.\n"
)
MR_URL = "https://gitlab.example.test/kb/-/merge_requests/7"


def _eg(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(f"{EG}{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _approvals(client: TestClient, entity: str, doc_id: str) -> list[dict[str, Any]]:
    """The approval fields of every provenance / evidence / document ref of `doc_id` in the entity's responses."""
    detail = _eg(client, f"/entities/{entity}")
    out = [p for p in detail["provenance"] if p["document_id"] == doc_id]
    out += [e for r in detail["relations"] for e in r["evidence"] if e["document_id"] == doc_id]
    out += [d for d in detail["documents"] if d["id"] == doc_id]
    out += [
        e
        for edge in _eg(client, f"/entities/{entity}/neighbors")["edges"]
        for e in edge["evidence"]
        if e["document_id"] == doc_id
    ]
    assert len(out) >= 4, detail
    return [{k: item[k] for k in APPROVAL_FIELDS} for item in out]


def _none(client: TestClient, entity: str, doc_id: str) -> bool:
    return all(a == dict.fromkeys(APPROVAL_FIELDS) for a in _approvals(client, entity, doc_id))


class _Local:
    """A local workspace with one approved document declaring entities, and a way to make a draft MERGED in the
    proposals store exactly as the GitLab path records it (status, MR url, merged revision, sync time)."""

    def __init__(self, client: TestClient, workspace: Path) -> None:
        self.client, self.workspace = client, workspace
        self.store = client.app.state.container.proposals._store  # type: ignore[attr-defined]

    def doc(self) -> dict[str, Any]:
        response = self.client.get("/api/documents/DEMO-PPM-1")
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    def draft(self, marker: str) -> dict[str, Any]:
        doc = self.doc()
        response = self.client.post(
            "/api/drafts",
            json={
                "document_id": "DEMO-PPM-1",
                "base_revision": doc["revision"],
                "proposed_content": doc["raw"].rstrip("\n") + f"\n\n{marker}\n",
                "reason": "Синтетическая правка для проверки происхождения",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()  # type: ignore[no-any-return]

    def land(self, draft: dict[str, Any]) -> str:
        """The merge reaches the knowledge branch: the file now holds exactly the draft's text."""
        write_doc(self.workspace, "DEMO-PPM-1.md", draft["proposed_content"])
        return str(self.doc()["revision"])

    def merged(self, draft_id: str, revision: str, url: str = MR_URL, from_status: str = "draft") -> None:
        assert self.store.transition(
            draft_id,
            {from_status},
            "merged",
            external_url=url,
            merged_revision=revision,
            merged_revision_proof="merge_commit",  # recorded with GitLab's proof (DEF-M12-001)
            synced_at=datetime(2026, 11, 29, 10, 0, tzinfo=UTC).isoformat(),
        )


@pytest.fixture
def local(client_factory: Callable[..., TestClient], workspace: Path) -> _Local:
    write_doc(workspace, "DEMO-PPM-1.md", PP_DOC)
    return _Local(client_factory(), workspace)


ENT = "ent:integration:INT-PPM-FLOW"


def test_r7_exact_match_shows_the_approving_mr_decorated_per_request_never_stale(local: _Local) -> None:
    client = local.client
    assert _none(client, ENT, "DEMO-PPM-1")  # no merged draft: null, never guessed
    draft = local.draft("Синтетический абзац PPM из предложения.")
    revision = local.land(draft)
    generation = _eg(client, f"/entities/{ENT}")["generation"]
    assert _none(client, ENT, "DEMO-PPM-1")  # the text landed, but no draft is recorded as merged yet
    local.merged(draft["id"], revision)
    # the cached projection of this generation is not rebuilt, yet the response shows the MR: decorated per request
    assert _eg(client, f"/entities/{ENT}")["generation"] == generation
    for approval in _approvals(client, ENT, "DEMO-PPM-1"):
        assert approval == {
            "merge_request_url": MR_URL,
            "merge_proposal_id": draft["id"],
            "merge_synced_at": client.get(f"/api/drafts/{draft['id']}").json()["synced_at"],
        }
    path = _eg(client, "/path", source="ent:system:SYS-PPM", target=ENT)
    assert path["edges"][0]["evidence"][0]["merge_request_url"] == MR_URL
    # the recorded revision moves (a later status refresh): the old link disappears at once, no stale value
    local.store.update(draft["id"], merged_revision="f" * 64)
    assert _none(client, ENT, "DEMO-PPM-1")
    local.store.update(draft["id"], merged_revision=revision)
    assert not _none(client, ENT, "DEMO-PPM-1")


def test_r7_two_merged_drafts_on_one_revision_are_ambiguous_and_null(local: _Local) -> None:
    client = local.client
    first = local.draft("Синтетический абзац PPM первый.")
    revision = local.land(first)
    local.merged(first["id"], revision)
    assert not _none(client, ENT, "DEMO-PPM-1")
    other = local.draft("Синтетический абзац PPM второй.")  # base = the landed revision
    local.merged(other["id"], revision, url=MR_URL.replace("/7", "/8"))
    assert _none(client, ENT, "DEMO-PPM-1")  # which MR approved this revision cannot be told: never guessed
    assert local.store.transition(other["id"], {"merged"}, "rejected")
    assert not _none(client, ENT, "DEMO-PPM-1")


def test_r7_a_recorded_revision_whose_text_is_not_the_drafts_text_is_null(local: _Local) -> None:
    """A late status refresh records whatever revision the file has THEN (another change may have landed after the
    merge): the link is shown only when the revision's text is exactly the draft's proposed text."""
    client = local.client
    draft = local.draft("Синтетический абзац PPM, предложенный в MR.")
    write_doc(local.workspace, "DEMO-PPM-1.md", draft["proposed_content"] + "\nИзменение другого автора.\n")
    revision = str(local.doc()["revision"])
    local.merged(draft["id"], revision)
    assert _none(client, ENT, "DEMO-PPM-1")


def test_r7_a_draft_the_reader_may_not_read_gives_null(
    local: _Local, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = local.client
    draft = local.draft("Синтетический абзац PPM для проверки доступа.")
    local.merged(draft["id"], local.land(draft))
    assert not _none(client, ENT, "DEMO-PPM-1")
    import app.services.proposals as proposals_module

    seen: list[dict[str, Any]] = []

    def deny(user: Any, **kwargs: Any) -> bool:
        seen.append({"user": user.user_id, **kwargs})
        return False

    monkeypatch.setattr(proposals_module, "may_read_draft", deny)
    assert _none(client, ENT, "DEMO-PPM-1")
    assert (
        seen and seen[0]["author"] and seen[0]["concerns_existing_document"] is True
    )  # the DEF-36 rule decides


GL_ENTITY, GL_DOC = "ent:integration:INT-PPG-FLOW", "SEM-ARCH-001"


def _declare_on_gitlab(gitlab: Env) -> dict[str, Any]:
    """An entity declaration proposed through the structured API: an ordinary UPDATE draft of SEM-ARCH-001, marked
    ready and submitted as MR !1 (not merged yet)."""
    client = gitlab.client
    doc = gitlab.doc(GL_DOC)
    response = client.post(
        f"{EG}/proposals",
        json={
            "document_id": GL_DOC,
            "base_revision": doc["revision"],
            "add_entities": [
                {"key": "SYS-PPG", "kind": "system", "name": "Система PPG"},
                {"key": "INT-PPG-FLOW", "kind": "integration", "name": "Поток PPG"},
            ],
            "add_relations": [{"subject": "SYS-PPG", "predicate": "exposes", "object": "INT-PPG-FLOW"}],
            "reason": "Объявить сущности PPG для проверки происхождения",
            "client_request_id": "pp-provenance-01",
        },
    )
    assert response.status_code == 201, response.text
    draft: dict[str, Any] = response.json()
    gitlab.ready(draft["id"])
    assert gitlab.submit(draft["id"]).status_code == 200
    return draft


def test_r7_on_the_gitlab_double_the_merged_revision_is_the_snapshot_revision_and_links_the_mr(
    gitlab: Env,
) -> None:
    client = gitlab.client
    draft = _declare_on_gitlab(gitlab)
    mock = TestClient(gitlab.mock, base_url=BASE_URL)
    assert mock.post("/__mock__/merge-requests/1/merge").status_code == 200
    detail = client.post(f"/api/drafts/{draft['id']}/refresh-status").json()
    assert detail["status"] == "merged"
    doc = gitlab.doc(GL_DOC)
    # the claim the feature rests on, checked on the double: the recorded merged revision IS the snapshot revision
    assert detail["merged_revision"] == doc["revision"] and re.fullmatch(r"[0-9a-f]{40}", doc["revision"])
    url = detail["merge_request"]["url"]
    assert url and url.startswith(BASE_URL) and "/merge_requests/1" in url
    for approval in _approvals(client, GL_ENTITY, GL_DOC):
        assert approval == {
            "merge_request_url": url,
            "merge_proposal_id": draft["id"],
            "merge_synced_at": detail["synced_at"],
        }
    # another author changes the file directly on the knowledge branch: a new revision no draft approved → null
    commit = mock.post("/__mock__/commit", json={"path": doc["path"]})
    assert commit.status_code == 200, commit.text
    assert gitlab.doc(GL_DOC)["revision"] != doc["revision"]
    assert _none(client, GL_ENTITY, GL_DOC)


def test_r7_on_the_gitlab_double_a_late_refresh_after_another_commit_is_not_attributed(gitlab: Env) -> None:
    """G-3b (real GitLab, d905d42): the MR merges, another author commits to the same file BEFORE SKH refreshes the
    status. The document's revision is now that later commit and its text is not the draft's: SKH must not record
    it as the draft's merged revision (it did, until the post-audit consolidation), and no MR is attributed to it.
    The sync is done (not retried), and a later refresh does not attribute a revision either."""
    client = gitlab.client
    draft = _declare_on_gitlab(gitlab)
    mock = TestClient(gitlab.mock, base_url=BASE_URL)
    assert mock.post("/__mock__/merge-requests/1/merge").status_code == 200
    path = gitlab.doc(GL_DOC)["path"]
    assert mock.post("/__mock__/commit", json={"path": path}).status_code == 200
    external = gitlab.doc(GL_DOC)["revision"]
    detail = client.post(f"/api/drafts/{draft['id']}/refresh-status").json()
    assert detail["status"] == "merged"
    assert detail["merged_revision"] is None, "the external commit's revision was recorded as the draft's"
    assert detail["synced_at"] is not None
    assert detail["source_document_state"] == "changed_after_merge"
    assert detail["can_refresh_status"] is False  # nothing to retry: the knowledge base is synced
    again = client.post(f"/api/drafts/{draft['id']}/refresh-status")
    assert again.status_code == 200 and again.json()["merged_revision"] is None
    assert gitlab.doc(GL_DOC)["revision"] == external  # the knowledge base shows the current file
    assert _none(client, GL_ENTITY, GL_DOC)


def test_r7_an_mr_amended_in_gitlab_before_merge_is_not_attributed_either(gitlab: Env) -> None:
    """The accepted limitation of the G-3b fix: a reviewer adds a commit to the MR branch in GitLab and merges. The
    merged text is not the draft's text, so SKH records no merged revision for the draft (`changed_after_merge`) and
    shows no MR link — a missing link does not mean the change was not approved. The knowledge base still shows the
    merged file."""
    client = gitlab.client
    draft = _declare_on_gitlab(gitlab)
    branch = gitlab.detail(draft["id"])["merge_request"]["source_branch"]
    mock = TestClient(gitlab.mock, base_url=BASE_URL)
    path = gitlab.doc(GL_DOC)["path"]
    assert mock.post("/__mock__/commit", json={"path": path, "branch": branch}).status_code == 200
    assert mock.post("/__mock__/merge-requests/1/merge").status_code == 200
    detail = client.post(f"/api/drafts/{draft['id']}/refresh-status").json()
    assert detail["status"] == "merged" and detail["merged_revision"] is None
    assert detail["source_document_state"] == "changed_after_merge"
    assert (
        gitlab.doc(GL_DOC)["revision"] != draft["base_revision"]
    )  # the merged file is in the knowledge base
    assert _none(client, GL_ENTITY, GL_DOC)
