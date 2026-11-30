"""M8 release remediation, phase 1 (independent audit M8–M10 at b86da94): regression tests named after the audit
defect ids. Synthetic files only; fake credentials are assembled at runtime."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import CLIENT_HEADERS, TEST_TODAY
from tests.test_onboarding import VALID, batch_of, by_path, confirm, preview, zip_bytes
from tests.test_onboarding_relations import DATASET_FILE, DENIAL_FILE, FLOW_FILE, item_detail

API = "/api/onboarding"


def doc(doc_id: str, title: str, body: str = "SYNTHETIC текст для проверки.") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: {title}\ntype: integration\nstatus: draft\nowner: demo-team\ntags: [demo]\n"
        f"synthetic: true\n---\n# {title}\n\n{body}\n"
    )


def _patch(client: TestClient, batch: dict[str, Any], item_id: str, **body: Any) -> Any:
    url = f"{API}/batches/{batch['batch_id']}/items/{item_id}"
    detail = client.get(url).json()
    return client.patch(url, json={"expected_revision": detail["revision"], **body})


def _all_rows(client: TestClient, batch_id: str) -> str:
    store = client.app.state.container.onboarding.store  # type: ignore[attr-defined]
    return json.dumps([dict(r) for r in store.items(batch_id)], ensure_ascii=False)


# --- DEF-02: a long file name (or any failure of one file) never fails the whole upload --------------------------
def test_def02_a_basename_of_201_to_255_characters_is_one_ordinary_row(client: TestClient) -> None:
    long_name = "Очень_длинное_имя_файла_" * 9 + ".md"  # 220 characters, the full path ≤ 255
    assert 200 < len(long_name) <= 255
    batch = batch_of(client, {long_name: "# Заголовок\n\nSYNTHETIC текст.\n", "ok.md": VALID})
    items = by_path(batch)
    assert set(items) == {long_name, "ok.md"}
    assert items[long_name]["parse_status"] == "parsed"


def test_def02_an_unexpected_failure_of_one_file_is_a_refused_row(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.onboarding.analysis as analysis

    real = analysis._analyze_file

    async def flaky(user: Any, incoming: Any, *args: Any) -> Any:
        if incoming.path == "broken.md":
            raise RuntimeError("synthetic parser bug")
        return await real(user, incoming, *args)

    monkeypatch.setattr(analysis, "_analyze_file", flaky)
    batch = batch_of(client, {"broken.md": "# Сломанный\n\nТекст.\n", "ok.md": VALID})
    items = by_path(batch)
    assert items["ok.md"]["parse_status"] == "parsed"
    broken = item_detail(client, batch, "broken.md")
    assert broken["parse_status"] == "invalid"
    assert [d["code"] for d in broken["diagnostics"]] == ["analysis_failed"]


# --- DEF-04: the PATCH accepts exactly what the draft accepts -------------------------------------------------------
def test_def04_owner_longer_than_the_draft_allows_is_refused_at_patch_time(client: TestClient) -> None:
    batch = batch_of(client, {"b.md": "# Без YAML\n\nSYNTHETIC.\n"})
    item_id = batch["items"][0]["item_id"]
    refused = _patch(client, batch, item_id, fields={"owner": "o" * 150})
    assert refused.status_code == 422 and refused.json()["details"]["max_length"] == 100
    assert _patch(client, batch, item_id, fields={"owner": "o" * 100}).status_code == 200
    plan = preview(client, batch, [item_id])
    result = confirm(client, batch["batch_id"], plan, [item_id])
    assert result.status_code == 200 and result.json()["outcomes"][item_id]["state"] == "draft_created"


def test_def04_a_value_the_draft_refuses_is_that_files_outcome_not_a_500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.onboarding.service as service

    batch = batch_of(
        client, {"a.md": "# Первый без YAML\n\nSYNTHETIC.\n", "b.md": doc("DEMO-REM-B", "Второй")}
    )
    ids = [i["item_id"] for i in batch["items"]]
    plan = preview(client, batch, ids)
    real = service.NewDocumentMetadata

    def refusing(**kwargs: Any) -> Any:
        return real(**{**kwargs, "owner": "x" * 150})  # a limit the plan did not know about

    monkeypatch.setattr(service, "NewDocumentMetadata", refusing)
    result = confirm(client, batch["batch_id"], plan, ids)
    assert result.status_code == 200, result.text
    outcomes = {by_path(batch)[p]["item_id"]: p for p in ("a.md", "b.md")}
    body = result.json()
    states = {outcomes[k]: v for k, v in body["outcomes"].items()}
    assert states["a.md"]["state"] == "draft_failed" and states["a.md"]["code"] == "draft_invalid"
    assert "x" * 20 not in states["a.md"]["message"]  # the refused value (file text) is never echoed
    assert states["b.md"]["state"] == "draft_created" and body["state"] == "partially_confirmed"


def test_def04_more_than_25_selected_relations_are_refused() -> None:
    from pydantic import ValidationError

    from app.domain.onboarding import ItemPatch

    with pytest.raises(ValidationError):
        ItemPatch(expected_revision=1, selected_relations=[f"r{i}" for i in range(26)])


# --- DEF-03: cancel and edits racing a running confirm ----------------------------------------------------------------
def _gated_app(settings_factory: Callable[..., Settings]) -> tuple[Any, asyncio.Event, asyncio.Event]:
    app = create_app(settings_factory())
    container = app.state.container
    container.knowledge.today = lambda: TEST_TODAY
    gate, entered = asyncio.Event(), asyncio.Event()
    real = container.proposals.create_imported
    calls = {"n": 0}

    async def gated(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:  # the first file pauses inside draft creation
            entered.set()
            await gate.wait()
        return await real(*args, **kwargs)

    container.proposals.create_imported = gated
    return app, gate, entered


async def _staged(
    ac: httpx.AsyncClient, files: dict[str, str]
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    r = await ac.post(
        f"{API}/batches",
        files=[("files", ("b.zip", zip_bytes(files), "application/zip"))],
        data={"source_kind": "zip"},
    )
    assert r.status_code == 201, r.text
    batch = r.json()
    ids = [i["item_id"] for i in sorted(batch["items"], key=lambda i: i["path"])]
    plan = (await ac.post(f"{API}/batches/{batch['batch_id']}/preview", json={"item_ids": ids})).json()
    return batch, ids, plan


def _confirm_body(plan: dict[str, Any], ids: list[str], key: str) -> dict[str, Any]:
    return {
        "expected_revision": plan["revision"],
        "fingerprint": plan["fingerprint"],
        "item_ids": ids,
        "idempotency_key": key,
    }


def test_def03_cancel_during_confirm_stops_after_the_file_in_flight(
    settings_factory: Callable[..., Settings],
) -> None:
    app, gate, entered = _gated_app(settings_factory)
    files = {
        "1-yaml.md": doc("DEMO-CXL-1", "С YAML"),
        "2-noyaml.md": "# Второй без YAML\n\nSYNTHETIC важный текст второго файла.\n",
        "3-yaml.md": doc("DEMO-CXL-3", "Третий с YAML"),
    }

    async def scenario() -> dict[str, Any]:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS, timeout=30
        ) as ac:
            batch, ids, plan = await _staged(ac, files)
            task = asyncio.create_task(
                ac.post(
                    f"{API}/batches/{batch['batch_id']}/confirm", json=_confirm_body(plan, ids, "cxl-0001")
                )
            )
            await asyncio.wait_for(entered.wait(), 10)
            cancel = await ac.post(f"{API}/batches/{batch['batch_id']}/cancel")  # returns at once
            gate.set()
            result = await task
            final = (await ac.get(f"{API}/batches/{batch['batch_id']}")).json()
            return {"cancel": cancel, "result": result, "final": final, "ids": ids}

    out = asyncio.run(scenario())
    assert out["cancel"].status_code == 200 and out["cancel"].json()["state"] == "rejected"
    assert out["result"].status_code == 200, out["result"].text
    body = out["result"].json()
    first, second, third = (body["outcomes"][i] for i in out["ids"])
    assert first["state"] == "draft_created"  # the file in flight finishes from the plan's snapshot
    assert second["code"] == third["code"] == "batch_closed"
    assert body["state"] == "rejected" and out["final"]["state"] == "rejected"  # never reopened
    proposals = app.state.container.proposals._store
    for proposal_id in [first["proposal_id"]]:
        content = proposals.get(proposal_id)["proposed_content"]
        assert content.split("---", 2)[-1].strip(), "a draft is never created from an empty string"


def test_def03_an_edit_during_confirm_waits_and_never_changes_the_planned_draft(
    settings_factory: Callable[..., Settings],
) -> None:
    app, gate, entered = _gated_app(settings_factory)
    files = {"1-yaml.md": doc("DEMO-EDT-1", "Первый"), "2-yaml.md": doc("DEMO-EDT-2", "Второй по плану")}

    async def scenario() -> dict[str, Any]:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS, timeout=30
        ) as ac:
            batch, ids, plan = await _staged(ac, files)
            url = f"{API}/batches/{batch['batch_id']}/items/{ids[1]}"
            revision = (await ac.get(url)).json()["revision"]
            confirm_task = asyncio.create_task(
                ac.post(
                    f"{API}/batches/{batch['batch_id']}/confirm", json=_confirm_body(plan, ids, "edt-0001")
                )
            )
            await asyncio.wait_for(entered.wait(), 10)
            patch_task = asyncio.create_task(
                ac.patch(url, json={"expected_revision": revision, "fields": {"title": "ИЗМЕНЕНО ВО ВРЕМЯ"}})
            )
            await asyncio.sleep(0.05)
            waited = not patch_task.done()  # serialized behind the running confirm
            gate.set()
            result, patched = await confirm_task, await patch_task
            return {"result": result.json(), "patched": patched, "waited": waited, "ids": ids}

    out = asyncio.run(scenario())
    assert out["waited"]
    assert out["patched"].status_code == 409 and out["patched"].json()["code"] == "item_confirmed"
    second = out["result"]["outcomes"][out["ids"][1]]
    content = app.state.container.proposals._store.get(second["proposal_id"])["proposed_content"]
    assert "Второй по плану" in content and "ИЗМЕНЕНО" not in content


# --- DEF-05: cancel and TTL drop every verbatim quote, relation hypotheses included --------------------------------
@pytest.mark.parametrize("close", ["cancel", "expire"])
def test_def05_a_closed_batch_keeps_no_relation_quote(client: TestClient, close: str) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE, "denial.md": DENIAL_FILE})
    markers = ("writes `model_code` into", "does not write into")
    assert all(m in _all_rows(client, batch["batch_id"]) for m in markers)  # control: staged
    container = client.app.state.container  # type: ignore[attr-defined]
    if close == "cancel":
        assert client.post(f"{API}/batches/{batch['batch_id']}/cancel").status_code == 200
    else:
        container.onboarding.store.expire(time.time() + 365 * 24 * 3600)
    db = _all_rows(client, batch["batch_id"])
    api = json.dumps(
        [
            client.get(f"{API}/batches/{batch['batch_id']}/items/{i['item_id']}").json()
            for i in batch["items"]
        ],
        ensure_ascii=False,
    )
    for marker in markers:
        assert marker not in db and marker not in api, (close, marker)
    flow = item_detail(client, batch, "flow.md")
    (rel,) = flow["relation_candidates"]  # what stays: ids, endpoints, the denying file's path
    assert rel["excerpt"] == "" and rel["conflicts"] == [{"path": "denial.md", "excerpt": ""}]


# --- DEF-06: a likely secret never reaches a model prompt and never becomes a draft ----------------------------------
@pytest.fixture
def recorded_ai(client_factory: Callable[..., TestClient]) -> tuple[TestClient, Any]:
    from pydantic import SecretStr

    from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
    from tests.support.scripted_model import Recorder, openai_transport

    client = client_factory()
    container = client.app.state.container  # type: ignore[attr-defined]
    recorder = Recorder()
    container.onboarding.suggester.provider = OpenAICompatibleAIProvider(
        base_url="https://ai.example.test/v1",
        model="scripted",
        api_key=SecretStr(""),
        timeout_seconds=10,
        allowed_hosts=["ai.example.test"],
        transport=openai_transport(recorder),
        instructions=container.instructions,
    )
    return client, recorder


def test_def06_credentials_in_a_staged_file_never_reach_the_model(
    recorded_ai: tuple[TestClient, Any],
) -> None:
    client, recorder = recorded_ai
    fake_gitlab = "glpat-" + "A1b2C3d4E5f6G7h8I9j0"
    fake_aws = "AKIA" + "ABCDEFGHIJKLMNOP"
    files = {
        "token.md": f"# Заметка с токеном\n\nSYNTHETIC. Токен {fake_gitlab} и ключ {fake_aws}.\n",
        "token-yaml.md": doc("DEMO-REM-SEC", "С токеном", f"Токен {fake_gitlab}."),
        "clean.md": "# Чистая заметка\n\nSYNTHETIC текст без секретов про выгрузку данных.\n",
    }
    batch = batch_of(client, files)
    items = by_path(batch)
    for path in ("token.md", "token-yaml.md"):
        detail = item_detail(client, batch, path)
        codes = [d["code"] for d in detail["diagnostics"]]
        assert "secret_detected" in codes and "invalid_yaml" not in codes, (path, codes)
        assert detail["decisions"]["excluded"] is True
        assert fake_gitlab not in json.dumps(detail["diagnostics"], ensure_ascii=False)
    ids = [i["item_id"] for i in batch["items"]]
    states = client.post(f"{API}/batches/{batch['batch_id']}/suggest", json={"item_ids": ids}).json()[
        "states"
    ]
    assert states[items["token.md"]["item_id"]] == states[items["token-yaml.md"]["item_id"]] == "skipped"
    sent = json.dumps(recorder.calls, ensure_ascii=False)
    assert recorder.calls and fake_gitlab not in sent and fake_aws not in sent
    secret_id = items["token.md"]["item_id"]
    assert _patch(client, batch, secret_id, excluded=False).status_code == 200  # the person insists …
    plan = preview(client, batch, [secret_id])
    assert [e["code"] for e in plan["blocked"][0]["errors"]] == ["secret_detected"]  # … it is still no draft


# --- DEF-16: a contradicted relation needs an explicit reason, and the conflict reaches the draft (MR) ---------------
def test_def16_a_contradicted_relation_needs_a_reason_and_the_draft_carries_the_conflict(
    client: TestClient,
) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE, "denial.md": DENIAL_FILE})
    detail = item_detail(client, batch, "flow.md")
    (rel,) = detail["relation_candidates"]
    assert rel["conflicts"]
    url = f"{API}/batches/{batch['batch_id']}/items/{detail['item_id']}"
    refused = client.patch(
        url, json={"expected_revision": detail["revision"], "selected_relations": [rel["relation_id"]]}
    )
    assert refused.status_code == 422 and refused.json()["code"] == "conflict_reason_required"
    reason = "Опровержение устарело: поток включён в ноябре"
    saved = client.patch(
        url,
        json={
            "expected_revision": detail["revision"],
            "selected_relations": [rel["relation_id"]],
            "relation_reasons": {rel["relation_id"]: reason},
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["decisions"]["relation_reasons"] == {rel["relation_id"]: reason}
    ids = [by_path(batch)["flow.md"]["item_id"], by_path(batch)["dataset.md"]["item_id"]]
    plan = preview(client, batch, ids)
    outcome = confirm(client, batch["batch_id"], plan, ids).json()["outcomes"][ids[0]]
    assert outcome["state"] == "draft_created", outcome
    draft = client.get(f"/api/drafts/{outcome['proposal_id']}").json()
    assert "оспорена" in draft["reason"] and "denial.md" in draft["reason"] and reason in draft["reason"]


def test_def16_unticking_the_relation_drops_its_reason(client: TestClient) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE, "denial.md": DENIAL_FILE})
    detail = item_detail(client, batch, "flow.md")
    rel_id = detail["relation_candidates"][0]["relation_id"]
    url = f"{API}/batches/{batch['batch_id']}/items/{detail['item_id']}"
    first = client.patch(
        url,
        json={
            "expected_revision": detail["revision"],
            "selected_relations": [rel_id],
            "relation_reasons": {rel_id: "Верно"},
        },
    ).json()
    cleared = client.patch(
        url, json={"expected_revision": first["revision"], "selected_relations": []}
    ).json()
    assert cleared["decisions"]["relation_reasons"] == {} and cleared["decisions"]["selected_relations"] == []
