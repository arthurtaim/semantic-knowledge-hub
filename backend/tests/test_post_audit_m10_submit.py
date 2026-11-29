"""Post-audit remediation of M10 promotion (targeted re-audit of 4e5336c, R-3 / R-6).

DEF-33: a submit creates drafts only for the diff a reviewer saw — `preview_fingerprint` is REQUIRED and binds the
resulting diff of every target document, its base revision and the reader's entity graph, not only candidate rows.
DEF-48: an entity the reader cannot see is indistinguishable from one that exists nowhere — in the list, the detail,
review, preview, the preview fingerprint, submit and the computed state. Synthetic documents only."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.entities import normalize_label
from app.domain.models import UserContext
from tests.conftest import write_doc
from tests.support.work_identity import ServerSideTestIdentity
from tests.test_relationship_discovery import API, candidates, doc, kb, review, run  # noqa: F401 — `kb` is a fixture


# --- helpers ----------------------------------------------------------------------------------------------------------
def accepted(client: TestClient, predicate: str, source: str = "DEMO-RD-A") -> dict[str, Any]:
    cand = next(c for c in candidates(client) if c["predicate"] == predicate and c["source_doc_id"] == source)
    response = review(client, cand, "accept")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def preview(client: TestClient, ids: list[str]) -> dict[str, Any]:
    response = client.post(f"{API}/candidates/preview-promotion", json={"candidate_ids": ids})
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def submit(client: TestClient, ids: list[str], request_id: str, fingerprint: str | None) -> Any:
    body: dict[str, Any] = {"candidate_ids": ids, "client_request_id": request_id}
    if fingerprint is not None:
        body["preview_fingerprint"] = fingerprint
    return client.post(f"{API}/candidates/submit", json=body)


def drafts(client: TestClient, prefix: str = "DEMO-RD") -> list[dict[str, Any]]:
    return [d for d in client.get("/api/drafts").json()["items"] if d["document_id"].startswith(prefix)]


def added(plan_doc: dict[str, Any]) -> list[str]:
    return [line["text"] for line in plan_doc["diff"] if line["kind"] == "add"]


def draft_added(client: TestClient, proposal_id: str) -> list[str]:
    detail = client.get(f"/api/drafts/{proposal_id}").json()
    base = detail["base_content"].splitlines()
    return [line for line in detail["proposed_content"].splitlines() if line not in base]


def one(client: TestClient, doc_id: str) -> dict[str, Any]:
    (found,) = [c for c in candidates(client, state="all") if c["source_doc_id"] == doc_id]
    return found


def as_guest(client: TestClient, hidden: set[str]) -> None:
    """From now on the client is `guest`, whose snapshot lacks `hidden` — recomputed on every call, so a sync is seen."""
    container = client.app.state.container  # type: ignore[attr-defined]
    knowledge = container.knowledge
    original = knowledge.snapshot

    async def scoped(user: UserContext) -> Any:
        full = await original(user)
        if user.user_id != "guest":
            return full
        kept = [d for d in full.documents.values() if d.id not in hidden]
        return assemble_snapshot(kept, f"{full.version}-guest", [])

    knowledge.snapshot = scoped
    identity = ServerSideTestIdentity()
    identity.current = UserContext(user_id="guest", display_name="Guest", roles=[], is_demo=True)
    container.identity = identity


def masked(value: Any, *pairs: tuple[str, str]) -> Any:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    for old, new in pairs:
        text = text.replace(old, new)
    return json.loads(text)


def opaque(triple: str) -> str:
    return hashlib.sha256(triple.encode()).hexdigest()[:20]


# --- R-3 / DEF-33 -----------------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("kb")
def test_def33_a_submit_without_a_fingerprint_is_refused_and_creates_nothing(
    client_factory: Callable[..., TestClient],
) -> None:
    """The re-audit bypass: A was previewed, A+B+C were sent without a fingerprint → 200 and drafts. Now → 422."""
    client = client_factory()
    run(client, mode="rules")
    a, b = accepted(client, "writes_to"), accepted(client, "applies_to")
    c = accepted(client, "writes_to", source="DEMO-RD-B")
    preview(client, [a["id"]])
    for ids, rid in (([a["id"], b["id"], c["id"]], "pd-nofp-0001"), ([a["id"]], "pd-nofp-0002")):
        refused = submit(client, ids, rid, None)
        assert refused.status_code == 422, refused.text
        body = refused.json()
        assert body["code"] == "invalid_request"
        assert {"loc": ["body", "preview_fingerprint"], "type": "missing"} in body["details"]["fields"]
    assert drafts(client) == []
    for cand in (a, b, c):
        assert (
            client.get(f"{API}/candidates/{cand['id']}").json()["review_state"] == "accepted_for_submission"
        )


ENDPOINT_REGISTRY = doc(
    "DEMO-RD-REG",
    "# Реестр\n\nСинтетический реестр сущностей альфа.\n",
    extra="entities:\n  - key: INT-ALPHA-DEMO\n    kind: integration\n    name: Поток альфа\n"
    "  - key: DATASET-ALPHA-DEMO\n    kind: dataset\n    name: Датасет альфа\n",
)


@pytest.mark.usefixtures("kb")
def test_def33_a_graph_change_after_the_preview_changes_the_diff_and_invalidates_it(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """The re-audit bypass: after the preview another approved document declares both endpoint entities. The candidate
    rows are unchanged, but the draft would no longer add the `entities:` lines the reviewer saw → 409, no draft; a
    fresh preview shows the new diff, and the draft is exactly that diff."""
    client = client_factory()
    run(client, mode="rules")
    a = accepted(client, "writes_to")
    first = preview(client, [a["id"]])
    (shown,) = first["documents"]
    assert any(
        "key: INT-ALPHA-DEMO" in line for line in added(shown)
    )  # the preview declared the new entities
    write_doc(workspace, "DEMO-RD-REG.md", ENDPOINT_REGISTRY)
    assert client.post("/api/index/sync").status_code in (200, 202)
    stale = submit(client, [a["id"]], "pd-graph-0001", first["fingerprint"])
    assert (stale.status_code, stale.json()["code"]) == (409, "preview_mismatch"), stale.text
    assert drafts(client) == []
    second = preview(client, [a["id"]])
    assert second["fingerprint"] != first["fingerprint"]
    (fresh,) = second["documents"]
    assert added(fresh) != added(shown) and not any("key: INT-ALPHA-DEMO" in line for line in added(fresh))
    created = submit(client, [a["id"]], "pd-graph-0002", second["fingerprint"])
    assert created.status_code == 200, created.text
    (proposal,) = created.json()["proposals"]
    assert sorted(draft_added(client, proposal["id"])) == sorted(added(fresh))


@pytest.mark.usefixtures("kb")
def test_def33_a_graph_change_that_keeps_the_diff_still_invalidates_the_preview(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """The preview also showed the check and the graph impact. Another document now declares the same key with a
    different kind: the YAML lines stay the same, the reader's graph (and so the check) does not → 409. The new
    preview says the change is no longer valid, and the server refuses it too (not only the disabled button)."""
    client = client_factory()
    run(client, mode="rules")
    a = accepted(client, "writes_to")
    first = preview(client, [a["id"]])
    assert first["documents"][0]["valid"] is True
    write_doc(
        workspace,
        "DEMO-RD-REG.md",
        doc(
            "DEMO-RD-REG",
            "# Реестр\n\nСинтетический реестр.\n",
            extra="entities:\n  - key: INT-ALPHA-DEMO\n    kind: system\n    name: Система альфа\n",
        ),
    )
    assert client.post("/api/index/sync").status_code in (200, 202)
    second = preview(client, [a["id"]])
    assert added(second["documents"][0]) == added(first["documents"][0])  # the same YAML lines …
    stale = submit(client, [a["id"]], "pd-impact-0001", first["fingerprint"])
    assert (stale.status_code, stale.json()["code"]) == (409, "preview_mismatch"), (
        stale.text
    )  # … another graph
    assert second["documents"][0]["valid"] is False and second["documents"][0]["issues"]
    invalid = submit(client, [a["id"]], "pd-impact-0002", second["fingerprint"])
    assert (invalid.status_code, invalid.json()["code"]) == (422, "declaration_invalid"), invalid.text
    assert invalid.json()["details"]["issues"] == second["documents"][0]["issues"]
    assert drafts(client) == []


@pytest.mark.usefixtures("kb")
def test_def33_an_exact_replay_still_returns_the_same_draft(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    run(client, mode="rules")
    a = accepted(client, "writes_to")
    fingerprint = preview(client, [a["id"]])["fingerprint"]
    first = submit(client, [a["id"]], "pd-replay-0001", fingerprint)
    again = submit(client, [a["id"]], "pd-replay-0001", fingerprint)
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert first.json()["proposals"][0]["id"] == again.json()["proposals"][0]["id"]
    assert len(drafts(client)) == 1


@pytest.mark.usefixtures("kb")
def test_def33_the_same_selection_in_another_order_is_the_same_diff(
    client_factory: Callable[..., TestClient],
) -> None:
    """Declarations follow the text, not the click order: A+B previewed, B+A submitted → the same diff, accepted, and
    the draft adds exactly the previewed lines."""
    client = client_factory()
    run(client, mode="rules")
    a, b = accepted(client, "writes_to"), accepted(client, "applies_to")
    plan = preview(client, [a["id"], b["id"]])
    assert preview(client, [b["id"], a["id"]])["fingerprint"] == plan["fingerprint"]
    created = submit(client, [b["id"], a["id"]], "pd-order-0001", plan["fingerprint"])
    assert created.status_code == 200, created.text
    (proposal,) = created.json()["proposals"]
    assert draft_added(client, proposal["id"]) == added(plan["documents"][0])


@pytest.mark.usefixtures("kb")
def test_def33_a_selection_partly_submitted_meanwhile_is_not_the_shown_diff(
    client_factory: Callable[..., TestClient],
) -> None:
    """A+B of one document previewed; meanwhile A alone went into its own draft. The A+B submit would now create a draft
    with B's lines only — not the diff that was shown → 409, nothing new."""
    client = client_factory()
    run(client, mode="rules")
    a, b = accepted(client, "writes_to"), accepted(client, "applies_to")
    both = preview(client, [a["id"], b["id"]])["fingerprint"]
    alone = submit(client, [a["id"]], "pd-part-0001", preview(client, [a["id"]])["fingerprint"])
    assert alone.status_code == 200, alone.text
    late = submit(client, [a["id"], b["id"]], "pd-part-0002", both)
    assert (late.status_code, late.json()["code"]) == (409, "preview_mismatch"), late.text
    assert len(drafts(client)) == 1
    assert client.get(f"{API}/candidates/{b['id']}").json()["review_state"] == "accepted_for_submission"


