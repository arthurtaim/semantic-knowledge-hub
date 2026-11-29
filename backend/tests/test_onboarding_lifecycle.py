"""M8 release remediation, phase 2 (independent audit M8–M10): the lifecycle of staged files — duplicates across
batches and case variants (DEF-09, DEF-37, DEF-40), control characters (DEF-38), an honest partial confirm
(DEF-39), and what a closed batch keeps in the WHOLE app-state database (DEF-05). Synthetic files only."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import CLIENT_HEADERS, TEST_TODAY
from tests.test_onboarding import batch_of, by_path, confirm, preview
from tests.test_onboarding_relations import DATASET_FILE, DENIAL_FILE, FLOW_FILE

API = "/api/onboarding"
NO_YAML = "# Профиль синтетического набора\n\nSYNTHETIC набор обновляется ежедневно и хранит `model_code`.\n"


def doc(doc_id: str, title: str, body: str = "SYNTHETIC текст для проверки.") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: {title}\ntype: integration\nstatus: draft\nowner: demo-team\ntags: [demo]\n"
        f"synthetic: true\n---\n# {title}\n\n{body}\n"
    )


def five(prefix: str) -> dict[str, str]:
    return {f"f{i}.md": doc(f"DEMO-{prefix}-{i}", f"Файл {prefix} {i}") for i in range(1, 6)}


def _patch(client: TestClient, batch: dict[str, Any], item_id: str, **body: Any) -> Any:
    url = f"{API}/batches/{batch['batch_id']}/items/{item_id}"
    detail = client.get(url).json()
    return client.patch(url, json={"expected_revision": detail["revision"], **body})


def _drafts(client: TestClient) -> list[dict[str, Any]]:
    return client.get("/api/drafts").json()["items"]  # type: ignore[no-any-return]


def _confirm_eligible(client: TestClient, batch: dict[str, Any], key: str) -> Any:
    ids = [
        i["item_id"]
        for i in batch["items"]
        if not i["excluded"] and i["parse_status"] not in ("invalid", "unsupported")
    ]
    plan = preview(client, batch, ids)
    return confirm(client, batch["batch_id"], plan, ids, key)


# --- DEF-38: NUL anywhere is binary; other control characters never reach staging or a draft ---------------------
def test_def38_a_nul_byte_after_the_first_8_kib_marks_the_file_binary(client: TestClient) -> None:
    data = ("# Заголовок\n\n" + "а" * 9000 + "\x00" + "\nконец\n").encode()
    response = client.post(f"{API}/batches", files=[("files", ("nul.md", data, "text/markdown"))])
    item = response.json()["items"][0]
    assert item["parse_status"] == "invalid"
    detail = client.get(f"{API}/batches/{response.json()['batch_id']}/items/{item['item_id']}").json()
    assert [d["code"] for d in detail["diagnostics"]] == ["binary_content"]
    row = client.app.state.container.onboarding.store.items(response.json()["batch_id"])[0]  # type: ignore[attr-defined]
    assert row["content"] is None


def test_def38_other_control_characters_are_removed_with_a_warning(client: TestClient) -> None:
    text = "# Управляющие символы\n\n" + "б" * 9000 + "\x07звонок\x1b[0m и\x0bперенос\n"
    response = client.post(f"{API}/batches", files=[("files", ("ctl.md", text.encode(), "text/markdown"))])
    batch = response.json()
    item = batch["items"][0]
    assert item["parse_status"] == "parsed"
    detail = client.get(f"{API}/batches/{batch['batch_id']}/items/{item['item_id']}").json()
    assert "control_characters_removed" in {d["code"] for d in detail["diagnostics"]}
    row = client.app.state.container.onboarding.store.items(batch["batch_id"])[0]  # type: ignore[attr-defined]
    staged = row["content"]
    assert not any(ord(ch) < 32 and ch not in "\t\n" for ch in staged) and "\x7f" not in staged
    assert "звонок[0m и\nперенос" in staged  # VT is a line break, the rest is dropped
    plan = preview(client, batch, [item["item_id"]])
    result = confirm(client, batch["batch_id"], plan, [item["item_id"]]).json()
    outcome = result["outcomes"][item["item_id"]]
    assert outcome["state"] == "draft_created"
    draft = client.get(f"/api/drafts/{outcome['proposal_id']}").json()
    assert not any(ord(ch) < 32 and ch not in "\t\n" for ch in draft["proposed_content"])


# --- DEF-37: ids that differ only by case are one id, before the confirm ---------------------------------------
def test_def37_case_variant_ids_in_one_batch_are_a_conflict_before_confirm(client: TestClient) -> None:
    batch = batch_of(client, {"a.md": doc("DEMO-CASE-ID", "Case A"), "b.md": doc("demo-case-id", "Case B")})
    items = by_path(batch)
    assert items["a.md"]["parse_status"] == "conflict" and items["b.md"]["parse_status"] == "conflict"
    assert items["b.md"]["excluded"] is True and items["a.md"]["excluded"] is False
    assert any(d["kind"] == "same_id" for d in items["b.md"]["duplicates"])
    assert _patch(client, batch, items["b.md"]["item_id"], excluded=False).status_code == 200
    plan = preview(client, batch, [items["a.md"]["item_id"], items["b.md"]["item_id"]])
    assert not plan["planned"] or len(plan["planned"]) == 1
    assert any(e["code"] == "duplicate_target" for b in plan["blocked"] for e in b["errors"])


def test_def37_a_case_variant_of_an_open_draft_is_flagged_at_upload(client: TestClient) -> None:
    first = batch_of(client, {"a.md": doc("DEMO-CASE-OPEN", "Открытый черновик")})
    assert _confirm_eligible(client, first, "case-open-1").json()["created"] == 1
    second = batch_of(client, {"b.md": doc("demo-case-open", "Тот же ID в другом регистре")})
    (item,) = second["items"]
    assert item["parse_status"] == "conflict"
    assert any(d["kind"] == "open_draft" for d in item["duplicates"])


# --- DEF-40: an exact duplicate cannot be put back into the import ----------------------------------------------
def test_def40_an_exact_copy_cannot_be_re_included(client: TestClient) -> None:
    same = "# Точная копия\n\nSYNTHETIC одинаковый текст.\n"
    batch = batch_of(client, {"copy1.md": same, "copy2.md": same})
    items = by_path(batch)
    copy2 = items["copy2.md"]["item_id"]
    assert items["copy2.md"]["parse_status"] == "duplicate"
    for body in ({"excluded": False}, {"excluded": False, "operation": "create"}, {"operation": "create"}):
        refused = _patch(client, batch, copy2, **body)
        assert refused.status_code == 422 and refused.json()["code"] == "item_duplicate", body
    plan = preview(client, batch, [items["copy1.md"]["item_id"], copy2])
    assert [p["item_id"] for p in plan["planned"]] == [items["copy1.md"]["item_id"]]
    assert {e["code"] for b in plan["blocked"] for e in b["errors"]} >= {"item_duplicate"}
    before = len(_drafts(client))
    assert _confirm_eligible(client, batch, "dup-copy-1").json()["created"] == 1
    assert len(_drafts(client)) == before + 1


def test_def40_a_file_identical_to_the_current_document_cannot_become_an_update(client: TestClient) -> None:
    existing = client.get("/api/documents/SEM-ARCH-001").json()
    batch = batch_of(client, {"same.md": existing["raw"]})
    (item,) = batch["items"]
    assert item["parse_status"] == "duplicate"
    refused = _patch(client, batch, item["item_id"], operation="update")
    assert refused.status_code == 422 and refused.json()["code"] == "item_duplicate"


# --- DEF-09: the same file imported again while its draft is open is a duplicate, not a second draft ------------
def test_def09_reimporting_the_same_archive_creates_no_second_draft(client: TestClient) -> None:
    archive = {"a.md": doc("DEMO-REIMP-1", "С YAML"), "noyaml.md": NO_YAML}
    first = batch_of(client, archive)
    result = _confirm_eligible(client, first, "reimport-1").json()
    assert result["created"] == 2
    noyaml_draft = next(
        o for i, o in result["outcomes"].items() if i == by_path(first)["noyaml.md"]["item_id"]
    )
    n_before = len(_drafts(client))
    second = batch_of(client, archive)
    again = by_path(second)["noyaml.md"]
    assert again["parse_status"] == "duplicate" and again["excluded"] is True
    (dup,) = [d for d in again["duplicates"] if d["kind"] == "open_draft"]
    assert dup["document_id"] == noyaml_draft["document_id"]
    assert any(d["kind"] == "open_draft" for d in by_path(second)["a.md"]["duplicates"])
    _confirm_eligible(client, second, "reimport-2")
    assert len(_drafts(client)) == n_before
    refused = _patch(client, second, again["item_id"], excluded=False)
    assert refused.status_code == 422 and refused.json()["code"] == "item_duplicate"


def test_def09_after_the_draft_is_discarded_the_file_can_be_imported_again(client: TestClient) -> None:
    first = batch_of(client, {"noyaml.md": NO_YAML})
    outcome = next(iter(_confirm_eligible(client, first, "discard-1").json()["outcomes"].values()))
    assert client.delete(f"/api/drafts/{outcome['proposal_id']}").status_code == 204
    again = batch_of(client, {"noyaml.md": NO_YAML})["items"][0]
    assert again["parse_status"] == "parsed" and not again["duplicates"]


def test_def09_another_authors_open_draft_is_not_revealed(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    first = batch_of(client, {"noyaml.md": NO_YAML})
    _confirm_eligible(client, first, "author-1")
    store = client.app.state.container.proposals._store  # type: ignore[attr-defined]
    with store._lock, store._conn:  # the open draft now belongs to someone else
        store._conn.execute("UPDATE proposals SET author = 'someone-else'")
    again = batch_of(client, {"noyaml.md": NO_YAML})["items"][0]
    assert again["parse_status"] == "parsed" and not again["duplicates"]


def test_def09_a_body_equal_to_a_document_of_the_base_is_existing_content(client: TestClient) -> None:
    existing = client.get("/api/documents/SEM-ARCH-001").json()
    body = existing["raw"].split("\n---", 1)[1].split("\n", 1)[1]
    (item,) = batch_of(client, {"arch-copy.md": body})["items"]
    assert item["parse_status"] == "duplicate" and item["excluded"] is True
    assert [(d["kind"], d["document_id"]) for d in item["duplicates"]] == [
        ("existing_content", "SEM-ARCH-001")
    ]


# --- DEF-39: an interrupted confirm says exactly what was created ------------------------------------------------
@pytest.fixture
def lenient(settings_factory: Callable[..., Settings]) -> Any:
    app = create_app(settings_factory())
    app.state.container.knowledge.today = lambda: TEST_TODAY
    with TestClient(
        app, base_url="http://localhost", headers=CLIENT_HEADERS, raise_server_exceptions=False
    ) as client:
        yield client


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (sqlite3.OperationalError("database is locked"), 503, "storage_busy"),
        (RuntimeError("synthetic crash in draft creation"), 500, "confirm_interrupted"),
    ],
)
def test_def39_an_interrupted_confirm_reports_the_drafts_already_created(
    lenient: TestClient, monkeypatch: pytest.MonkeyPatch, failure: Exception, status: int, code: str
) -> None:
    batch = batch_of(lenient, five("PART"))
    ids = [i["item_id"] for i in batch["items"]]
    plan = preview(lenient, batch, ids)
    proposals = lenient.app.state.container.proposals  # type: ignore[attr-defined]
    real = proposals.create_imported
    calls = {"n": 0}

    async def third_fails(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 3:
            raise failure
        return await real(*args, **kwargs)

    monkeypatch.setattr(proposals, "create_imported", third_fails)
    interrupted = confirm(lenient, batch["batch_id"], plan, ids, "part-key-1")
    body = interrupted.json()
    assert interrupted.status_code == status and body["code"] == code
    assert "не сохранены" not in body["message"] and "2 из 5" in body["message"]
    assert body["details"]["created"] == 2 and body["details"]["pending"] == 3
    assert body["details"]["retryable"] is True
    assert len([d for d in _drafts(lenient) if d["document_id"].startswith("DEMO-PART-")]) == 2
    monkeypatch.setattr(proposals, "create_imported", real)
    healed = confirm(lenient, batch["batch_id"], plan, ids, "part-key-1")
    assert healed.status_code == 200 and healed.json()["failed"] == 0
    assert len([d for d in _drafts(lenient) if d["document_id"].startswith("DEMO-PART-")]) == 5


def test_def39_a_failure_before_any_draft_says_nothing_was_created(
    lenient: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = batch_of(lenient, five("NONE"))
    ids = [i["item_id"] for i in batch["items"]]
    plan = preview(lenient, batch, ids)
    proposals = lenient.app.state.container.proposals  # type: ignore[attr-defined]

    async def always_fails(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("synthetic crash")

    monkeypatch.setattr(proposals, "create_imported", always_fails)
    body = confirm(lenient, batch["batch_id"], plan, ids, "none-key-1").json()
    assert body["code"] == "confirm_interrupted" and body["details"]["created"] == 0
    assert "0 из 5" in body["message"]


# --- DEF-05: a closed batch keeps no file text anywhere in the app-state database --------------------------------
@pytest.mark.parametrize("close", ["cancel", "expire"])
def test_def05_no_staged_quote_survives_in_any_table_or_in_the_file(client: TestClient, close: str) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE, "denial.md": DENIAL_FILE})
    markers = ("writes `model_code` into", "does not write into")
    container = client.app.state.container  # type: ignore[attr-defined]
    if close == "cancel":
        assert client.post(f"{API}/batches/{batch['batch_id']}/cancel").status_code == 200
    else:
        container.onboarding.store.expire(time.time() + 365 * 24 * 3600)
    path = container.settings.app_state_file
    with sqlite3.connect(str(path)) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        dump = json.dumps(
            {t: [list(map(str, r)) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables},  # noqa: S608
            ensure_ascii=False,
        )
    raw = path.read_bytes()
    for marker in markers:
        assert marker not in dump, (close, marker)
        assert marker.encode() not in raw, (close, marker)  # secure_delete: not even in freed pages


# --- DEF-14 (backend): risky markup is neutralised AND named to the reviewer ------------------------------------
RISKY_TAIL = (
    "\n\n<script>alert('x')</script>\n\n<img src=x onerror=alert(1)>\n\n[нажми](javascript:alert(1))\n\n"
    "<iframe src='https://example.invalid'></iframe>\n"
)


def test_def14_risky_markup_beyond_the_preview_window_is_a_warning(client: TestClient) -> None:
    text = "# Опасная разметка\n\n" + "Обычный текст абзаца. " * 1200 + RISKY_TAIL  # past 20 000 characters
    assert text.index("<script>") > 20_000
    batch = batch_of(client, {"risky.md": text, "plain.md": NO_YAML})
    items = by_path(batch)
    risky, plain = items["risky.md"], items["plain.md"]
    assert risky["risky_markup"] is True and plain["risky_markup"] is False
    detail = client.get(f"{API}/batches/{batch['batch_id']}/items/{risky['item_id']}").json()
    (diag,) = [d for d in detail["diagnostics"] if d["code"] == "risky_markup"]
    assert diag["severity"] == "warning" and risky["warnings"] >= 1
    for named in ("<script>", "javascript:", "обработчик", "<iframe>"):
        assert named in diag["message"], named
    assert "<script>" not in detail["preview_html"]  # the sanitiser is unchanged
    plan = preview(client, batch, [risky["item_id"]])
    outcome = confirm(client, batch["batch_id"], plan, [risky["item_id"]]).json()["outcomes"][
        risky["item_id"]
    ]
    draft = client.get(f"/api/drafts/{outcome['proposal_id']}").json()
    assert (
        "<script>alert('x')</script>" in draft["proposed_content"]
    )  # detection only: the draft text is the file


def test_def14_the_word_javascript_in_prose_is_not_risky(client: TestClient) -> None:
    text = "# Языки\n\nСинтетический текст: язык javascript: пример синтаксиса, а также onclick как слово.\n"
    (item,) = batch_of(client, {"prose.md": text})["items"]
    assert item["risky_markup"] is False


# --- DEF-15 (backend): a failed parse can be retried, bounded and without drafts --------------------------------
def _slow_first(monkeypatch: pytest.MonkeyPatch, name: str) -> dict[str, bool]:
    from app.services.onboarding import analysis

    real, state = analysis.parse_file, {"slow": True}

    def maybe_slow(path: str, *args: Any, **kwargs: Any) -> Any:
        if path == name and state["slow"]:
            time.sleep(0.8)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(analysis, "parse_file", maybe_slow)
    return state


def _reparse(client: TestClient, batch_id: str, revisions: dict[str, int]) -> Any:
    return client.post(
        f"{API}/batches/{batch_id}/reparse",
        json={"item_ids": list(revisions), "expected_revisions": revisions},
    )


def test_def15_a_timed_out_file_is_reparsed_and_nothing_else_happens(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_factory(onboarding_file_seconds=0.3)
    state = _slow_first(monkeypatch, "slow.md")
    batch = batch_of(client, {"slow.md": "# Медленный\n\nSYNTHETIC текст.\n", "ok.md": NO_YAML})
    slow = by_path(batch)["slow.md"]
    assert slow["parse_status"] == "invalid" and slow["retryable"] is True
    assert by_path(batch)["ok.md"]["retryable"] is False
    drafts_before = len(_drafts(client))
    state["slow"] = False
    stale = _reparse(client, batch["batch_id"], {slow["item_id"]: slow["revision"] + 5})
    assert stale.status_code == 409 and stale.json()["code"] == "stale_revision"
    done = _reparse(client, batch["batch_id"], {slow["item_id"]: slow["revision"]})
    assert done.status_code == 200, done.text
    again = by_path(done.json())["slow.md"]
    assert again["item_id"] == slow["item_id"] and again["parse_status"] == "parsed"
    assert again["retryable"] is False and again["revision"] > slow["revision"]
    assert done.json()["revision"] > batch["revision"]
    detail = client.get(f"{API}/batches/{batch['batch_id']}/items/{slow['item_id']}").json()
    assert "analysis_timeout" not in {d["code"] for d in detail["diagnostics"]}
    assert detail["title"] == "Медленный"
    repeat = _reparse(client, batch["batch_id"], {slow["item_id"]: slow["revision"]})  # a retried request
    assert repeat.status_code == 200 and by_path(repeat.json())["slow.md"]["revision"] == again["revision"]
    assert len(_drafts(client)) == drafts_before
    store = client.app.state.container.onboarding.store  # type: ignore[attr-defined]
    assert store.raw(batch["batch_id"], slow["item_id"]) is None  # the kept bytes are dropped once parsed


def test_def15_a_missing_parser_can_be_retried_once_it_is_available(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.onboarding import parsing
    from tests.test_onboarding_resources import docx_with_prose

    monkeypatch.setattr(parsing, "parser_available", lambda kind: kind != "docx")
    response = client.post(
        f"{API}/batches", files=[("files", ("a.docx", docx_with_prose(20, 1), "application/octet-stream"))]
    )
    (item,) = response.json()["items"]
    assert item["parse_status"] == "unsupported" and item["retryable"] is True
    monkeypatch.undo()
    done = _reparse(client, response.json()["batch_id"], {item["item_id"]: item["revision"]})
    assert done.status_code == 200 and done.json()["items"][0]["parse_status"] == "parsed"


def test_def15_only_retryable_failures_can_be_reparsed(client: TestClient) -> None:
    files = {"bin.md": b"\x00\x01binary", "../evil.md": "# Evil\n", "ok.md": NO_YAML}
    batch = batch_of(client, files)
    items = {i["path"].rsplit("/", 1)[-1]: i for i in batch["items"]}
    store = client.app.state.container.onboarding.store  # type: ignore[attr-defined]
    for name in ("bin.md", "evil.md"):
        item = items[name]
        assert item["retryable"] is False and store.raw(batch["batch_id"], item["item_id"]) is None
        refused = _reparse(client, batch["batch_id"], {item["item_id"]: item["revision"]})
        assert refused.status_code == 422 and refused.json()["code"] == "item_not_retryable", name
    ok = items["ok.md"]  # already parsed: a no-op, never an error
    assert _reparse(client, batch["batch_id"], {ok["item_id"]: ok["revision"]}).status_code == 200


def test_def15_kept_bytes_count_toward_the_quota_and_leave_with_the_batch(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_factory(onboarding_file_seconds=0.3)
    _slow_first(monkeypatch, "slow.md")
    batch = batch_of(client, {"slow.md": "# Медленный\n\nSYNTHETIC маркер-сырых-байтов.\n"})
    (item,) = batch["items"]
    store = client.app.state.container.onboarding.store  # type: ignore[attr-defined]
    assert store.raw(batch["batch_id"], item["item_id"]) is not None
    assert store.batch(batch["batch_id"])["staged_bytes"] > 0
    assert client.post(f"{API}/batches/{batch['batch_id']}/cancel").status_code == 200
    assert store.raw(batch["batch_id"], item["item_id"]) is None
    refused = _reparse(client, batch["batch_id"], {item["item_id"]: item["revision"] + 1})
    assert refused.status_code == 409 and refused.json()["code"] == "batch_closed"
    path = client.app.state.container.settings.app_state_file  # type: ignore[attr-defined]
    assert "маркер-сырых-байтов".encode() not in path.read_bytes()
