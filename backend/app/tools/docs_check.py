"""Checks of the PROJECT documentation (docs/DOCUMENTATION_GOVERNANCE.md) — not of the knowledge base.

Only what is unambiguous is checked: the metadata header of every `docs/*.md`, relative links and anchors, the docs
and reports indexes, `make` targets, the front matter of agent skills, flags named in agent instructions and the
enumerations that documents repeat from code. Historical reports under `reports/` are never checked or rewritten.

    python -m app.tools.docs_check                       # every check; exit 1 on any issue (`make docs-check`)
    python -m app.tools.docs_check --changed-since main  # which documents a change should make you review
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import typing
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import yaml

from app.domain.actuality import ACTUALITY_STATUSES
from app.domain.freshness import DEFAULT_DAYS
from app.domain.importance import IMPORTANCE_LEVELS
from app.domain.models import DocStatus, DocType

ROOT = Path(__file__).resolve().parents[3]

# --- The vocabulary of the metadata header (docs/DOCUMENTATION_GOVERNANCE.md §2 repeats it; a check keeps both equal).
DOC_TYPES = (
    "index",
    "guide",
    "runbook",
    "architecture",
    "adr",
    "contract",
    "requirements",
    "status",
    "plan",
    "report",
    "audit",
)
DOC_STATUSES = ("current", "proposed", "historical", "superseded")
COMPONENTS = (
    "knowledge",
    "search",
    "assistant",
    "graph",
    "authoring",
    "governance",
    "work",
    "tracker-sync",
    "onboarding",
    "integrations",
    "ai-providers",
    "speech",
    "ui",
    "security",
    "deploy",
    "agents",
    "evaluation",
)
FIELDS = (
    "id",
    "type",
    "status",
    "milestones",
    "components",
    "tags",
    "related",
    "reviewed_at",
    "reviewed_commit",
    "superseded_by",
)
MAINTAINED = ("current", "proposed")

_ID_RE = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$")
_MILESTONE_RE = re.compile(r"^M\d+(?:\.\d+)*(?:-[A-Z]\d*)?$")
_TAG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_LINK_RE = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_HTML_ANCHOR_RE = re.compile(r"<a\s+(?:id|name)=\"([^\"]+)\"")
_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*:(?!=)", re.MULTILINE)
_MAKE_INLINE_RE = re.compile(r"`(?:[A-Z_][A-Z0-9_]*=\S*\s+)*make\s+([a-z0-9][a-z0-9-]*)([^`]?)")
_MAKE_FENCED_RE = re.compile(r"(?:^|[;&|]\s*|\s)make\s+([a-z0-9][a-z0-9-]*)(\S?)")
_FLAG_RE = re.compile(r"`([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?:=[^`]*)?`")
_REVIEW_CYCLE_RE = re.compile(
    r"T1\D{0,8}?(\d{2,4})\b.*?T2\D{0,8}?(\d{2,4})\b.*?T3\D{0,8}?(\d{2,4})\b.*?T4\D{0,8}?(\d{2,4})\b"
)


@dataclass(frozen=True)
class Issue:
    check: str
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line} [{self.check}] {self.message}"


@dataclass
class Impact:
    """What a change touches: components, maintained documents of those components, contracts, agent instructions."""

    components: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)
    contracts: list[str] = field(default_factory=list)
    agent_instructions: list[str] = field(default_factory=list)


# --- helpers -----------------------------------------------------------------------------------------------------


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def split_front_matter(text: str) -> tuple[dict[str, object] | None, int]:
    """The YAML header of a Markdown file (None when there is none) and the number of lines it takes."""
    if not text.startswith("---\n"):
        return None, 0
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, 0
    loaded = yaml.safe_load(text[4:end]) or {}
    header = loaded if isinstance(loaded, dict) else {}
    return {str(k): v for k, v in header.items()}, text[: end + 5].count("\n")


def _project_docs(root: Path) -> list[Path]:
    return sorted((root / "docs").glob("*.md"))


def _markdown_files(root: Path) -> list[Path]:
    """The navigable documentation: everything an engineer or an agent follows links in. Historical reports are
    snapshots and are left alone; only the reports index and new governance notes are included."""
    files: list[Path] = []
    for name in ("README.md", "AGENTS.md", "CLAUDE.md"):
        if (root / name).is_file():
            files.append(root / name)
    for folder, pattern in (
        ("docs", "**/*.md"),
        (".claude", "**/*.md"),
        (".github", "**/*.md"),
        ("reports/docs-governance", "**/*.md"),
    ):
        if (root / folder).is_dir():
            files.extend(sorted((root / folder).glob(pattern)))
    if (root / "reports/README.md").is_file():
        files.append(root / "reports/README.md")
    return files


def _status_of(path: Path) -> str | None:
    header, _ = split_front_matter(_read(path))
    status = header.get("status") if header else None
    return status if isinstance(status, str) else None


def _prose_lines(text: str, *, keep_code: bool = False) -> Iterator[tuple[int, str]]:
    """(line number, line) outside fenced code blocks and front matter, with inline code removed (or kept)."""
    _, skip = split_front_matter(text)
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if number <= skip:
            continue
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield number, line if keep_code else _INLINE_CODE_RE.sub("", line)


def _fenced_lines(text: str) -> Iterator[tuple[int, str]]:
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            yield number, line


def github_slug(heading: str) -> str:
    """The anchor GitHub gives a heading: link text kept, punctuation dropped, spaces → `-` (Cyrillic kept)."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = re.sub(r"<[^>]+>", "", text).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(text: str) -> set[str]:
    seen: dict[str, int] = {}
    found: set[str] = set(_HTML_ANCHOR_RE.findall(text))
    for _, line in _prose_lines(text, keep_code=True):
        match = _HEADING_RE.match(line)
        if not match:
            continue
        slug = github_slug(match.group(2))
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(slug if count == 0 else f"{slug}-{count}")
    return found


