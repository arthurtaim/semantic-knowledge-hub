"""M14.1 remediation ledger — completeness and evidence links (reports/m14.1/REMEDIATION_LEDGER.yaml).

One record per card of the independent M14 audit registry (exactly 90, the ids are copied below from the audit
registry), every status from the allowed set, every FIXED_PENDING_REAUDIT backed by a commit and a test, every test
node and commit the ledger names exists. Statuses are the developer's; closure belongs to the re-audit, severity to
the auditor — this test checks the ledger's shape and references, not the fixes themselves.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / "reports" / "m14.1" / "REMEDIATION_LEDGER.yaml"

# The 90 card ids of the audit registry (reports/m14/audit/M14_AUDIT_DEFECTS.md on the audit branch), by root-cause group.
AUDIT_REGISTRY_IDS: tuple[str, ...] = (
    # RC-1
    "SEC-01", "SEC-02", "SEC-07", "SEC-08", "SEC-09", "GR-03", "TS-01", "TS-04", "TS-05", "TS-06",
    # RC-2, RC-3
    "SEC-03", "SEC-05",
    # RC-4
    "GR-05", "GR-06", "GR-07", "GR-11", "SEC-06", "GR-16",
    # RC-5
    "GR-01", "GR-02", "GR-04", "GR-08", "GR-09", "GR-10", "GR-13", "GR-14", "GR-15", "GR-17", "TS-07", "TS-15",
    "TS-16",
    # RC-6 … RC-10
    "PF-01", "PF-02", "PF-06", "PF-10", "PF-03", "PF-07", "PF-08", "PF-04", "PF-05", "PF-09",
    # RC-11
    "ER-01", "ER-02", "ER-03", "ER-04", "ER-05", "ER-06", "ER-08", "ER-09", "ER-10", "ER-11", "ER-12", "ER-13",
    "TS-11", "TS-12",
    # RC-12
    "EV-01", "EV-02", "EV-03", "EV-04", "EV-05", "EV-06", "EV-07", "EV-08", "EV-09", "EV-10", "EV-11", "EV-12",
    "EV-13", "EV-14", "EV-15", "EV-16", "EV-17", "EV-18", "EV-19", "TS-02", "AR-01",
    # RC-13
    "SM-01", "SM-02", "SM-03", "SM-04", "SM-05", "SM-06", "SM-07", "TS-09", "TS-17",
    # RC-14, RC-15
    "TS-08", "TS-10", "TS-13", "TS-14", "AR-02",
)  # fmt: skip

ALLOWED_STATUSES = frozenset(
    {
        "OPEN",
        "REPRODUCED",
        "FIXED_PENDING_REAUDIT",
        "PARTIAL",
        "BLOCKED_EXTERNAL",
        "PROPOSED_DEFERRED",
        "OWNER_ACCEPTED_LIMITATION",
        "NOT_REPRODUCED",
    }
)
NEW_FINDING_IDS = tuple(f"F-141-{n:02d}" for n in range(1, 13))


@pytest.fixture(scope="module")
def ledger() -> dict[str, Any]:
    data = yaml.safe_load(LEDGER.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _records(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    return list(ledger["cards"]) + list(ledger.get("new_findings") or [])


def test_the_registry_constant_has_ninety_distinct_ids() -> None:
    assert len(AUDIT_REGISTRY_IDS) == 90 and len(set(AUDIT_REGISTRY_IDS)) == 90


def test_the_ledger_header_names_the_audited_and_base_commits(ledger: dict[str, Any]) -> None:
    assert ledger["schema"] == "skh-m14.1-remediation/1"
    assert ledger["audited_sha"] == "b16b88b" and ledger["base_sha"] == "d190988"
    assert re.fullmatch(r"[0-9a-f]{7,40}", str(ledger["head_sha"]))
    assert {card["root_cause_group"] for card in ledger["cards"]} <= set(ledger["groups"])


def test_one_record_per_audit_card_and_no_duplicates(ledger: dict[str, Any]) -> None:
    ids = [card["id"] for card in ledger["cards"]]
    assert len(ids) == 90
    assert not [card_id for card_id, n in Counter(ids).items() if n > 1]
    assert set(ids) == set(AUDIT_REGISTRY_IDS)


def test_the_new_findings_are_listed_apart_without_an_audit_severity(ledger: dict[str, Any]) -> None:
    found = [f["id"] for f in ledger["new_findings"]]
    assert found == list(NEW_FINDING_IDS)
    assert not set(found) & set(AUDIT_REGISTRY_IDS)
    assert all(f["audit_severity"] is None for f in ledger["new_findings"])


def test_every_status_is_allowed_and_every_record_needs_a_reaudit(ledger: dict[str, Any]) -> None:
    for record in _records(ledger):
        assert record["status"] in ALLOWED_STATUSES, record["id"]
        assert record["reaudit_required"] is True, record["id"]


def test_audit_fields_of_every_card_are_non_empty_strings(ledger: dict[str, Any]) -> None:
    for card in ledger["cards"]:
        for field in ("title", "audit_severity", "audit_check", "origin", "root_cause_group"):
            value = card[field]
            assert isinstance(value, str) and value.strip(), (card["id"], field)


def test_a_fix_pending_reaudit_has_a_commit_and_a_test(ledger: dict[str, Any]) -> None:
    for record in _records(ledger):
        if record["status"] == "FIXED_PENDING_REAUDIT":
            assert record["commits"], record["id"]
            assert record["tests"], record["id"]


def test_every_listed_test_exists_in_its_file(ledger: dict[str, Any]) -> None:
    missing: list[str] = []
    for record in _records(ledger):
        for node in record["tests"]:
            path, _, name = node.partition("::")
            file = REPO / path
            assert name, node
            if not file.is_file():
                missing.append(f"{record['id']}: {node} (no file)")
                continue
            source = file.read_text(encoding="utf-8")
            if path.endswith(".py"):
                function = name.split("[", 1)[0]  # a parametrised id is not part of the function name
                found = re.search(rf"^\s*(?:async\s+)?def {re.escape(function)}\b", source, re.MULTILINE)
            else:
                found = name in source  # a vitest / Playwright test is named by its title
            if not found:
                missing.append(f"{record['id']}: {node}")
    assert not missing, missing


def _git_ok(git: str, *args: str) -> bool:
    done = subprocess.run(  # noqa: S603 — the git found on PATH with fixed arguments and ledger SHAs
        [git, "-C", str(REPO), *args], capture_output=True, check=False
    )
    return done.returncode == 0


def test_every_listed_commit_resolves(ledger: dict[str, Any]) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not available")
    if not _git_ok(git, "rev-parse", "--git-dir"):
        pytest.skip("not a git checkout")
    shas = {ledger["audited_sha"], ledger["base_sha"], ledger["head_sha"]}
    shas |= {sha for record in _records(ledger) for sha in record["commits"]}
    unknown = [sha for sha in sorted(shas) if not _git_ok(git, "cat-file", "-e", f"{sha}^{{commit}}")]
    assert not unknown, unknown
