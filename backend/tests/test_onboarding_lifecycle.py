"""M8 release remediation, phase 2 (independent audit M8–M10): the lifecycle of staged files — duplicates across
batches and case variants (DEF-09, DEF-37, DEF-40), control characters (DEF-38), an honest partial confirm
(DEF-39), and what a closed batch keeps in the WHOLE app-state database (DEF-05). Synthetic files only."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.test_onboarding import confirm, preview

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