def _linked_paths(root: Path, path: Path) -> Iterator[tuple[int, str, Path | None, str]]:
    """(line, raw target, resolved file or None for a same-file anchor, fragment) of every relative link."""
    for number, line in _prose_lines(_read(path)):
        for match in _LINK_RE.finditer(line):
            target = match.group(1)
            if _SCHEME_RE.match(target):
                continue
            raw_path, _, fragment = target.partition("#")
            raw_path = unquote(raw_path.split("?", 1)[0])
            resolved = (path.parent / raw_path).resolve() if raw_path else None
            yield number, target, resolved, fragment


# --- checks ------------------------------------------------------------------------------------------------------


def check_frontmatter(root: Path) -> list[Issue]:
    """Every `docs/*.md` carries the metadata header of docs/DOCUMENTATION_GOVERNANCE.md §2."""
    issues: list[Issue] = []
    for path in _project_docs(root):
        rel = _rel(root, path)

        def add(message: str, rel: str = rel) -> None:
            issues.append(Issue("frontmatter", rel, 1, message))

        try:
            header, _ = split_front_matter(_read(path))
        except yaml.YAMLError as exc:
            add(f"front matter is not valid YAML: {exc}".splitlines()[0])
            continue
        if header is None:
            add("no front matter (type, status, … — docs/DOCUMENTATION_GOVERNANCE.md §2)")
            continue
        for name in header:
            if name not in FIELDS:
                add(f"unknown field `{name}`")
        doc_type, status = header.get("type"), header.get("status")
        if doc_type not in DOC_TYPES:
            add(f"unknown type `{doc_type}`; expected one of {', '.join(DOC_TYPES)}")
        if status not in DOC_STATUSES:
            add(f"unknown status `{status}`; expected one of {', '.join(DOC_STATUSES)}")
        doc_id = header.get("id")
        if doc_id is not None and not (isinstance(doc_id, str) and _ID_RE.match(doc_id)):
            add(f"id `{doc_id}` must look like `ADR-M13-01` / `SKH-DOC-SCHEMA`")
        components = _list(header.get("components"))
        for component in components:
            if component not in COMPONENTS:
                add(f"unknown component `{component}`")
        if status in MAINTAINED and doc_type != "index" and not components:
            add("a current or proposed document names its components")
        for milestone in _list(header.get("milestones")):
            if not _MILESTONE_RE.match(milestone):
                add(f"milestone `{milestone}` must look like `M12` / `M13.1` / `M11-A4`")
        for tag in _list(header.get("tags")):
            if not _TAG_RE.match(tag):
                add(f"tag `{tag}` must be lower-case kebab-case")
        for related in _list(header.get("related")):
            if not (path.parent / related).exists():
                add(f"related `{related}` does not exist")
        superseded_by = header.get("superseded_by")
        if status == "superseded" and not superseded_by:
            add("a superseded document names its replacement in `superseded_by`")
        if superseded_by and status != "superseded":
            add("`superseded_by` is only for status `superseded`")
        if isinstance(superseded_by, str) and not (path.parent / superseded_by).exists():
            add(f"superseded_by `{superseded_by}` does not exist")
        reviewed_at = header.get("reviewed_at")
        if reviewed_at is not None:
            if not isinstance(reviewed_at, date):
                add("reviewed_at must be a date YYYY-MM-DD")
            commit = header.get("reviewed_commit")
            if not (isinstance(commit, str) and _COMMIT_RE.match(commit)):
                add("reviewed_at needs `reviewed_commit` — the commit the document was compared with")
    return issues