# --- R-6 / DEF-48 -----------------------------------------------------------------------------------------------------
PD_REGISTRY = doc(
    "PD-REG",
    "# Реестр PD\n\nСинтетический реестр для проверки.\n",
    extra="entities:\n  - key: INT-PD-FEED\n    kind: integration\n    name: Поток PD\n",
)
PD_SECRET = doc(
    "PD-SECRET",
    "# Закрытый реестр\n\nСинтетика.\n",
    extra=(
        "entities:\n"
        "  - key: DATASET-PD-HIDDEN\n    kind: dataset\n    name: Закрытый набор PD\n"
        "  - key: ARCH-PD-STORE\n    kind: system\n    name: Закрытое хранилище PD\n"
        "  - key: SYS-PD-STAGE-B\n    kind: system\n    name: STAGEPD\n    scope: BETA\n"
    ),
)
HIDDEN_KEY = "DATASET-PD-HIDDEN"
NOWHERE_KEY = "DATASET-PD-NOWHERE"


def _pd_workspace(workspace: Path) -> None:
    write_doc(workspace, "PD-REG.md", PD_REGISTRY)
    write_doc(workspace, "PD-SECRET.md", PD_SECRET)
    write_doc(workspace, "PD-H.md", doc("PD-H", f"# H\n\nINT-PD-FEED writes into dataset {HIDDEN_KEY}.\n"))
    write_doc(workspace, "PD-N.md", doc("PD-N", f"# N\n\nINT-PD-FEED writes into dataset {NOWHERE_KEY}.\n"))


