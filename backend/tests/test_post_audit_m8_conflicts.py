"""Post-audit K (DEF-16, targeted re-audit at 4e5336c, R-2): the bulk import computes relation conflicts with the SAME
rule set as «Связи на проверке» (M10: `services/relationship_discovery/conflicts.py`) over the batch AND the reader's
approved knowledge base — negation and opposite direction; a relation declared in a staged file's YAML is checked too;
every contested relation and its reason reach the draft and the MR description in full. Synthetic files only."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.onboarding import ItemDecisions
from tests.conftest import write_doc
from tests.support.gitlab_env import Env
from tests.test_onboarding import batch_of, by_path, confirm, preview

API = "/api/onboarding"

DATASET_FILE = """---
id: AUD-ZK-DS
title: Синтетический датасет ZK
type: dataset
status: draft
owner: audit-team
tags: [demo]
synthetic: true
entities:
  - key: DATASET-ZK-DEMO
    kind: dataset
    name: Датасет ZK
---
# Датасет ZK

Синтетический датасет для проверки противоречий.
"""
FLOW_FILE = "# Поток ZK\n\nINT-ZK-DEMO writes `model_code` into dataset DATASET-ZK-DEMO every night.\n"
DENIAL_FILE = "# Опровержение ZK\n\nINT-ZK-DEMO does not write into DATASET-ZK-DEMO.\n"
OPPOSITE_FILE = "# Обратный поток ZK\n\nINT-ZK-DEMO reads data from dataset DATASET-ZK-DEMO every hour.\n"
BOTH_WAYS_FILE = (
    "# Двусторонний поток ZK\n\nINT-ZK-DEMO writes `a_code` into dataset DATASET-ZK-DEMO every night.\n\n"
    "INT-ZK-DEMO reads data from dataset DATASET-ZK-DEMO every hour.\n"
)
ENTITIES = (
    "entities:\n  - key: INT-ZK-DEMO\n    kind: integration\n    name: Поток ZK\n"
    "  - key: DATASET-ZK-DEMO\n    kind: dataset\n    name: Датасет ZK\n"
)


def approved(doc_id: str, title: str, body: str, extra: str = "") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: {title}\ntype: integration\nstatus: approved\nowner: audit-team\n"
        f"tags: [demo]\nsynthetic: true\nreviewed_at: 2026-11-01\n{extra}---\n\n# {title}\n\n{body}\n"
    )


KB_DENIAL = approved(
    "AUD-ZK-KB-DENY", "Опровержение ZK в базе", "INT-ZK-DEMO does not write into DATASET-ZK-DEMO.", ENTITIES
)
KB_READS = approved(
    "AUD-ZK-KB-READS",
    "Чтение ZK в базе",
    "INT-ZK-DEMO reads data from dataset DATASET-ZK-DEMO every hour.",
    ENTITIES
    + "entity_relations:\n  - subject: INT-ZK-DEMO\n    predicate: reads_from\n    object: DATASET-ZK-DEMO\n"
    '    quote: "INT-ZK-DEMO reads data from dataset DATASET-ZK-DEMO"\n',
)
KB_SECRET = approved(
    "AUD-ZK-KB-SECRET", "Тайное опровержение ZK", "INT-ZK-DEMO does not write into DATASET-ZK-DEMO."
)
YAML_FLOW = """---
id: AUD-ZK-FLOW
title: Поток ZK с объявлением
type: integration
status: draft
owner: audit-team
tags: [demo]
synthetic: true
entities:
  - key: INT-ZK-DEMO
    kind: integration
    name: Поток ZK
  - key: DATASET-ZK-DEMO
    kind: dataset
    name: Датасет ZK
entity_relations:
  - subject: INT-ZK-DEMO
    predicate: writes_to
    object: DATASET-ZK-DEMO
    quote: "INT-ZK-DEMO writes model_code into dataset DATASET-ZK-DEMO"
---
# Поток ZK