def _list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def check_links(root: Path) -> list[Issue]:
    """Relative links and images point to existing files; `#anchors` to existing headings of Markdown targets."""
    issues: list[Issue] = []
    cache: dict[Path, set[str]] = {}
    root_resolved = root.resolve()
    for path in _markdown_files(root):
        rel = _rel(root, path)
        for number, target, resolved, fragment in _linked_paths(root, path):
            file = resolved or path.resolve()
            if root_resolved not in file.parents and file != root_resolved:
                issues.append(Issue("links", rel, number, f"`{target}` points outside the repository"))
                continue
            if not file.exists():
                issues.append(Issue("links", rel, number, f"`{target}` does not exist"))
                continue
            if fragment and file.suffix == ".md" and file.is_file():
                if file not in cache:
                    cache[file] = anchors(_read(file))
                if unquote(fragment).lower() not in cache[file]:
                    issues.append(Issue("links", rel, number, f"`{target}`: no heading `#{fragment}`"))
    return issues


def check_index(root: Path) -> list[Issue]:
    """Every `docs/*.md` is reachable from the docs index."""
    index = root / "docs/README.md"
    if not index.is_file():
        return [Issue("index", "docs/README.md", 1, "the docs index is missing")]
    linked = {resolved for _, _, resolved, _ in _linked_paths(root, index) if resolved}
    return [
        Issue("index", _rel(root, p), 1, "not linked from docs/README.md")
        for p in _project_docs(root)
        if p.name != "README.md" and p.resolve() not in linked
    ]


def check_reports_index(root: Path) -> list[Issue]:
    """Every folder under `reports/` is classified in reports/README.md (the reports themselves stay as they are)."""
    index = root / "reports/README.md"
    if not index.is_file():
        return [Issue("reports", "reports/README.md", 1, "the reports index is missing")]
    text = _read(index)
    return [
        Issue("reports", _rel(root, folder), 1, "folder is not listed in reports/README.md")
        for folder in sorted(p for p in (root / "reports").iterdir() if p.is_dir())
        if f"{folder.name}/" not in text
    ]


def check_make_targets(root: Path) -> list[Issue]:
    """`make <target>` in maintained documentation exists in the Makefile."""
    makefile = root / "Makefile"
    targets = set(_MAKE_TARGET_RE.findall(_read(makefile))) if makefile.is_file() else set()
    issues: list[Issue] = []
    for path in _markdown_files(root):
        if _status_of(path) in ("historical", "superseded") or path.is_relative_to(root / "docs/superpowers"):
            continue
        text = _read(path)
        rel = _rel(root, path)
        mentions: list[tuple[int, str, str]] = []
        for number, line in enumerate(text.splitlines(), 1):
            mentions += [(number, m.group(1), m.group(2)) for m in _MAKE_INLINE_RE.finditer(line)]
        for number, line in _fenced_lines(text):
            mentions += [(number, m.group(1), m.group(2)) for m in _MAKE_FENCED_RE.finditer(line)]
        for number, target, after in mentions:
            if after == "*" or target.endswith("-") or target in targets:
                continue  # `make claude-test-*` names a family of targets
            issues.append(Issue("make", rel, number, f"unknown make target `{target}`"))
    return issues


def check_skills(root: Path) -> list[Issue]:
    """Agent skills and agents have a name (the skill's folder) and a description — that is how they are found."""
    issues: list[Issue] = []
    for path in sorted((root / ".claude/skills").glob("*/SKILL.md")):
        rel = _rel(root, path)
        header, _ = split_front_matter(_read(path))
        header = header or {}
        if header.get("name") != path.parent.name:
            issues.append(Issue("skills", rel, 1, f"name `{header.get('name')}` differs from the folder"))
        if not str(header.get("description") or "").strip():
            issues.append(Issue("skills", rel, 1, "empty description"))
    for path in sorted((root / ".claude/agents").glob("*.md")):
        header, _ = split_front_matter(_read(path))
        header = header or {}
        if not header.get("name") or not str(header.get("description") or "").strip():
            issues.append(Issue("skills", _rel(root, path), 1, "an agent needs `name` and `description`"))
    return issues


