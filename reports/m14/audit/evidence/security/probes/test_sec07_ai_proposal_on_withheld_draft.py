"""SEC-07 probe: an AI proposal made ON an UPDATE draft whose base document the reader later loses.

PRE-05 (M14) withholds the UPDATE draft itself («an UPDATE draft stores that document's whole text, its title, the diff»).
An AI proposal over that draft carries the same text (current section text, current title / metadata, quotes) but
`proposal_dependencies` skips `base.document_id` whenever `base.draft_id` is set. Two-world oracle: after the loss the
proposal must name neither the hidden document's id, its title nor its text — like the draft.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_m14_pre05_more_surfaces import (  # noqa: F401
    HIDDEN,
    HIDDEN_TITLE,
    _update_draft,
    env,
    kb,
    m13_leaks,
)

H = {"X-SKH-Client": "test"}


@pytest.mark.parametrize("kind", ["suggest_metadata", "improve_section", "summarize", "check_completeness"])
def test_sec07(env: tuple[TestClient, Any], kind: str) -> None:
    client, repo = env
    draft = _update_draft(client, HIDDEN, "Абзац автора SEC-07.")
    detail = client.get(f"/api/drafts/{draft['id']}", headers=H).json()
    section = next((s for s in ("Назначение", "Описание", "Контекст") if s in detail["proposed_content"]), None)
    body: dict[str, Any] = {"kind": kind, "draft_id": draft["id"]}
    if kind == "improve_section":
        import re
        heads = re.findall(r"^## (.+)$", detail["proposed_content"], flags=re.M)
        body["section"] = heads[0] if heads else section
    made = client.post("/api/ai/proposals", json=body, headers=H)
    print(f"\n[{kind}] propose -> {made.status_code}")
    if made.status_code not in (200, 201):
        print("   ", made.text[:300])
        pytest.skip("kind not available with the mock provider")
    proposal = made.json()
    print("   precondition (H visible) proposal names hidden:", m13_leaks(proposal), "items:", len(proposal["items"]))
    repo.hidden.add(HIDDEN)
    d_after = client.get(f"/api/drafts/{draft['id']}", headers=H).json()
    p_after = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).json()
    listed = client.get("/api/ai/proposals", params={"draft_id": draft["id"]}, headers=H).json()
    print("   draft after loss: withheld=", d_after["withheld"], "names hidden=", m13_leaks(d_after))
    print("   proposal after loss: withheld=", p_after["withheld"], "names hidden=", m13_leaks(p_after))
    print("   proposal list (draft filter) names hidden=", m13_leaks(listed))
    if m13_leaks(p_after):
        text = json.dumps(p_after, ensure_ascii=False)
        for needle in (HIDDEN, HIDDEN_TITLE):
            i = text.find(needle)
            if i >= 0:
                print("   …", text[max(0, i - 120): i + 120].replace("\n", " "))
    assert d_after["withheld"] is True
    assert not m13_leaks(p_after), "the AI proposal re-serves what the withheld draft hides"


def test_sec07_needles_and_accept(env: tuple[TestClient, Any]) -> None:
    from tests.test_m14_pre05_more_surfaces import HIDDEN_PHRASE

    client, repo = env
    draft = _update_draft(client, HIDDEN, "Абзац автора SEC-07.")
    proposal = client.post("/api/ai/proposals", json={"kind": "suggest_metadata", "draft_id": draft["id"]}, headers=H).json()
    repo.hidden.add(HIDDEN)
    p_after = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).json()
    text = json.dumps(p_after, ensure_ascii=False)
    print("\nneedles after loss:", {n: (n in text) for n in (HIDDEN, HIDDEN_TITLE, HIDDEN_PHRASE)})
    for item in p_after["items"]:
        print("   item", item["kind"], item.get("field"), "current=", str(item.get("current"))[:120], "| proposed=", str(item.get("proposed"))[:80])
    ids = [i["id"] for i in p_after["items"] if i["applicable"]]
    from fastapi.testclient import TestClient as TC
    quiet = TC(client.app, base_url="http://localhost", headers={"X-SKH-Client": "test"}, raise_server_exceptions=False)
    acc = quiet.post(f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": ids})
    print("   accept ->", acc.status_code, acc.text[:200])
    rej_draft = client.get(f"/api/drafts/{draft['id']}", headers=H).json()
    print("   draft after accept attempt: withheld=", rej_draft["withheld"], "edit_version=", rej_draft["edit_version"])
