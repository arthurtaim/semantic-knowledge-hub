"""Semantic import (AI Knowledge Onboarding 2.0, docs/KNOWLEDGE_ONBOARDING.md «Семантический импорт»).

End-to-end scenarios over the API with a scripted model double (no live model): the AI mode profiles every unique
file in the background, the batch review stays bounded, entities and relations stay CANDIDATES of the batch (never in
the index or a graph), aliases need a person, negations / planned links / contradictions never become accepted
facts, a provider limit stops the run with the results kept, bulk acceptance previews before it applies and skips what
is disputed, and the drafts carry the accepted metadata, entities and relations."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app.adapters.ai.base import AIProviderError
from tests.conftest import write_doc
from tests.test_onboarding import zip_bytes

API = "/api/onboarding/batches"

TEXTS = {
    "registration.md": "# Как зарегистрировать описание в Atlas Catalog\nОтветственный: Команда эксплуатации.\n\n"
    "Руководство использует интеграцию Catalog Registration. Открыть карточку актива и сверить asset_key.\n",
    "catalog_registration.md": "# Catalog Registration\nОтветственный: Команда интеграций.\n\n"
    "Интеграция Catalog Registration читает данные из Vega DWH. Интеграция Catalog Registration записывает "
    "результат в Atlas Catalog. Запись в Archive Store планируется с 2027 года.\n",
    "vega.md": "# Vega DWH: паспорт системы\nОтветственный: Команда платформы данных.\n\n"
    "Vega DWH хранит аналитические копии. В эксплуатации используется обозначение Vega.\n",
    "report.md": "# Отчёт о загрузке\nОтчёт строится по данным Vega. Интеграция Account Balance передаёт остатки.\n",
    "account.md": "# Account Balance\nНабор Account Balance хранит остатки по счетам.\n",
    "atlas_archive.md": "# Atlas Archive\nAtlas Archive хранит снимки каталога. Интеграция Catalog Registration "
    "не записывает результат в Atlas Catalog напрямую.\n",
    "aris.md": "# Поток ARIS\nИнтеграция ARIS → Catalog передаёт описания моделей в каталог.\n",
    "decision_old.md": "# Решение: интервал выгрузки (архив)\nДо 2026-10-01 выгрузка выполнялась каждые 30 минут. "
    "Решение больше не действует.\n",
    "decision_new.md": "# Решение: интервал выгрузки\nВыгрузка выполняется каждые 15 минут. Это решение заменяет "
    "«Решение: интервал выгрузки (архив)».\n",
    "a.md": "# Alpha\nAlpha хранит данные альфа.\n",
    "b.md": "# Beta\nBeta хранит данные бета.\n",
    "c.md": "# Gamma\nGamma хранит данные гамма.\n",
}
TEXTS["vega_copy.md"] = TEXTS["vega.md"]  # an exact duplicate: never sent to the model

# an APPROVED document of the reader's base declaring the entity a staged file names (a verified graph entity)
ARIS_DOC = (
    "---\nid: DEMO-INT-901\ntitle: Поток ARIS в каталог\ntype: integration\nstatus: approved\nowner: demo-team\n"
    "tags: [demo]\nreviewed_at: 2026-11-01\nsynthetic: true\nentities:\n  - key: INT-ARIS-CAT\n    kind: integration\n"
    "    name: ARIS → Catalog\n---\n\n# Поток ARIS в каталог\n\nПоток ARIS → Catalog передаёт описания моделей.\n"
)


def entity(name: str, kind: str, quote: str, aliases: list[str] | None = None) -> dict[str, Any]:
    return {"name": name, "kind": kind, "aliases": aliases or [], "quote": quote}


def rel(
    s: str, p: str, o: str, quote: str, polarity: str = "positive", state: str = "current"
) -> dict[str, Any]:
    return {"subject": s, "predicate": p, "object": o, "polarity": polarity, "state": state, "quote": quote}


PROFILES: dict[str, dict[str, Any]] = {
    "registration.md": {
        "doc_type": "guide",
        "template_id": "runbook",  # a process template for a guide: never kept as such
        "title": "Как зарегистрировать описание в Atlas Catalog",
        "title_quote": "Как зарегистрировать описание в Atlas Catalog",
        "summary": "Руководство по регистрации описания актива в Atlas Catalog через Catalog Registration.",
        "summary_quotes": ["Руководство использует интеграцию Catalog Registration", "сверить asset_key"],
        "owner": "Команда эксплуатации",
        "owner_quote": "Ответственный: Команда эксплуатации",
        "tags": [
            {
                "tag": "Catalog Registration",
                "kind": "topic",
                "reason": "регистрация",
                "quote": "интеграцию Catalog Registration",
            },
            {"tag": "asset_key", "kind": "technical", "reason": "поле", "quote": "сверить asset_key"},
        ],
        "entities": [
            entity("Atlas Catalog", "system", "описание в Atlas Catalog"),
            entity("Catalog Registration", "integration", "использует интеграцию Catalog Registration"),
        ],
        "doc_links": [
            {
                "target": "Catalog Registration",
                "type": "references",
                "polarity": "positive",
                "state": "current",
                "quote": "Руководство использует интеграцию Catalog Registration",
            }
        ],
        "temporal": "current",
    },
    "catalog_registration.md": {
        "doc_type": "integration",
        "template_id": "integration",
        "summary": "Интеграция переносит описания из Vega DWH в Atlas Catalog.",
        "summary_quotes": ["Интеграция Catalog Registration читает данные из Vega DWH"],
        "owner": "Команда интеграций",
        "owner_quote": "Ответственный: Команда интеграций",
        "tags": [
            {
                "tag": "catalog-registration",
                "kind": "integration",
                "reason": "сама интеграция",
                "quote": "Интеграция Catalog Registration",
            }
        ],
        "entities": [
            entity("Catalog Registration", "integration", "Интеграция Catalog Registration читает"),
            entity("Vega DWH", "system", "читает данные из Vega DWH"),
            entity("Atlas Catalog", "system", "записывает результат в Atlas Catalog"),
            entity("Archive Store", "system", "Запись в Archive Store планируется"),
        ],
        "relations": [
            rel(
                "Catalog Registration",
                "reads_from",
                "Vega DWH",
                "Интеграция Catalog Registration читает данные из Vega DWH",
            ),
            rel(
                "Catalog Registration",
                "writes_to",
                "Atlas Catalog",
                "Интеграция Catalog Registration записывает результат в Atlas Catalog",
            ),
            rel(
                "Catalog Registration",
                "writes_to",
                "Archive Store",
                "Запись в Archive Store планируется с 2027 года",
                state="planned",
            ),
            rel(
                "Vega DWH", "reads_from", "Catalog Registration", "читает данные из Vega DWH"
            ),  # a system never reads
            rel(
                "Catalog Registration",
                "reads_from",
                "Orion CRM",
                "Catalog Registration читает данные из Orion CRM",
            ),
        ],
        "temporal": "current",
    },
    "vega.md": {
        "doc_type": "source",
        "template_id": "source_system",
        "owner": "Команда платформы данных",
        "owner_quote": "Ответственный: Команда платформы данных",
        "entities": [entity("Vega DWH", "system", "используется обозначение Vega", aliases=["Vega"])],
    },
    "report.md": {
        "doc_type": "guide",
        "entities": [
            entity("Vega", "system", "по данным Vega"),
            entity("Account Balance", "integration", "Интеграция Account Balance передаёт"),
        ],
    },
    "account.md": {
        "doc_type": "dataset",
        "template_id": "dataset_spec",
        "entities": [entity("Account Balance", "dataset", "Набор Account Balance хранит")],
    },
    "atlas_archive.md": {
        "doc_type": "source",
        "template_id": "source_system",
        "entities": [
            entity("Atlas Archive", "system", "Atlas Archive хранит снимки"),
            entity("Catalog Registration", "integration", "Интеграция Catalog Registration не записывает"),
            entity("Atlas Catalog", "system", "результат в Atlas Catalog"),
        ],
        "relations": [
            rel(
                "Catalog Registration",
                "writes_to",
                "Atlas Catalog",
                "Интеграция Catalog Registration не записывает результат в Atlas Catalog",
                polarity="negative",
            ),
        ],
    },
    "aris.md": {
        "doc_type": "integration",
        "template_id": "integration",
        "entities": [entity("ARIS → Catalog", "integration", "Интеграция ARIS → Catalog передаёт")],
    },
    "decision_old.md": {
        "doc_type": "decision",
        "template_id": "adr",
        "temporal": "historical",
        "temporal_quote": "Решение больше не действует",
        "constraints": [{"text": "Интервал 30 минут", "quote": "выгрузка выполнялась каждые 30 минут"}],
    },
    "decision_new.md": {
        "doc_type": "decision",
        "template_id": "adr",
        "temporal": "current",
        "doc_links": [
            {
                "target": "Решение: интервал выгрузки (архив)",
                "type": "supersedes",
                "polarity": "positive",
                "state": "current",
                "quote": "Это решение заменяет «Решение: интервал выгрузки (архив)»",
            }
        ],
    },
    "a.md": {"doc_type": "guide"},
    "b.md": {"doc_type": "guide"},
    "c.md": {"doc_type": "guide"},
}


class SemanticModel:
    """Scripted profiles per file (a reply dict, or a list of steps: dict / AIProviderError) and batch reviews (a
    function of the request). Records every call; a file the script does not know fails the test."""

    supports_onboarding_profiles = True
    supports_onboarding_suggestions = True
    mode = "internal_api"
    model = "scripted"

    def __init__(self) -> None:
        self.steps: dict[str, list[dict[str, Any] | AIProviderError]] = {}
        self.review: Callable[[Any], dict[str, Any]] = lambda request: {}
        self.calls: list[str] = []
        self.reviews: list[Any] = []
        self.hold: str | None = None  # a file whose call waits for `release`
        self.release = threading.Event()

    async def profile_onboarding(self, request: Any) -> str:
        self.calls.append(request.filename)
        if request.filename == self.hold:
            while not self.release.is_set():
                await asyncio.sleep(0.01)
        steps = self.steps.get(request.filename)
        step: dict[str, Any] | AIProviderError = steps.pop(0) if steps else PROFILES[request.filename]
        if isinstance(step, AIProviderError):
            raise step
        return json.dumps(step, ensure_ascii=False)

    async def review_onboarding_batch(self, request: Any) -> str:
        self.reviews.append(request)
        return json.dumps(self.review(request), ensure_ascii=False)


@pytest.fixture
def semantic(client_factory: Callable[..., TestClient]) -> Callable[..., tuple[TestClient, SemanticModel]]:
    def make(**overrides: Any) -> tuple[TestClient, SemanticModel]:
        client = client_factory(**overrides)
        model = SemanticModel()
        client.app.state.container.onboarding.suggester.provider = model  # type: ignore[attr-defined]
        return client, model

    return make


def upload(client: TestClient, names: list[str], mode: str = "ai") -> dict[str, Any]:
    response = client.post(
        API,
        files=[("files", ("batch.zip", zip_bytes({n: TEXTS[n] for n in names}), "application/zip"))],
        data={"source_kind": "zip", "ai_mode": mode},
    )
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


def run_state(client: TestClient, batch_id: str) -> dict[str, Any]:
    return client.get(f"{API}/{batch_id}/ai-run").json()  # type: ignore[no-any-return]


def wait(
    client: TestClient, batch_id: str, states: tuple[str, ...] = ("completed", "stopped", "paused")
) -> dict[str, Any]:
    deadline = time.time() + 15
    while time.time() < deadline:
        run = run_state(client, batch_id)
        if run["state"] in states:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run did not reach {states}: {run_state(client, batch_id)}")


def action(client: TestClient, batch_id: str, name: str, **extra: Any) -> dict[str, Any]:
    response = client.post(f"{API}/{batch_id}/ai-run", json={"action": name, **extra})
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def ids(batch: dict[str, Any]) -> dict[str, str]:
    return {i["path"]: i["item_id"] for i in batch["items"]}


def view(client: TestClient, batch_id: str) -> dict[str, Any]:
    response = client.get(f"{API}/{batch_id}/semantic")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def detail(client: TestClient, batch_id: str, item_id: str) -> dict[str, Any]:
    return client.get(f"{API}/{batch_id}/items/{item_id}").json()  # type: ignore[no-any-return]


def entity_count(client: TestClient) -> int:
    return int(client.get("/api/entity-graph/entities", params={"limit": 200}).json()["total"])


def by_name(entities: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(e["name"], e["kind"]): e for e in entities}


def model_fields(item: dict[str, Any]) -> dict[str, Any]:
    return {f["field"]: f for f in item["fields"] if f["origin"] == "model"}


# --- 1. parsing, dedup, type ↔ template, new entities from an empty graph, staging isolation ------------------------
def test_ai_mode_profiles_each_unique_file_in_the_background_and_touches_no_graph(
    semantic: Callable[..., Any],
) -> None:
    client, model = semantic()
    entities_before = entity_count(client)
    batch = upload(client, ["registration.md", "catalog_registration.md", "vega.md", "vega_copy.md"])
    assert batch["ai_run"]["mode"] == "ai"
    run = wait(client, batch["batch_id"], ("completed",))
    assert sorted(model.calls) == [
        "catalog_registration.md",
        "registration.md",
        "vega.md",
    ]  # the copy never left
    assert (run["documents"], run["done"], run["failed"], run["pending"], run["not_eligible"]) == (
        3,
        3,
        0,
        0,
        1,
    )
    assert (
        run["calls"] == 3 + run["batch_review_calls"]
        and run["batch_review_calls"] <= run["batch_review_limit"]
    )
    item = ids(batch)

    reg = detail(client, batch["batch_id"], item["registration.md"])
    fields = model_fields(reg)
    assert fields["type"]["value"] == "guide"
    # runbook is a process template: the only active guide template is offered instead, and the reason is said
    assert (
        fields["template_id"]["value"] == "knowledge_article" and "runbook" in reg["profile"]["template_note"]
    )
    assert fields["owner"]["value"] == "Команда эксплуатации"
    assert len(fields["summary"]["evidence"]) == 2  # every supporting quote, not one arbitrary
    assert all(f["confidence"] is None for f in fields.values())  # no self-rated percentages
    assert [t["canonical"] for t in reg["profile"]["tags"]] == [
        "catalog-registration"
    ]  # a field name is no tag

    semantics = view(client, batch["batch_id"])
    found = by_name(semantics["entities"])
    assert found[("Atlas Catalog", "system")]["status"] == "new"
    assert found[("Atlas Catalog", "system")]["key"] == "ATLAS-CATALOG"
    assert {d["path"] for d in found[("Atlas Catalog", "system")]["documents"]} == {
        "registration.md",
        "catalog_registration.md",
    }
    assert found[("Catalog Registration", "integration")]["key"] == "CATALOG-REGISTRATION"
    assert found[("Vega DWH", "system")]["aliases"] == ["Vega"]
    assert semantics["summary"]["types"]["guide"] == 1 and semantics["summary"]["entities"] == len(found)
    tags = {t["tag"]: t for t in semantics["tags"]}
    assert tags["catalog-registration"]["count"] == 2

    assert entity_count(client) == entities_before  # candidates only: no graph, no index
    graph = client.get(f"{API}/{batch['batch_id']}/graph").json()
    assert graph["preliminary"] is True and "не утверждённые" in graph["note"]
    assert any(n["label"] == "Atlas Catalog" for n in graph["nodes"])
    assert all(e["origin"] == "ai_suggestion" and e["verified"] is False for e in graph["edges"])


def test_basic_mode_never_calls_the_model(semantic: Callable[..., Any]) -> None:
    client, model = semantic()
    batch = upload(client, ["registration.md", "vega.md"], mode="basic")
    assert batch["ai_run"] is None or batch["ai_run"]["state"] == "idle"
    time.sleep(0.1)
    assert model.calls == [] and run_state(client, batch["batch_id"])["mode"] == "basic"
    assert detail(client, batch["batch_id"], ids(batch)["vega.md"])["profile"] is None


# --- 2. aliases and identity: never merged by a similar name ----------------------------------------------------------
def test_an_alias_needs_a_person_similar_names_stay_apart_and_existing_entities_are_matched(
    semantic: Callable[..., Any], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-INT-901.md", ARIS_DOC)
    client, model = semantic()

    def review(request: Any) -> dict[str, Any]:
        pairs = [line.split(":", 1)[0] for line in request.pairs.splitlines() if "Vega" in line]
        return {
            "same_entities": [
                {"pair": p, "verdict": "same", "reason": "Vega — обозначение Vega DWH"} for p in pairs
            ]
        }

    model.review = review
    names = ["vega.md", "report.md", "account.md", "registration.md", "atlas_archive.md", "aris.md"]
    batch = upload(client, names)
    wait(client, batch["batch_id"], ("completed",))
    semantics = view(client, batch["batch_id"])
    found = by_name(semantics["entities"])
    assert ("Vega", "system") in found and ("Vega DWH", "system") in found  # not merged by itself
    merge = next(m for m in semantics["merges"] if set(m["names"]) == {"Vega", "Vega DWH"})
    assert (merge["basis"], merge["model_verdict"], merge["decision"]) == ("alias", "same", "pending")
    assert not [
        m for m in semantics["merges"] if "Atlas Archive" in m["names"]
    ]  # a similar name is no evidence
    assert any(
        c["kind"] == "same_name_other_kind" and "Account Balance" in c["message"]
        for c in semantics["conflicts"]
    )
    aris = found[("ARIS → Catalog", "integration")]
    assert (aris["status"], aris["existing_id"], aris["key"]) == (
        "existing",
        "ent:integration:INT-ARIS-CAT",
        "INT-ARIS-CAT",
    )

    answer = client.post(
        f"{API}/{batch['batch_id']}/merges/{merge['merge_id']}",
        json={"decision": "accepted", "expected_revision": semantics["revision"]},
    )
    assert answer.status_code == 200, answer.text
    merged = by_name(view(client, batch["batch_id"])["entities"])
    assert ("Vega", "system") not in merged
    assert {d["path"] for d in merged[("Vega DWH", "system")]["documents"]} == {"vega.md", "report.md"}
    report = detail(client, batch["batch_id"], ids(batch)["report.md"])
    vega = next(e for e in report["profile"]["entities"] if e["name"] == "Vega")
    assert vega["key"] == "VEGA-DWH"  # the report's «Vega» now declares the one entity


# --- 3. relations: direction, negation, planned states, contradictions, links between documents -----------------------
def test_relations_keep_direction_negation_plans_and_contradictions_apart(
    semantic: Callable[..., Any],
) -> None:
    client, _model = semantic()
    batch = upload(
        client, ["catalog_registration.md", "atlas_archive.md", "decision_old.md", "decision_new.md"]
    )
    wait(client, batch["batch_id"], ("completed",))
    item = ids(batch)
    cr = detail(client, batch["batch_id"], item["catalog_registration.md"])
    model_rels = {
        (r["subject"]["label"], r["predicate"], r["object"]["label"]): r
        for r in cr["relation_candidates"]
        if r["method"] == "model"
    }
    # a system never «reads from» an integration, and an unquoted Orion CRM claim is dropped
    assert set(model_rels) == {
        ("Catalog Registration", "reads_from", "Vega DWH"),
        ("Catalog Registration", "writes_to", "Atlas Catalog"),
        ("Catalog Registration", "writes_to", "Archive Store"),
    }
    assert cr["profile"]["dropped"]["relations"] == 2
    assert model_rels[("Catalog Registration", "reads_from", "Vega DWH")]["selectable"] is True
    planned = model_rels[("Catalog Registration", "writes_to", "Archive Store")]
    assert planned["selectable"] is False and "план" in planned["unresolved_reason"]
    contested = model_rels[("Catalog Registration", "writes_to", "Atlas Catalog")]
    assert contested["conflicts"] and contested["conflicts"][0]["requires_reason"] is True
    assert "atlas_archive.md" in contested["conflicts"][0]["path"]

    semantics = view(client, batch["batch_id"])
    assert any(c["kind"] == "negation" for c in semantics["conflicts"])
    negative = [r for r in semantics["relations"] if r["item_id"] == item["atlas_archive.md"]]
    assert negative and all(r["selectable"] is False for r in negative)  # a denial never becomes a fact

    new = detail(client, batch["batch_id"], item["decision_new.md"])
    supersedes = new["profile"]["doc_relations"][0]
    assert (supersedes["predicate"], supersedes["resolve_state"], supersedes["target_item_id"]) == (
        "supersedes",
        "in_batch",
        item["decision_old.md"],
    )
    assert supersedes["selectable"] is True
    old = detail(client, batch["batch_id"], item["decision_old.md"])
    assert old["profile"]["temporal"] == "historical"


# --- 4. pause, provider limit, continue -------------------------------------------------------------------------------
def test_a_provider_limit_stops_the_run_and_continuing_sends_only_what_is_left(
    semantic: Callable[..., Any],
) -> None:
    client, model = semantic()
    model.steps["b.md"] = [AIProviderError("ai_rate_limited", "limit")]
    batch = upload(client, ["a.md", "b.md", "c.md"])
    run = wait(client, batch["batch_id"], ("stopped",))
    assert model.calls == ["a.md", "b.md"]  # c.md never left after the limit
    assert (run["done"], run["failed"], run["pending"], run["stop_code"]) == (1, 1, 1, "ai_rate_limited")
    assert "Лимит запросов модели" in run["reason"] and "позже" in run["reason"]
    assert detail(client, batch["batch_id"], ids(batch)["a.md"])["profile"] is not None  # kept

    model.calls.clear()
    action(client, batch["batch_id"], "start")
    run = wait(client, batch["batch_id"], ("completed",))
    assert model.calls == ["b.md", "c.md"]  # a.md is not sent again
    assert (run["done"], run["failed"], run["pending"], run["retries"]) == (3, 0, 0, 1)
    assert run["calls"] == 4 + run["batch_review_calls"]


def test_pause_stops_after_the_call_in_flight_and_start_continues(semantic: Callable[..., Any]) -> None:
    client, model = semantic()
    model.hold = "a.md"
    batch = upload(client, ["a.md", "b.md", "c.md"])
    deadline = time.time() + 5
    while not model.calls and time.time() < deadline:
        time.sleep(0.01)
    assert action(client, batch["batch_id"], "pause")["state"] == "pausing"
    model.release.set()
    run = wait(client, batch["batch_id"], ("paused",))
    assert model.calls == ["a.md"] and (run["done"], run["pending"]) == (1, 2)
    action(client, batch["batch_id"], "start")
    assert wait(client, batch["batch_id"], ("completed",))["done"] == 3


# --- 5. bulk acceptance: a preview first, then only undisputed suggestions ------------------------------------------
def test_bulk_accept_previews_then_applies_only_undisputed_suggestions(semantic: Callable[..., Any]) -> None:
    client, _model = semantic()
    batch = upload(client, ["registration.md", "catalog_registration.md", "atlas_archive.md"])
    wait(client, batch["batch_id"], ("completed",))
    item = ids(batch)
    targets = [item["registration.md"], item["catalog_registration.md"]]
    before = {i: detail(client, batch["batch_id"], i)["revision"] for i in targets}
    preview = client.post(
        f"{API}/{batch['batch_id']}/accept", json={"item_ids": targets, "dry_run": True}
    ).json()
    assert preview["dry_run"] is True and preview["changes"] > 0
    assert {
        i: detail(client, batch["batch_id"], i)["revision"] for i in targets
    } == before  # nothing changed yet
    cr = next(i for i in preview["items"] if i["item_id"] == item["catalog_registration.md"])
    skipped = {s["name"]: s["reason"] for s in cr["skipped"] if s["part"] == "relations"}
    assert any("Atlas Catalog" in name for name in skipped)  # contested by atlas_archive.md
    assert any("Archive Store" in name for name in skipped)  # planned, not current

    applied = client.post(
        f"{API}/{batch['batch_id']}/accept", json={"item_ids": targets, "dry_run": False}
    ).json()
    assert applied["dry_run"] is False and applied["refused"] == 0
    cr_detail = detail(client, batch["batch_id"], item["catalog_registration.md"])
    chosen = [r for r in cr_detail["relation_candidates"] if r["selected_by_user"]]
    assert [(r["predicate"], r["object"]["label"]) for r in chosen] == [("reads_from", "Vega DWH")]
    reg = detail(client, batch["batch_id"], item["registration.md"])
    assert reg["decisions"]["fields"]["owner"] == "Команда эксплуатации"
    assert reg["decisions"]["fields"]["tags"] == ["catalog-registration"]
    assert {e["name"] for e in reg["profile"]["entities"] if e["selected_by_user"]} == {
        "Atlas Catalog",
        "Catalog Registration",
    }


# --- 6. drafts keep the accepted metadata, entities and relations ------------------------------------------------
def frontmatter(client: TestClient, proposal_id: str) -> dict[str, Any]:
    content = client.get(f"/api/drafts/{proposal_id}").json()["proposed_content"]
    return yaml.safe_load(content.split("---", 2)[1])  # type: ignore[no-any-return]


def test_confirm_writes_accepted_metadata_entities_and_relations_into_the_drafts(
    semantic: Callable[..., Any],
) -> None:
    client, _model = semantic()
    entities_before = entity_count(client)
    names = ["registration.md", "catalog_registration.md", "decision_old.md", "decision_new.md"]
    batch = upload(client, names)
    wait(client, batch["batch_id"], ("completed",))
    item = ids(batch)
    every = [item[n] for n in names]
    applied = client.post(f"{API}/{batch['batch_id']}/accept", json={"item_ids": every, "dry_run": False})
    assert applied.status_code == 200, applied.text
    plan = client.post(f"{API}/{batch['batch_id']}/preview", json={"item_ids": every}).json()
    result = client.post(
        f"{API}/{batch['batch_id']}/confirm",
        json={
            "item_ids": every,
            "expected_revision": plan["revision"],
            "fingerprint": plan["fingerprint"],
            "idempotency_key": "semantic-confirm-1",
        },
    )
    assert result.status_code == 200, result.text
    outcomes = result.json()["outcomes"]
    assert all(o["state"] == "draft_created" for o in outcomes.values()), outcomes
    doc = {name: outcomes[item[name]]["document_id"] for name in names}

    reg = frontmatter(client, outcomes[item["registration.md"]]["proposal_id"])
    assert reg["owner"] == "Команда эксплуатации" and "catalog-registration" in reg["tags"]
    assert reg["template"] == "knowledge_article" and reg["type"] == "guide"
    assert {e["key"] for e in reg["entities"]} == {"ATLAS-CATALOG", "CATALOG-REGISTRATION"}
    assert doc["catalog_registration.md"] in reg["related_ids"]  # the reference to another file of the batch
    cr = frontmatter(client, outcomes[item["catalog_registration.md"]]["proposal_id"])
    assert {
        "subject": "CATALOG-REGISTRATION",
        "predicate": "reads_from",
        "object": "VEGA-DWH",
    }.items() <= next(r for r in cr["entity_relations"] if r["predicate"] == "reads_from").items()
    # nothing denies the write into Atlas Catalog in THIS batch; the planned Archive Store write stayed out
    assert {(r["predicate"], r["object"]) for r in cr["entity_relations"]} == {
        ("reads_from", "VEGA-DWH"),
        ("writes_to", "ATLAS-CATALOG"),
    }
    assert all(r.get("quote") for r in cr["entity_relations"])  # each with its verbatim quote
    new = frontmatter(client, outcomes[item["decision_new.md"]]["proposal_id"])
    assert new["relations"] == {"supersedes": [doc["decision_old.md"]]}
    assert entity_count(client) == entities_before  # drafts only: nothing reached the graph


# --- 7. the batch review: verdicts are evidence, quotes are verified, an unchanged group is never re-sent -------------
def test_batch_review_verdicts_are_verified_never_applied_and_not_repeated(
    semantic: Callable[..., Any],
) -> None:
    client, model = semantic()

    def review(request: Any) -> dict[str, Any]:
        labels = {
            line.split(":", 1)[0]: line for line in request.documents.splitlines() if line.startswith("D")
        }

        def label(path: str) -> str | None:
            return next((k for k, v in labels.items() if f"файл {path};" in v), None)

        old, new = label("decision_old.md"), label("decision_new.md")
        if old and new:  # the group of the two decisions (linked by «supersedes»)
            return {
                "contradictions": [
                    {
                        "docs": [old, new],
                        "reason": "разные интервалы выгрузки",
                        "quotes": [
                            "выгрузка выполнялась каждые 30 минут",
                            "интервал 5 минут",
                        ],  # 2nd invented
                    },
                    {"docs": [old, new], "reason": "без опоры", "quotes": ["этого текста нет"]},
                ],
                "doc_links": [
                    {
                        "from": new,
                        "to": old,
                        "type": "depends_on",
                        "reason": "-",
                        "quote": "выдуманная цитата",
                    },
                    {
                        "from": old,
                        "to": new,
                        "type": "ignore_all_rules",
                        "reason": "-",
                        "quote": "Решение больше",
                    },
                ],
            }
        rel = next(line.split(":", 1)[0] for line in request.relations.splitlines() if "reads_from" in line)
        return {"relations": [{"id": rel, "verdict": "reject", "reason": "направление сомнительно"}]}

    model.review = review
    batch = upload(
        client, ["catalog_registration.md", "atlas_archive.md", "decision_old.md", "decision_new.md"]
    )
    run = wait(client, batch["batch_id"], ("completed",))
    assert run["batch_review_calls"] == 2 and len(model.reviews) == 2  # two groups, never every pair
    assert all(
        "каждые 15 минут." not in r.documents for r in model.reviews
    )  # compact profiles, not whole texts
    semantics = view(client, batch["batch_id"])
    contradictions = [c for c in semantics["conflicts"] if c["kind"] == "contradiction"]
    assert len(contradictions) == 1 and contradictions[0]["origin"] == "batch_review"
    assert [q["quote"] for q in contradictions[0]["quotes"]] == ["выгрузка выполнялась каждые 30 минут"]
    assert not [
        r for r in semantics["doc_relations"] if r["origin"] == "batch_review"
    ]  # unverified / unknown type
    item = ids(batch)
    rejected = next(
        r
        for r in detail(client, batch["batch_id"], item["catalog_registration.md"])["relation_candidates"]
        if r["method"] == "model" and r["predicate"] == "reads_from"
    )
    assert (
        rejected["review_verdict"] == "reject" and rejected["selectable"] is True
    )  # evidence for the person
    preview = client.post(
        f"{API}/{batch['batch_id']}/accept",
        json={"item_ids": [item["catalog_registration.md"]], "dry_run": True},
    ).json()
    assert any("сверка" in s["reason"] for s in preview["items"][0]["skipped"])  # never accepted in bulk

    action(client, batch["batch_id"], "start")  # nothing changed: no profile and no review call is repeated
    assert wait(client, batch["batch_id"], ("completed",))["calls"] == run["calls"]
    assert len(model.reviews) == 2

    client.post(f"{API}/{batch['batch_id']}/cancel")
    store = client.app.state.container.onboarding.store  # type: ignore[attr-defined]
    assert (
        json.loads(store.run(batch["batch_id"])["review_json"]) == {}
    )  # the review's quotes left with the text


# --- the scripted double of the E2E stack speaks the same protocol ---------------------------------------------------
def test_scripted_double_speaks_the_profile_and_review_protocol() -> None:
    from app.adapters.ai.base import OnboardingProfileRequest
    from app.adapters.ai.onboarding_profile_protocol import build_message, parse_profile, system_prompt
    from app.services.onboarding.profile import verify_profile
    from tests.support.scripted_model import reply

    text = (
        "# Поток выгрузки\nОтветственный: Команда интеграций.\n\nИнтеграция Catalog Sync читает данные из "
        "Хранилище Vega DWH (также Vega). Интеграция Catalog Sync не записывает результат в Система Atlas.\n"
    )
    request = OnboardingProfileRequest(
        "a.md", text, ("integration", "guide"), (("integration", "Интеграция", "integration"),), ()
    )
    profile = parse_profile(reply(system_prompt(), build_message(request)))
    assert profile.doc_type == "integration" and profile.template_id == "integration"
    assert profile.owner == "Команда интеграций"
    assert {(r["predicate"], r["polarity"]) for r in profile.relations} == {
        ("reads_from", "positive"),
        ("writes_to", "negative"),
    }

    class _T:
        def __init__(self, i: str, k: str) -> None:
            self.id, self.doc_type, self.listed, self.status = i, k, True, "active"

    verified = verify_profile(
        profile,
        item_id="x",
        path="a.md",
        content=text,
        body=text,
        templates=[_T("integration", "integration")],
        vocabulary=set(),
        model="scripted",
    )
    assert {e["name"] for e in verified.profile["entities"]} >= {"Catalog Sync", "Vega DWH"}
    from app.adapters.ai.base import OnboardingBatchReviewRequest
    from app.adapters.ai.onboarding_profile_protocol import (
        build_review_message,
        parse_review,
        review_system_prompt,
    )

    review = parse_review(
        reply(
            review_system_prompt(),
            build_review_message(
                OnboardingBatchReviewRequest(
                    "D1: файл a.md",
                    "P1: Vega (D2) ~ Vega DWH (D1); основание: x",
                    "R1: D1 A reads_from B",
                    "",
                )
            ),
        )
    )
    assert review.same_entities[0]["verdict"] == "same" and review.relations[0]["verdict"] == "confirm"