def _code_corpus(root: Path) -> str:
    patterns = (
        ("backend", "**/*.py"),
        ("frontend/src", "**/*.ts"),
        ("frontend/src", "**/*.tsx"),
        ("frontend/e2e", "**/*.ts"),
        ("deploy", "**/*"),
    )
    parts: list[str] = []
    for folder, pattern in patterns:
        base = root / folder
        if base.is_dir():
            for path in base.glob(pattern):
                if (
                    path.is_file()
                    and "node_modules" not in path.parts
                    and path.suffix not in (".png", ".svg")
                ):
                    parts.append(path.read_text(encoding="utf-8", errors="replace"))
    for path in [*root.glob("docker-compose*.yml"), *root.glob("*.env.example"), root / ".env.example"]:
        if path.is_file():
            parts.append(_read(path))
    for name in ("Makefile", "frontend/vite.config.ts", "frontend/playwright.config.ts"):
        if (root / name).is_file():
            parts.append(_read(root / name))
    return "\n".join(parts)


def check_flags(root: Path) -> list[Issue]:
    """Configuration flags named in agent instructions exist — a renamed flag in an instruction misleads an agent."""
    corpus = _code_corpus(root)
    issues: list[Issue] = []
    files = [p for p in (root / "AGENTS.md", root / "CLAUDE.md") if p.is_file()]
    if (root / ".claude").is_dir():
        files += sorted((root / ".claude").glob("**/*.md"))
    for path in files:
        seen: set[str] = set()
        for number, line in enumerate(_read(path).splitlines(), 1):
            for flag in _FLAG_RE.findall(line):
                if flag in seen:
                    continue
                seen.add(flag)
                if not re.search(rf"(?<![A-Za-z0-9_]){re.escape(flag)}(?![A-Za-z0-9_])", corpus):
                    issues.append(
                        Issue(
                            "flags",
                            _rel(root, path),
                            number,
                            f"`{flag}` is not found in the code, Makefile or deploy files",
                        )
                    )
    return issues


def _ticked(text: str) -> list[str]:
    return re.findall(r"`([a-z0-9_]+(?:-[a-z0-9_]+)*)`", text)


def _vocab_line(text: str, name: str) -> tuple[int, list[str]] | None:
    """`- \\`name\\`: \\`a\\`, \\`b\\`` — the controlled-vocabulary line of a document."""
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(rf"^- `{re.escape(name)}`:\s*(.*)$", line)
        if match:
            return number, _ticked(match.group(1))
    return None


def _diff(label: str, documented: Iterable[str], expected: Iterable[str]) -> str | None:
    have, want = set(documented), set(expected)
    if have == want:
        return None
    missing = ", ".join(sorted(want - have)) or "—"
    extra = ", ".join(sorted(have - want)) or "—"
    return f"{label}: missing {missing}; not in code {extra}"


def _first_table_codes(text: str) -> tuple[int, list[str]]:
    rows: list[str] = []
    start = 0
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^\|\s*`([a-z0-9_]+)`\s*\|", line)
        if match:
            start = start or number
            rows.append(match.group(1))
        elif rows and not line.startswith("|"):
            break
    return start, rows


def _stt_adapters() -> tuple[str, ...]:
    from app.config import Settings

    annotation = Settings.model_fields["stt_adapter"].annotation
    return tuple(str(v) for v in typing.get_args(annotation))


def _runtime_skills() -> tuple[str, ...]:
    from app.orchestration.skills import RUNTIME_SKILLS

    return tuple(s.id for s in RUNTIME_SKILLS)