INT-ZK-DEMO writes model_code into dataset DATASET-ZK-DEMO every night.
"""


def item(client: TestClient, batch: dict[str, Any], path: str) -> dict[str, Any]:
    it = by_path(batch)[path]
    return client.get(f"{API}/batches/{batch['batch_id']}/items/{it['item_id']}").json()  # type: ignore[no-any-return]


def patch(client: TestClient, batch: dict[str, Any], detail: dict[str, Any], **body: Any) -> Any:
    return client.patch(
        f"{API}/batches/{batch['batch_id']}/items/{detail['item_id']}",
        json={"expected_revision": detail["revision"], **body},
    )


def writes(detail: dict[str, Any]) -> dict[str, Any]:
    (rel,) = [r for r in detail["relation_candidates"] if r["predicate"] == "writes_to"]
    return rel


def kinds(rel: dict[str, Any]) -> list[tuple[str, str]]:
    return [(c["kind"], c["path"]) for c in rel["conflicts"]]


def draft_of(client: TestClient, batch: dict[str, Any], paths: list[str], key: str) -> dict[str, Any]:
    ids = [by_path(batch)[p]["item_id"] for p in paths]
    plan = preview(client, batch, ids)
    assert not plan["blocked"], plan["blocked"]
    result = confirm(client, batch["batch_id"], plan, ids, key=key)
    assert result.status_code == 200, result.text
    outcome = result.json()["outcomes"][ids[0]]
    assert outcome["state"] == "draft_created", outcome
    return client.get(f"/api/drafts/{outcome['proposal_id']}").json()  # type: ignore[no-any-return]


# --- bypass 1: a denial in an APPROVED document outside the batch -------------------------------------------------
def test_k1_a_denial_in_an_approved_document_outside_the_batch_needs_a_reason(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "AUD-ZK-KB-DENY.md", KB_DENIAL)
    client = client_factory()
    batch = batch_of(client, {"flow.md": FLOW_FILE})
    detail = item(client, batch, "flow.md")
    rel = writes(detail)
    assert kinds(rel) == [("negation", "AUD-ZK-KB-DENY")]
    (conflict,) = rel["conflicts"]
    assert conflict["document_id"] == "AUD-ZK-KB-DENY" and conflict["source"] == "knowledge"
    assert conflict["excerpt"] == "INT-ZK-DEMO does not write into DATASET-ZK-DEMO."
    assert conflict["requires_reason"] is True and "AUD-ZK-KB-DENY" in conflict["message"]
    refused = patch(client, batch, detail, selected_relations=[rel["relation_id"]])
    assert refused.status_code == 422 and refused.json()["code"] == "conflict_reason_required", refused.text
    reason = "Опровержение в базе устарело: поток включён в ноябре, подтверждено владельцем"
    saved = patch(
        client,
        batch,
        detail,
        selected_relations=[rel["relation_id"]],
        relation_reasons={rel["relation_id"]: reason},
    )
    assert saved.status_code == 200, saved.text
    draft = draft_of(client, batch, ["flow.md"], "post-k1-0001")
    assert "оспорена" in draft["reason"] and "документ AUD-ZK-KB-DENY" in draft["reason"]
    assert reason in draft["reason"] and "отрицание" in draft["reason"]


def _hide(client: TestClient, hidden: set[str]) -> None:
    """From now on the reader (the batch actor) cannot read the `hidden` documents."""
    knowledge = client.app.state.container.knowledge  # type: ignore[attr-defined]
    original = knowledge.snapshot

    async def scoped(user: Any) -> Any:
        full = await original(user)
        return assemble_snapshot(
            [d for d in full.documents.values() if d.id not in hidden], full.version + "-restricted", []
        )

    knowledge.snapshot = scoped


def test_k1_a_hidden_document_leaks_nothing_through_a_conflict(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "AUD-ZK-KB-SECRET.md", KB_SECRET)
    files = {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE}
    control = client_factory()  # the same files for a reader who sees the document: the conflict exists
    assert kinds(writes(item(control, batch_of(control, files), "flow.md"))) == [
        ("negation", "AUD-ZK-KB-SECRET")
    ]
    client = client_factory()
    _hide(client, {"AUD-ZK-KB-SECRET"})
    batch = batch_of(client, files)
    detail = item(client, batch, "flow.md")
    rel = writes(detail)
    assert rel["conflicts"] == []
    assert patch(client, batch, detail, selected_relations=[rel["relation_id"]]).status_code == 200
    shown = json.dumps(
        [client.get(f"{API}/batches/{batch['batch_id']}").json()]
        + [item(client, batch, p) for p in files]
        + [preview(client, batch, [i["item_id"] for i in batch["items"]])],
        ensure_ascii=False,
    )
    for secret in ("AUD-ZK-KB-SECRET", "Тайное опровержение", "does not write"):
        assert secret not in shown, secret


# --- bypass 2: a relation DECLARED in the YAML of a staged file ---------------------------------------------------
def test_k2_a_yaml_declared_relation_denied_by_another_staged_file_needs_a_reason_and_leaves_a_trace(
    client: TestClient,
) -> None:
    batch = batch_of(client, {"flow.md": YAML_FLOW, "denial.md": DENIAL_FILE})
    detail = item(client, batch, "flow.md")
    rel = writes(detail)  # ONE entry for the triple: the declaration replaces the same hypothesis of its text
    assert rel["method"] == "declared" and rel["selected_by_user"] is True and rel["selectable"] is False
    assert kinds(rel) == [("negation", "denial.md")]
    flow_id = detail["item_id"]
    blocked = preview(client, batch, [flow_id])["blocked"]
    assert [e["code"] for e in blocked[0]["errors"]] == ["conflict_reason_required"], blocked
    short = patch(client, batch, detail, relation_reasons={rel["relation_id"]: " ok "})
    assert short.status_code == 422 and short.json()["code"] == "conflict_reason_required", short.text
    reason = "Файл-опровержение относится к старой версии потока"
    # the page sends the declared relation among the ticked ones: accepted, never a second declaration
    saved = patch(
        client,
        batch,
        detail,
        selected_relations=[rel["relation_id"]],
        relation_reasons={rel["relation_id"]: reason},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["decisions"]["relation_reasons"] == {rel["relation_id"]: reason}
    cleared = patch(client, batch, saved.json(), relation_reasons={rel["relation_id"]: "  "})
    assert cleared.status_code == 422 and cleared.json()["code"] == "conflict_reason_required"
    draft = draft_of(client, batch, ["flow.md"], "post-k2-0001")
    assert "denial.md" in draft["reason"] and reason in draft["reason"] and "YAML" in draft["reason"]
    assert draft["proposed_content"].count("predicate: writes_to") == 1


def test_k2_a_yaml_declared_relation_denied_by_an_approved_document(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "AUD-ZK-KB-DENY.md", KB_DENIAL)
    client = client_factory()
    batch = batch_of(client, {"flow.md": YAML_FLOW})
    detail = item(client, batch, "flow.md")
    rel = writes(detail)
    assert rel["method"] == "declared" and kinds(rel) == [("negation", "AUD-ZK-KB-DENY")]
    blocked = preview(client, batch, [detail["item_id"]])["blocked"]
    assert [e["code"] for e in blocked[0]["errors"]] == ["conflict_reason_required"]
    reason = "Опровержение описывает отключённый в октябре поток"
    assert patch(client, batch, detail, relation_reasons={rel["relation_id"]: reason}).status_code == 200
    draft = draft_of(client, batch, ["flow.md"], "post-k2-0002")
    assert "документ AUD-ZK-KB-DENY" in draft["reason"] and reason in draft["reason"]


def test_k2_an_update_that_keeps_the_base_declaration_is_not_asked_again(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """Only what the import INTRODUCES is asked: a declaration the approved base already has is not new."""
    base = YAML_FLOW.replace("status: draft", "status: approved\nreviewed_at: 2026-11-01")
    write_doc(workspace, "AUD-ZK-FLOW.md", base)
    write_doc(workspace, "AUD-ZK-KB-DENY.md", KB_DENIAL)
    client = client_factory()
    changed = YAML_FLOW.replace("every night.", "every night (уточнено).")
    batch = batch_of(client, {"flow.md": changed})
    detail = item(client, batch, "flow.md")
    assert detail["proposed_operation"] == "update"
    assert [r for r in detail["relation_candidates"] if r["method"] == "declared"] == []
    plan = preview(client, batch, [detail["item_id"]])
    assert not plan["blocked"], plan["blocked"]


# --- bypass 3: every contested relation survives into the draft and the MR description ---------------------------
FIVE_FLOWS = "# Потоки ZK\n\n" + "\n\n".join(
    f"INT-ZK{c}-DEMO writes `{c.lower()}_code` into dataset DATASET-ZK-DEMO every night." for c in "ABCDE"
)
FIVE_DENIALS = "# Опровержения ZK\n\n" + "\n\n".join(
    f"INT-ZK{c}-DEMO does not write into DATASET-ZK-DEMO." for c in "ABCDE"
)


def _five_contested(client: TestClient) -> tuple[dict[str, Any], dict[str, str], dict[str, Any]]:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flows.md": FIVE_FLOWS, "denials.md": FIVE_DENIALS})
    detail = item(client, batch, "flows.md")
    rels = [r for r in detail["relation_candidates"] if r["conflicts"]]
    assert len(rels) == 5, [(r["subject"]["label"], r["conflicts"]) for r in detail["relation_candidates"]]
    reasons = {
        r["relation_id"]: (f"Причина {r['subject']['label']}: " + "проверено с владельцем потока; " * 40)[
            :480
        ]
        + f" КОНЕЦ-{r['subject']['label']}"
        for r in rels
    }
    saved = patch(
        client, batch, detail, selected_relations=list(reasons), relation_reasons=reasons, reviewed=True
    )
    assert saved.status_code == 200, saved.text
    labels = {r["relation_id"]: r["subject"]["label"] for r in rels}
    return batch, reasons, labels


def test_k3_every_contested_relation_and_its_full_reason_reach_the_draft(client: TestClient) -> None:
    batch, reasons, labels = _five_contested(client)
    draft = draft_of(client, batch, ["flows.md", "dataset.md"], "post-k3-0001")
    text = draft["reason"]
    for relation_id, reason in reasons.items():
        assert reason in text and f"«{labels[relation_id]} записывает в DATASET-ZK-DEMO»" in text
    assert text.count("оспорена") == 5 and text.splitlines()[0].startswith("Массовый импорт ")


def test_k3_every_contested_relation_reaches_the_merge_request_description(gitlab: Env) -> None:
    client = gitlab.client
    batch, reasons, labels = _five_contested(client)
    # a NEW document goes to review only with a level a person chose: set in the file's card before the confirm
    assert (
        patch(client, batch, item(client, batch, "flows.md"), fields={"importance": "t3"}).status_code == 200
    )
    draft = draft_of(client, batch, ["flows.md", "dataset.md"], "post-k3-0002")
    assert client.post(f"/api/drafts/{draft['id']}/mark-ready").status_code == 200
    submitted = client.post(f"/api/drafts/{draft['id']}/submit")
    assert submitted.status_code == 200, submitted.text
    (mr,) = gitlab.state.mrs
    description = str(mr["description"])
    for relation_id, reason in reasons.items():
        assert reason in description, labels[relation_id]
        assert f"«{labels[relation_id]} записывает в DATASET-ZK-DEMO»" in description
    # D5 untouched: the title and the commit subject take the FIRST line of the reason, shortened at a phrase boundary
    first = draft["reason"].splitlines()[0].strip()
    assert str(mr["title"]).startswith(f"Draft: [новый] {draft['document_id']} — Массовый импорт ")
    assert len(str(mr["title"])) <= 255 and first.startswith("Массовый импорт ")


def test_k3_the_mr_description_keeps_a_long_reason_and_says_when_it_is_cut() -> None:
    from app.adapters.gitlab.publisher import MR_DESCRIPTION_REASON_MAX, description_reason

    long_reason = "Строка причины\n" + "\n".join(f"{n}) спорная связь номер {n}" for n in range(1, 400))
    assert description_reason(long_reason) == long_reason.strip()
    huge = "x" * (MR_DESCRIPTION_REASON_MAX + 10)
    cut = description_reason(huge)
    assert cut.startswith("x" * 1000) and "обрезан" in cut and str(len(huge)) in cut.replace(" ", "")


def test_k3_twenty_five_long_contested_relations_fit_the_import_reason_bound() -> None:
    from app.domain.proposals import MAX_IMPORT_REASON_CHARS
    from app.services.onboarding.service import OnboardingService

    rels = []
    reasons = {}
    for n in range(25):
        rid = f"{n:016x}"
        conflicts = [
            {
                "kind": "negation",
                "path": f"{'очень-длинный-путь/' * 8}denial-{m}.md",
                "excerpt": "",
                "source": "batch",
            }
            for m in range(14)
        ] + [
            {
                "kind": "opposite_direction",
                "path": f"AUD-ZK-KB-{m}",
                "document_id": f"AUD-ZK-KB-{m}",
                "source": "knowledge",
                "excerpt": "",
            }
            for m in range(3)
        ]
        rels.append(
            {
                "relation_id": rid,
                "subject": {"label": f"INT-{'X' * 100}-{n}"},
                "predicate": "writes_to",
                "predicate_label": "записывает в",
                "object": {"label": "D" * 200},
                "conflicts": conflicts,
            }
        )
        reasons[rid] = f"R{n}-" + "п" * 494
    decisions = ItemDecisions(selected_relations=[r["relation_id"] for r in rels], relation_reasons=reasons)
    text = OnboardingService._reason("b" * 32, "flows.md", rels, decisions)
    assert len(text) <= MAX_IMPORT_REASON_CHARS
    for n in range(25):  # every relation: its number, its subject and the person's full reason
        assert f"{n + 1}) Связь «INT-{'X' * 100}-{n} записывает в " in text and f"R{n}-" + "п" * 494 in text
    assert "и ещё" in text  # sources beyond the per-relation bound are counted, never dropped silently


# --- bypass 4: the opposite direction ----------------------------------------------------------------------------
def test_k4_the_opposite_direction_in_another_staged_file_needs_a_reason(client: TestClient) -> None:
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "flow.md": FLOW_FILE, "opposite.md": OPPOSITE_FILE})
    detail = item(client, batch, "flow.md")
    rel = writes(detail)
    assert kinds(rel) == [("opposite_direction", "opposite.md")]
    assert "обратном направлении" in rel["conflicts"][0]["message"]
    back = next(
        r for r in item(client, batch, "opposite.md")["relation_candidates"] if r["predicate"] == "reads_from"
    )
    assert kinds(back) == [("opposite_direction", "flow.md")]
    refused = patch(client, batch, detail, selected_relations=[rel["relation_id"]])
    assert refused.status_code == 422 and refused.json()["code"] == "conflict_reason_required"
    reason = "Поток пишет в датасет; чтение — отдельная выгрузка"
    ok = patch(
        client,
        batch,
        detail,
        selected_relations=[rel["relation_id"]],
        relation_reasons={rel["relation_id"]: reason},
    )
    assert ok.status_code == 200, ok.text
    draft = draft_of(client, batch, ["flow.md", "dataset.md"], "post-k4-0001")
    assert "обратное направление: файл «opposite.md»" in draft["reason"] and reason in draft["reason"]


def test_k4_the_opposite_direction_declared_in_an_approved_document_needs_a_reason(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "AUD-ZK-KB-READS.md", KB_READS)
    client = client_factory()
    batch = batch_of(client, {"flow.md": FLOW_FILE})
    detail = item(client, batch, "flow.md")
    rel = writes(detail)
    assert kinds(rel) == [("opposite_direction", "AUD-ZK-KB-READS")]
    refused = patch(client, batch, detail, selected_relations=[rel["relation_id"]])
    assert refused.status_code == 422 and refused.json()["code"] == "conflict_reason_required"


def test_k4_a_file_naming_both_directions_does_not_contradict_itself(client: TestClient) -> None:
    """M10's rule: statements of the relation's own source are not conflicts — a text naming both directions means both."""
    batch = batch_of(client, {"dataset.md": DATASET_FILE, "both.md": BOTH_WAYS_FILE})
    detail = item(client, batch, "both.md")
    assert {r["predicate"] for r in detail["relation_candidates"]} == {"writes_to", "reads_from"}
    assert all(r["conflicts"] == [] for r in detail["relation_candidates"])


@pytest.mark.parametrize("module", ["service", "relations"])
def test_k_m8_and_m10_share_one_conflict_rule(module: str) -> None:
    import importlib

    from app.services.relationship_discovery import conflicts

    target = importlib.import_module(
        "app.services.relationship_discovery.service"
        if module == "service"
        else "app.services.onboarding.relations"
    )
    assert target.relation_conflicts is conflicts.relation_conflicts


def test_k3_a_typed_reason_keeps_its_bound_only_an_import_draft_carries_a_longer_one(
    client: TestClient,
) -> None:
    doc = client.get("/api/documents/SEM-ARCH-001").json()
    base = {
        "document_id": "SEM-ARCH-001",
        "base_revision": doc["revision"],
        "proposed_content": doc["raw"].rstrip("\n") + "\n\nНовый абзац.\n",
    }
    typed = client.post("/api/drafts", json={**base, "reason": "т" * 2001})
    assert typed.status_code == 422, typed.text
    long_import = "Массовый импорт: спорные связи \n" + "п" * 6000
    imported = client.post("/api/drafts", json={**base, "reason": long_import, "origin": "import"})
    assert imported.status_code == 201, imported.text
    detail = imported.json()
    assert detail["reason"] == long_import.strip()
    # the editor sends the long reason back with every save (no `origin`): the draft stays editable
    saved = client.put(
        f"/api/drafts/{detail['id']}",
        json={
            "expected_version": detail["edit_version"],
            "reason": detail["reason"],
            "proposed_content": base["proposed_content"] + "Ещё строка.\n",
        },
    )
    assert saved.status_code == 200, saved.text
    retyped = client.put(
        f"/api/drafts/{detail['id']}",
        json={"expected_version": saved.json()["edit_version"], "reason": "т" * 2001, "origin": "manual"},
    )
    assert retyped.status_code == 422, retyped.text


def test_k1_an_unreadable_knowledge_document_is_said_out_loud_not_skipped_silently(
    client_factory: Callable[..., TestClient], workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.onboarding import relations

    real = relations.extract_rules

    def broken_for_one(source: Any, registry: Any) -> Any:
        if source.document_id == "AUD-ZK-KB-DENY":
            raise RuntimeError("synthetic extraction failure")
        return real(source, registry)

    monkeypatch.setattr(relations, "extract_rules", broken_for_one)
    write_doc(workspace, "AUD-ZK-KB-DENY.md", KB_DENIAL)
    client = client_factory()
    batch = batch_of(client, {"flow.md": FLOW_FILE})
    detail = item(client, batch, "flow.md")
    (warning,) = [d for d in detail["diagnostics"] if d["code"] == "relation_conflicts_incomplete"]
    assert warning["severity"] == "warning" and "AUD-ZK-KB-DENY" in warning["message"]