def test_def48_a_hidden_key_is_shown_reviewed_previewed_and_submitted_like_a_key_that_exists_nowhere(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _pd_workspace(workspace)
    client = client_factory()
    run(client, mode="rules")
    owner_h = one(client, "PD-H")
    assert owner_h["object"]["entity_id"] == f"ent:dataset:{HIDDEN_KEY}"  # the actor resolves it
    as_guest(client, {"PD-SECRET"})
    h, n = one(client, "PD-H"), one(client, "PD-N")
    to_n = ((HIDDEN_KEY, NOWHERE_KEY), ("PD-H", "PD-N"))
    for view_h, view_n in ((h, n), (client.get(f"{API}/candidates/{h['id']}").json(), None)):
        view_n = view_n or client.get(f"{API}/candidates/{n['id']}").json()
        assert masked(view_h["object"], *to_n) == view_n["object"]
        assert view_h["object"]["resolution"] == "new" and view_h["object"]["kind"] == "dataset"
        assert view_h["object"]["proposed_key"] == HIDDEN_KEY
        assert view_h["conflicts"] == view_n["conflicts"] == []
        assert view_h["supporting_documents"] == view_n["supporting_documents"] == 1
        blob = json.dumps(view_h, ensure_ascii=False)
        assert (
            "Закрытый набор PD" not in blob
            and "PD-SECRET" not in blob
            and f"ent:dataset:{HIDDEN_KEY}" not in blob
        )
    for view, key in (
        (h, HIDDEN_KEY),
        (n, NOWHERE_KEY),
    ):  # one formula: the reader's ends, a name they do not know
        assert view["triple_key"] == opaque(
            f"ent:integration:INT-PD-FEED|writes_to|label:{normalize_label(key)}"
        )
    assert h["triple_key"] != owner_h["triple_key"]
    # review, preview and submit answer the same for both
    acc_h, acc_n = review(client, h, "accept"), review(client, n, "accept")
    assert acc_h.status_code == acc_n.status_code == 200, (acc_h.text, acc_n.text)
    plan_h, plan_n = preview(client, [h["id"]]), preview(client, [n["id"]])
    (doc_h,), (doc_n,) = plan_h["documents"], plan_n["documents"]
    assert doc_h["valid"] and doc_n["valid"] and doc_h["issues"] == doc_n["issues"] == []
    assert masked(added(doc_h), *to_n) == added(doc_n)
    assert masked(doc_h["impact"], *to_n) == doc_n["impact"]
    assert f"ent:dataset:{HIDDEN_KEY}" in {e["id"] for e in doc_h["impact"]["new_entities"]}
    sub_h = submit(client, [h["id"]], "pd-hidden-0001", plan_h["fingerprint"])
    sub_n = submit(client, [n["id"]], "pd-nowhere-0001", plan_n["fingerprint"])
    assert sub_h.status_code == sub_n.status_code == 200, (sub_h.text, sub_n.text)
    added_h = draft_added(client, sub_h.json()["proposals"][0]["id"])
    added_n = draft_added(client, sub_n.json()["proposals"][0]["id"])
    assert masked(added_h, *to_n) == added_n


def test_def48_the_preview_fingerprint_does_not_depend_on_the_hidden_resolution(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """The fingerprint is computed from what the reader sees: storing the end as a key that exists nowhere (instead of
    the hidden entity it resolved to for the actor) changes nothing for the guest — no hash of a hidden id to test."""
    _pd_workspace(workspace)
    client = client_factory()
    run(client, mode="rules")
    as_guest(client, {"PD-SECRET"})
    h = one(client, "PD-H")
    assert review(client, h, "accept").status_code == 200, h
    hidden_fp = preview(client, [h["id"]])["fingerprint"]
    store = client.app.state.container.relationship_discovery.store  # type: ignore[attr-defined]
    row = store.candidate(h["id"])
    nowhere = {
        "label": HIDDEN_KEY,
        "kind": "dataset",
        "resolution": "new",
        "entity_id": None,
        "candidates": [],
        "proposed_key": HIDDEN_KEY,
    }
    assert store.update_candidate(
        h["id"], row["revision"], object_json=json.dumps(nowhere, ensure_ascii=False)
    )
    assert preview(client, [h["id"]])["fingerprint"] == hidden_fp


STAGE_VISIBLE = doc(
    "PD-STAGE-REG",
    "# Реестр STAGE\n\nСинтетика.\n",
    extra=(
        "entities:\n  - key: SYS-PD-STAGE-A\n    kind: system\n    name: STAGEPD\n    scope: ALFA\n"
        "  - key: INT-PD-LOAD\n    kind: integration\n    name: Загрузка PD\n"
    ),
)


def test_def48_an_ambiguity_with_one_visible_entity_resolves_like_a_unique_name(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """«STAGEPD» names a visible system (A) and a hidden one (B). For the guest a name only one of their entities carries
    is resolved to it — `unknown` here would say that another, hidden entity carries it too."""
    write_doc(workspace, "PD-SECRET.md", PD_SECRET)
    write_doc(workspace, "PD-STAGE-REG.md", STAGE_VISIBLE)
    write_doc(workspace, "PD-S.md", doc("PD-S", "# S\n\nИнтеграция INT-PD-LOAD читает данные из STAGEPD.\n"))
    client = client_factory()
    run(client, mode="rules")
    owner_view = one(client, "PD-S")
    assert owner_view["object"]["resolution"] == "ambiguous" and len(owner_view["object"]["candidates"]) == 2
    as_guest(client, {"PD-SECRET"})
    guest = one(client, "PD-S")
    assert guest["object"] == {
        "label": "STAGEPD",
        "kind": "system",
        "resolution": "resolved",
        "entity_id": "ent:system:SYS-PD-STAGE-A",
        "candidates": [],
        "proposed_key": None,
        "entity_name": "STAGEPD",
        "entity_scope": "ALFA",
        "candidate_entities": [],
    }
    assert review(client, guest, "accept").status_code == 200


def test_def48_a_guest_draft_naming_a_hidden_key_materializes_like_a_new_key(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """The hidden ARCH-PD-STORE is a system; for the guest the text names a dataset («dataset ARCH-PD-STORE»), exactly
    as for a key that exists nowhere. After the guest's draft is merged and synced the candidate is «В графе» for the
    guest — computed from their ends, not from the stored hidden id."""
    write_doc(workspace, "PD-REG.md", PD_REGISTRY)
    write_doc(workspace, "PD-SECRET.md", PD_SECRET)
    text = doc("PD-M", "# M\n\nINT-PD-FEED writes into dataset ARCH-PD-STORE.\n")
    write_doc(workspace, "PD-M.md", text)
    client = client_factory()
    run(client, mode="rules")
    assert one(client, "PD-M")["object"]["entity_id"] == "ent:system:ARCH-PD-STORE"
    as_guest(client, {"PD-SECRET"})
    cand = one(client, "PD-M")
    assert (cand["object"]["kind"], cand["object"]["resolution"], cand["object"]["proposed_key"]) == (
        "dataset",
        "new",
        "ARCH-PD-STORE",
    )
    assert review(client, cand, "accept").status_code == 200
    plan = preview(client, [cand["id"]])
    created = submit(client, [cand["id"]], "pd-merge-0001", plan["fingerprint"])
    assert created.status_code == 200, created.text
    proposal = client.get(f"/api/drafts/{created.json()['proposals'][0]['id']}").json()
    write_doc(workspace, "PD-M.md", proposal["proposed_content"])  # the merge, as GitLab would write it
    assert client.post("/api/index/sync").status_code in (200, 202)
    assert client.get(f"{API}/candidates/{cand['id']}").json()["review_state"] == "materialized_verified"


def test_def48_a_model_label_the_rules_do_not_name_falls_back_to_the_model_path_naming() -> None:
    """A model hypothesis may name `DATASET-PD-X` where the reader's rules see the longer visible name «DATASET-PD-X
    Archive». A key that exists nowhere is named by the model path as a new dataset with that key; a hidden one must be
    named the same — not as a keyless, kindless name."""
    from app.services.entity_graph import build_entity_graph
    from app.services.relationship_discovery.service import _ReaderScope
    from tests.test_entity_graph import record, snapshot

    archive = record(
        "PD-ARCH",
        "entities:\n  - key: SYS-PD-ARCHIVE\n    kind: system\n    name: DATASET-PD-X Archive\n",
        "# Архив\n\nСинтетический реестр архивных систем для проверки.\n",
    )
    source = record("PD-MODEL", "", "# M\n\nINT-PD-FEED writes into DATASET-PD-X Archive.\n")
    snap = snapshot(archive, source)
    scope = _ReaderScope(snap, build_entity_graph(snap, "g1"), [], [])
    hidden = {
        "label": "DATASET-PD-X",
        "kind": "dataset",
        "resolution": "resolved",
        "entity_id": "ent:dataset:DATASET-PD-X",  # declared only in a document this reader cannot see
        "candidates": [],
        "proposed_key": None,
    }
    row = {
        "id": "m" * 32,
        "source_doc_id": "PD-MODEL",
        "excerpt": "INT-PD-FEED writes into DATASET-PD-X Archive.",
        "method": "model",
        "subject_json": json.dumps(
            {
                "label": "INT-PD-FEED",
                "kind": "integration",
                "resolution": "new",
                "entity_id": None,
                "candidates": [],
                "proposed_key": "INT-PD-FEED",
            }
        ),
        "object_json": json.dumps(hidden),
    }
    _, obj = scope.endpoints(row)
    assert obj == {
        "label": "DATASET-PD-X",
        "kind": "dataset",
        "resolution": "new",
        "entity_id": None,
        "candidates": [],
        "proposed_key": "DATASET-PD-X",
    }