def check_contracts(root: Path) -> list[Issue]:
    """Enumerations a document repeats from code match the code (one direction or both, per contract)."""
    issues: list[Issue] = []

    def doc(rel: str) -> str | None:
        path = root / rel
        if not path.is_file():
            issues.append(Issue("contracts", rel, 1, "document is missing"))
            return None
        return _read(path)

    def vocab(rel: str, text: str, name: str, expected: Iterable[str], keep: Callable[[str], bool]) -> None:
        found = _vocab_line(text, name)
        if found is None:
            issues.append(Issue("contracts", rel, 1, f"no `- \\`{name}\\`:` vocabulary line"))
            return
        number, values = found
        problem = _diff(f"`{name}` list", [v for v in values if keep(v)], expected)
        if problem:
            issues.append(Issue("contracts", rel, number, problem))

    schema = doc("docs/DOCUMENT_SCHEMA.md")
    if schema is not None:
        vocab("docs/DOCUMENT_SCHEMA.md", schema, "type", (t.value for t in DocType), lambda v: True)
        vocab("docs/DOCUMENT_SCHEMA.md", schema, "status", (s.value for s in DocStatus), lambda v: True)
        vocab(
            "docs/DOCUMENT_SCHEMA.md",
            schema,
            "importance",
            IMPORTANCE_LEVELS,
            lambda v: bool(re.match(r"t\d", v)),
        )

    actuality = doc("docs/DOCUMENT_ACTUALITY.md")
    if actuality is not None:
        number, values = _first_table_codes(actuality)
        problem = _diff("actuality values (first table)", values, ACTUALITY_STATUSES)
        if problem:
            issues.append(Issue("contracts", "docs/DOCUMENT_ACTUALITY.md", number or 1, problem))

    governance = doc("docs/DOCUMENTATION_GOVERNANCE.md")
    if governance is not None:
        rel = "docs/DOCUMENTATION_GOVERNANCE.md"
        vocab(rel, governance, "type", DOC_TYPES, lambda v: True)
        vocab(rel, governance, "status", DOC_STATUSES, lambda v: True)
        vocab(rel, governance, "components", COMPONENTS, lambda v: True)

    if (root / "docs/SPEECH_TO_TEXT.md").is_file():
        text = _read(root / "docs/SPEECH_TO_TEXT.md")
        missing = [a for a in _stt_adapters() if f"`{a}`" not in text and a not in text]
        if missing:
            issues.append(
                Issue("contracts", "docs/SPEECH_TO_TEXT.md", 1, f"STT adapters not described: {missing}")
            )

    if (root / "docs/M13_AI_ASSISTANT.md").is_file():
        text = _read(root / "docs/M13_AI_ASSISTANT.md")
        missing = [s for s in _runtime_skills() if s not in text]
        if missing:
            issues.append(
                Issue("contracts", "docs/M13_AI_ASSISTANT.md", 1, f"M13 skills not described: {missing}")
            )

    templates = sorted(
        m.group(1)
        for p in (root / "backend/app/document_templates").glob("*.md")
        if (m := re.search(r"^template_id:\s*(\S+)", _read(p), re.MULTILINE))
    )
    if templates:
        described = "".join(
            _read(root / rel)
            for rel in ("docs/DOCUMENT_TEMPLATES.md", "docs/TEMPLATE_HUB.md")
            if (root / rel).is_file()
        )
        missing = [t for t in templates if f"`{t}`" not in described and t not in described]
        if missing:
            issues.append(
                Issue("contracts", "docs/DOCUMENT_TEMPLATES.md", 1, f"templates not described: {missing}")
            )

    cycle = {f"t{n}": days for n, days in enumerate(DEFAULT_DAYS.values(), 1)}
    expected_cycle = [cycle[f"t{n}"] for n in range(1, 5)]
    for path in [*_project_docs(root), *[p for p in _markdown_files(root) if p.parent.name != "docs"]]:
        for number, line in _prose_lines(_read(path)):
            for match in _REVIEW_CYCLE_RE.finditer(line):
                if [int(g) for g in match.groups()] != expected_cycle:
                    shown = ", ".join(f"T{n} {d}" for n, d in enumerate(expected_cycle, 1))
                    issues.append(
                        Issue(
                            "contracts", _rel(root, path), number, f"review cycle differs from code ({shown})"
                        )
                    )
    return issues


def run_checks(root: Path = ROOT) -> list[Issue]:
    checks = (
        check_frontmatter,
        check_links,
        check_index,
        check_reports_index,
        check_make_targets,
        check_skills,
        check_flags,
        check_contracts,
    )
    return [issue for check in checks for issue in check(root)]


# --- which documents a change should make you review -------------------------------------------------------------

