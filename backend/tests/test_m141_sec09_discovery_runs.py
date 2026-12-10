"""M14.1 SEC-09 — a relationship-discovery run's counts stand on EVERY document the run read.

A run reads the documents it processed (a whole-base run: every approved document, they decided what was processed and
counted), and the entity / relation declarations of its reader's graph (its registry resolves mentions with them,
`already_verified` compares with them). Revoking any of them withholds the counts; a whole-base run stored before
M14.1 has no record of what it read and fails closed (docs/M14_GRAPH_EVIDENCE.md, two worlds).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_m14_pre05_more_surfaces import RD, RevokingRepository, _run, revoke_access
from tests.test_relationship_discovery import ALPHA, BETA, doc

QUIET = doc("DEMO-RD-Q", "# Тихий документ\n\nЗдесь нет ни систем, ни потоков, ни наборов данных.\n")
WRITER = doc(
    "DEMO-RD-W",
    "# Поток W\n\nINT-ALPHA-DEMO writes `model_code` into dataset DATASET-ALPHA-DEMO.\n\n"
    "INT-ALPHA-OLD writes `model_code` into dataset DATASET-ALPHA-DEMO.\n",
)
DECLARES = doc(  # INT-ALPHA-OLD is an alias: with this declaration both sentences are ONE hypothesis, without it two
    "DEMO-RD-E",
    "# Реестр\n\nОбъявления сущностей потока.\n",
    extra=(
        "entities:\n  - key: INT-ALPHA-DEMO\n    kind: integration\n    name: Поток Альфа\n"
        "    aliases: [INT-ALPHA-OLD]\n  - key: DATASET-ALPHA-DEMO\n    kind: dataset\n    name: Набор Альфа\n"
    ),
)


@pytest.fixture
def make(client_factory: Callable[..., TestClient], workspace: Path) -> Callable[..., tuple[TestClient, Any]]:
    def build(*docs: str) -> tuple[TestClient, RevokingRepository]:
        for text in docs:
            doc_id = text.split("id: ", 1)[1].split("\n", 1)[0]
            (workspace / f"{doc_id}.md").write_text(text, encoding="utf-8")
        client = client_factory()
        return client, revoke_access(client.app.state.container)  # type: ignore[attr-defined]

    return build


def _served(client: TestClient, run_id: str) -> dict[str, Any]:
    return dict(client.get(f"{RD}/runs/{run_id}").json())


def test_a_whole_base_run_withholds_its_counts_when_a_document_without_candidates_is_revoked(
    make: Callable[..., tuple[TestClient, RevokingRepository]],
) -> None:
    client, repo = make(ALPHA, BETA, QUIET)
    whole = _run(client, mode="rules")
    assert whole["withheld"] is False and whole["documents_total"] >= 3  # the oracle's precondition
    repo.hidden.add("DEMO-RD-Q")  # processed and counted, no candidate and no note names it
    served = _served(client, whole["id"])
    assert served["withheld"] is True and served["documents_total"] == served["candidates"] == 0
    assert all(_served(client, whole["id"]) == served for _ in range(2))
    listed = {r["id"]: r for r in client.get(f"{RD}/runs").json()}
    assert listed[whole["id"]]["withheld"] is True and listed[whole["id"]]["documents_total"] == 0
    repo.hidden.clear()
    assert _served(client, whole["id"]) == whole


def test_a_whole_base_run_stored_without_its_reads_fails_closed(
    make: Callable[..., tuple[TestClient, RevokingRepository]],
) -> None:
    client, _ = make(ALPHA, BETA)
    whole = _run(client, mode="rules")
    store = client.app.state.container.relationship_discovery.store  # type: ignore[attr-defined]
    store.set_run_scope(whole["id"], [])  # what a run stored before M14.1 looks like
    served = _served(client, whole["id"])
    assert served["withheld"] is True and served["documents_total"] == 0


def test_an_explicit_run_stands_on_the_declarations_its_registry_resolved(
    make: Callable[..., tuple[TestClient, RevokingRepository]],
) -> None:
    client, repo = make(WRITER, DECLARES)
    repo.hidden.add("DEMO-RD-E")  # world N: the declaration was never visible
    world_n = _run(client, mode="rules", document_ids=["DEMO-RD-W"])
    repo.hidden.clear()
    world_r = _run(client, mode="rules", document_ids=["DEMO-RD-W"])  # world R: visible while the run read it
    assert (world_n["candidates"], world_r["candidates"]) == (
        2,
        1,
    )  # the oracle's precondition: the worlds differ
    repo.hidden.add("DEMO-RD-E")  # revoked later
    served = _served(client, world_r["id"])
    assert served["withheld"] is True and served["candidates"] == served["documents_total"] == 0
    assert _served(client, world_n["id"]) == world_n  # it never read the declaration


def test_an_explicit_run_over_visible_documents_is_unchanged_by_an_unrelated_revocation(
    make: Callable[..., tuple[TestClient, RevokingRepository]],
) -> None:
    client, repo = make(WRITER, DECLARES, QUIET)
    run = _run(client, mode="rules", document_ids=["DEMO-RD-W"])
    repo.hidden.add("DEMO-RD-Q")  # not processed, declares nothing the run's registry or graph held
    assert _served(client, run["id"]) == run
