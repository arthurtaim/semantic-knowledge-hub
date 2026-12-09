"""Project-documentation checks (docs/DOCUMENTATION_GOVERNANCE.md): metadata of `docs/*.md`, relative links and
anchors, the docs and reports indexes, `make` targets, agent skills, flags named in agent instructions and the
enumerations that documents repeat from code. Each rule is shown to FAIL on a broken mini-repository first; the last
test runs every rule on this repository — that is the gate `make check` and `make docs-check` enforce."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.actuality import ACTUALITY_STATUSES
from app.domain.freshness import DEFAULT_DAYS
from app.domain.importance import IMPORTANCE_LEVELS
from app.domain.models import DocStatus, DocType
from app.tools import docs_check
from app.tools.docs_check import Issue

REPO = Path(__file__).resolve().parents[2]

GOOD_FM = """---
type: architecture
status: current
milestones: [M12]
components: [governance]
tags: [review-cycle]
related: [B.md]
reviewed_at: 2026-12-09
reviewed_commit: eb04832
---
# A

Text with a [link](B.md#second-part) and ![image](images/x.png).
"""


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    base = {
        "Makefile": "check: lint test\ndocs-check:\n\techo ok\n",
        "docs/README.md": "---\ntype: index\nstatus: current\n---\n# Docs\n\n[A](A.md) · [B](B.md)\n",
        "docs/A.md": GOOD_FM,
        "docs/B.md": "---\ntype: guide\nstatus: current\ncomponents: [ui]\n---\n# B\n\n## Second part\n\nText.\n",
        "docs/images/x.png": "png",
        "reports/README.md": "# Reports\n\n- `m1/` — stage M1\n",
        "reports/m1/REPORT.md": "# Old report with a [dead link](gone.md)\n",
    }
    base.update(files)
    for rel, text in base.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def _codes(issues: list[Issue]) -> list[str]:
    return sorted(f"{i.check}:{i.path}" for i in issues)


def test_a_consistent_mini_repository_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path, {})
    assert docs_check.check_frontmatter(root) == []
    assert docs_check.check_links(root) == []
    assert docs_check.check_index(root) == []
    assert docs_check.check_reports_index(root) == []


def test_historical_reports_are_never_link_checked(tmp_path: Path) -> None:
    # reports are snapshots: a dead link in an old report is history, not a defect to rewrite (owner rule)
    root = _repo(tmp_path, {})
    assert all(not i.path.startswith("reports/m1/") for i in docs_check.check_links(root))


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("# No front matter\n", "front matter"),
        ("---\ntype: novel\nstatus: current\ncomponents: [ui]\n---\n# X\n", "type"),
        ("---\ntype: guide\nstatus: fresh\ncomponents: [ui]\n---\n# X\n", "status"),
        ("---\ntype: guide\nstatus: current\ncomponents: [kitchen]\n---\n# X\n", "component"),
        ("---\ntype: guide\nstatus: current\n---\n# X\n", "components"),
        ("---\ntype: guide\nstatus: superseded\ncomponents: [ui]\n---\n# X\n", "superseded_by"),
        ("---\ntype: guide\nstatus: historical\nsuperseded_by: A.md\n---\n# X\n", "superseded_by"),
        ("---\ntype: guide\nstatus: current\ncomponents: [ui]\nrelated: [Nope.md]\n---\n# X\n", "Nope.md"),
        ("---\ntype: guide\nstatus: current\ncomponents: [ui]\ntags: [Bad Tag]\n---\n# X\n", "tag"),
        ("---\ntype: guide\nstatus: current\ncomponents: [ui]\nmilestones: [v2]\n---\n# X\n", "milestone"),
        (
            "---\ntype: guide\nstatus: current\ncomponents: [ui]\nreviewed_at: 2026-12-09\n---\n# X\n",
            "reviewed_commit",
        ),
        ("---\ntype: guide\nstatus: current\ncomponents: [ui]\nowner_mood: calm\n---\n# X\n", "owner_mood"),
        ("---\ntype: guide\nstatus: current\ncomponents: [ui]\nid: lower-case\n---\n# X\n", "id"),
    ],
)
def test_front_matter_rules(tmp_path: Path, text: str, fragment: str) -> None:
    root = _repo(tmp_path, {"docs/B.md": text})
    issues = docs_check.check_frontmatter(root)
    assert [i.path for i in issues] == ["docs/B.md"], issues
    assert fragment in issues[0].message


def test_broken_link_image_and_anchor_are_reported(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "docs/A.md": GOOD_FM.replace("B.md#second-part", "B.md#missing-part").replace("x.png", "y.png")
            + "\n[gone](Gone.md) and `[not a link](Inline.md)`\n\n```\n[in a fence](Fence.md)\n```\n",
        },
    )
    messages = [i.message for i in docs_check.check_links(root)]
    assert any("missing-part" in m for m in messages)
    assert any("y.png" in m for m in messages)
    assert any("Gone.md" in m for m in messages)
    assert not any("Inline.md" in m or "Fence.md" in m for m in messages)


def test_cyrillic_heading_anchor_resolves_like_github(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "docs/B.md": "---\ntype: guide\nstatus: current\ncomponents: [ui]\n---\n# B\n\n"
            "## 4. «Подтвердить проверку» и `reviewed_at`\n",
            "docs/A.md": GOOD_FM.replace("B.md#second-part", "B.md#4-подтвердить-проверку-и-reviewed_at"),
        },
    )
    assert docs_check.check_links(root) == []


def test_unindexed_document_and_unlisted_report_folder(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "docs/C.md": "---\ntype: guide\nstatus: current\ncomponents: [ui]\n---\n# C\n",
            "reports/m2/REPORT.md": "# M2\n",
        },
    )
    assert _codes(docs_check.check_index(root)) == ["index:docs/C.md"]
    assert _codes(docs_check.check_reports_index(root)) == ["reports:reports/m2"]


def test_unknown_make_target(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "CLAUDE.md": "Run `make check`, `make docs-check` and `make docz`.\n\n```bash\nmake lint-all\n```\n"
        },
    )
    assert sorted(i.message for i in docs_check.check_make_targets(root)) == [
        "unknown make target `docz`",
        "unknown make target `lint-all`",
    ]


def test_skill_name_must_match_its_folder(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            ".claude/skills/good/SKILL.md": "---\nname: good\ndescription: Does a thing.\n---\n# Good\n",
            ".claude/skills/bad/SKILL.md": "---\nname: other\ndescription: ''\n---\n# Bad\n",
            ".claude/agents/reviewer.md": "---\nname: reviewer\ndescription: Reviews.\n---\nBody\n",
        },
    )
    assert _codes(docs_check.check_skills(root)) == ["skills:.claude/skills/bad/SKILL.md"] * 2


def test_flags_named_in_agent_instructions_must_exist_in_code(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "backend/app/config.py": "stt_adapter = 'STT_ADAPTER'\n",
            "AGENTS.md": "Flags: `STT_ADAPTER`, `STT_ALLOW_CLOUD=true`, `GONE_FLAG`, header `X-SKH-Client`.\n",
        },
    )
    assert [i.message for i in docs_check.check_flags(root)] == [
        "`STT_ALLOW_CLOUD` is not found in the code, Makefile or deploy files",
        "`GONE_FLAG` is not found in the code, Makefile or deploy files",
    ]


def _schema_doc(types: list[str]) -> str:
    listed = ", ".join(f"`{t}`" for t in types)
    statuses = ", ".join(f"`{s.value}`" for s in DocStatus)
    levels = ", ".join(f"`{level}`" for level in IMPORTANCE_LEVELS)
    return (
        "---\ntype: contract\nstatus: current\ncomponents: [knowledge]\n---\n# Schema\n\n"
        f"- `type`: {listed}.\n- `status`: {statuses}.\n- `importance`: {levels}, or absent.\n"
    )


def test_document_types_in_the_schema_doc_follow_the_code(tmp_path: Path) -> None:
    all_types = [t.value for t in DocType]
    root = _repo(tmp_path, {"docs/DOCUMENT_SCHEMA.md": _schema_doc(all_types)})
    assert [i for i in docs_check.check_contracts(root) if "DOCUMENT_SCHEMA" in i.path] == []
    drifted = [
        t for t in all_types if t not in ("source", "dataset", "guide")
    ]  # the drift found on 2026-12-09
    root = _repo(tmp_path, {"docs/DOCUMENT_SCHEMA.md": _schema_doc(drifted)})
    issues = [i for i in docs_check.check_contracts(root) if "DOCUMENT_SCHEMA" in i.path]
    assert len(issues) == 1 and "dataset" in issues[0].message and "guide" in issues[0].message


def test_actuality_values_and_review_cycle_follow_the_code(tmp_path: Path) -> None:
    rows = "\n".join(f"| `{s}` | label |" for s in ACTUALITY_STATUSES[:3])
    days = ", ".join(f"T{n} {DEFAULT_DAYS[level]}" for n, level in enumerate(DEFAULT_DAYS, 1))
    root = _repo(
        tmp_path,
        {
            "docs/DOCUMENT_ACTUALITY.md": f"---\ntype: architecture\nstatus: current\ncomponents: [governance]\n"
            f"---\n# Actuality\n\n| Value | Label |\n|---|---|\n{rows}\n",
            "docs/DOCUMENT_FRESHNESS.md": f"---\ntype: architecture\nstatus: current\ncomponents: [governance]\n"
            f"---\n# Plan\n\nCycle ({days} days). Wrong: T1 — 30 дней, T2 — 180, T3 — 365, T4 — 730.\n",
        },
    )
    messages = [i.message for i in docs_check.check_contracts(root)]
    assert any("outdated" in m for m in messages)  # the missing fourth value
    assert sum("review cycle" in m for m in messages) == 1  # only the wrong line


def _governance_doc(types: list[str], components: list[str]) -> str:
    ticked = lambda values: ", ".join(f"`{v}`" for v in values)  # noqa: E731
    return (
        "---\ntype: guide\nstatus: current\ncomponents: [agents]\n---\n# Governance\n\n"
        f"- `type`: {ticked(types)}\n- `status`: {ticked(docs_check.DOC_STATUSES)}\n"
        f"- `components`: {ticked(components)}\n"
    )


def test_the_governance_vocabulary_follows_the_checker(tmp_path: Path) -> None:
    # the hyphenated component `tracker-sync` and `ai-providers` are part of the vocabulary line
    good = _governance_doc(list(docs_check.DOC_TYPES), list(docs_check.COMPONENTS))
    root = _repo(tmp_path, {"docs/DOCUMENTATION_GOVERNANCE.md": good})
    assert [i for i in docs_check.check_contracts(root) if "GOVERNANCE" in i.path] == []
    drifted = _governance_doc(list(docs_check.DOC_TYPES[:-1]), [*docs_check.COMPONENTS[:-1], "kitchen"])
    root = _repo(tmp_path, {"docs/DOCUMENTATION_GOVERNANCE.md": drifted})
    messages = [i.message for i in docs_check.check_contracts(root) if "GOVERNANCE" in i.path]
    assert len(messages) == 2
    assert "audit" in messages[0] and "evaluation" in messages[1] and "kitchen" in messages[1]


def test_changed_files_point_to_the_documents_to_review(tmp_path: Path) -> None:
    root = _repo(tmp_path, {})
    impact = docs_check.docs_for_changes(
        root, ["backend/app/services/actuality.py", "frontend/src/pages/X.tsx"]
    )
    assert impact.components == ["governance", "ui"]
    assert impact.documents == ["docs/A.md", "docs/B.md"]
    assert "docs/API_CONTRACTS.md" not in impact.contracts
    impact = docs_check.docs_for_changes(
        root, ["backend/app/api/actuality.py", "backend/app/domain/models.py"]
    )
    assert "docs/API_CONTRACTS.md" in impact.contracts and "docs/DOCUMENT_SCHEMA.md" in impact.contracts


def test_this_repository_passes_every_documentation_check() -> None:
    issues = docs_check.run_checks(REPO)
    assert issues == [], "\n".join(str(i) for i in issues)


@pytest.mark.parametrize("rev", ["--output=/tmp/x", "-p", "main; rm -rf /", ""])
def test_changed_since_rejects_a_revision_that_is_not_a_plain_name(tmp_path: Path, rev: str) -> None:
    # `git diff <rev>...HEAD`: a value starting with `-` would become a git option, so only plain names pass
    with pytest.raises(ValueError, match="revision"):
        docs_check._changed_since(tmp_path, rev)


def test_documentation_changes_alone_do_not_point_to_more_documents(tmp_path: Path) -> None:
    # a change of docs/ or reports/ is the review itself — only code, config and instructions select documents
    root = _repo(tmp_path, {})
    impact = docs_check.docs_for_changes(
        root, ["docs/DOCUMENT_ACTUALITY.md", "reports/m1/REPORT.md", ".github/pull_request_template.md"]
    )
    assert impact.components == [] and impact.documents == []