PATH_COMPONENTS: tuple[tuple[str, str], ...] = (
    (r"actuality|freshness|importance|quality_review|impact|decision|tables?\b|skh_table", "governance"),
    (r"entity_graph|entity_decl|relationship_discovery|/discovery|graph", "graph"),
    (r"onboarding|/import", "onboarding"),
    (r"backend/app/work/|work_skills|api/work\.py|frontend/src/.*(project|task|gantt|board|work)", "work"),
    (r"tracker", "tracker-sync"),
    (
        r"orchestration|assistant|evidence_gate|query_rewrite|conversation|attachment|services/skills",
        "assistant",
    ),
    (r"search|retrieval|domain/text\.py|search_dictionary", "search"),
    (r"template|authoring|proposal|ai_workflows|document_edit|drafts|metadata|links|wikilink", "authoring"),
    (
        r"adapters/(gitlab|confluence|corporate)|publication|publisher|integrations|readiness|preflight",
        "integrations",
    ),
    (r"adapters/ai|claude_worker", "ai-providers"),
    (r"stt|speech|dictation|microphone", "speech"),
    (r"authz|middleware|security", "security"),
    (r"^deploy/|docker-compose|dockerfile", "deploy"),
    (r"^frontend/src/", "ui"),
    (r"^(agents|claude)\.md$|^\.claude/", "agents"),
    (r"evaluation|_eval|fixtures/eval", "evaluation"),
    (
        r"adapters/knowledge|domain/schema|domain/models|services/knowledge|tools/kb_|fixtures/knowledge",
        "knowledge",
    ),
)
PATH_CONTRACTS: tuple[tuple[str, str], ...] = (
    (r"^backend/app/api/", "docs/API_CONTRACTS.md"),
    (r"^backend/app/domain/(models|schema|importance|actuality|entities?)\.py$", "docs/DOCUMENT_SCHEMA.md"),
    (r"^backend/app/config\.py$|^\.env\.example$|^Makefile$", "docs/DEVELOPMENT.md"),
    (r"^backend/app/assistant_instructions/", "docs/ASSISTANT_INSTRUCTIONS.md"),
    (r"^backend/app/document_templates/", "docs/DOCUMENT_TEMPLATES.md"),
    (r"^backend/app/orchestration/", "docs/M13_AI_ASSISTANT.md"),
    (r"^frontend/src/(pages|components)/", "docs/USER_GUIDE.md"),
    (r"^backend/app/authz\.py$|^backend/app/middleware\.py$", "docs/SECURITY.md"),
)


def docs_for_changes(root: Path, changed: list[str]) -> Impact:
    # documents, reports and the PR template are what gets reviewed, not what selects the review
    code = [path for path in changed if not path.startswith(("docs/", "reports/", ".github/"))]
    components = sorted(
        {comp for path in code for pattern, comp in PATH_COMPONENTS if re.search(pattern, path.lower())}
    )
    documents = []
    for path in _project_docs(root):
        header, _ = split_front_matter(_read(path))
        if (
            header
            and header.get("status") in MAINTAINED
            and set(_list(header.get("components"))) & set(components)
        ):
            documents.append(_rel(root, path))
    contracts = sorted({doc for path in code for pattern, doc in PATH_CONTRACTS if re.search(pattern, path)})
    agent_files = [root / "AGENTS.md", root / "CLAUDE.md", *sorted((root / ".claude").glob("**/*.md"))]
    names = {Path(p).name for p in changed if "." in Path(p).name}
    agent_instructions = [
        _rel(root, f)
        for f in agent_files
        if f.is_file() and any(re.search(rf"\b{re.escape(n)}\b", _read(f)) for n in names)
    ]
    return Impact(components, documents, contracts, agent_instructions)


_REV_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./~^@{}-]*$")


def _changed_since(root: Path, rev: str) -> list[str]:
    if not _REV_RE.match(rev):
        raise ValueError(f"not a plain git revision name: {rev!r}")

    def git(*args: str) -> list[str]:
        # fixed `git` argv, no shell; the only variable part is the validated revision name above
        out = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607 - git from PATH, as every developer command in the Makefile
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return [line for line in out.splitlines() if line]

    return sorted(set(git("diff", "--name-only", f"{rev}...HEAD")) | set(git("diff", "--name-only", "HEAD")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--changed-since", metavar="REV", help="list documents to review for changes since REV"
    )
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()
    if args.changed_since:
        changed = _changed_since(root, args.changed_since)
        impact = docs_for_changes(root, changed)
        print(f"Changed files: {len(changed)}")
        print(f"Components: {', '.join(impact.components) or '—'}")
        print("Documents to review (current/proposed of these components):")
        print("\n".join(f"- {d}" for d in impact.documents) or "- —")
        print("Contracts to check:")
        print("\n".join(f"- {d}" for d in impact.contracts) or "- —")
        print("Agent instructions that name a changed file:")
        print("\n".join(f"- {d}" for d in impact.agent_instructions) or "- —")
        return 0
    issues = run_checks(root)
    for issue in issues:
        print(issue)
    print(f"docs-check: {len(issues)} issue(s)", file=sys.stderr)
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
