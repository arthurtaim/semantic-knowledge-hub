"""Deterministic analysis of a staged batch (M8): per file the existing single-file import preview (YAML validation,
title, template, tags, related documents with evidence), then batch-level duplicates, conflicts, UPDATE detection
and relation candidates. Works without any model; a model only enriches later (`OnboardingService.suggest`)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, cast

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.markdown import render_html
from app.domain.models import UserContext
from app.domain.onboarding import (
    CandidateLink,
    Diagnostic,
    DuplicateRef,
    Evidence,
    ExistingDocRef,
    FieldSuggestion,
    ParseStatus,
)
from app.domain.proposals import MAX_PROPOSED_CHARS
from app.domain.safety import find_personal_identifiers, find_secrets
from app.domain.schema import FrontmatterError, load_frontmatter, parse_document, split_frontmatter
from app.domain.templates import suggest_document_id
from app.domain.wikilinks import extract_wikilinks
from app.errors import ApiError
from app.services.authoring import BLANK_ID_PREFIX
from app.services.metadata import ImportPreviewRequest, MetadataService
from app.services.onboarding.ingest import IncomingFile
from app.services.onboarding.parsing import Parsed, parse_file
from app.services.onboarding.workers import AnalysisTimeout, WorkerPool, check
from app.services.proposals import compute_diff
from app.services.retrieval import ID_CANDIDATE_RE, id_candidates

PREVIEW_CHARS = 20_000
DIFF_LINES = 400
SNIPPET = 160
_ORIGIN = {"existing": "frontmatter", "parsed": "parser", "suggested": "heuristic", "system": "system"}
_REFUSED_STATUS = {"nested_archive": "unsupported"}
# codes of the single-file preview that keep their own name (a secret is not «invalid YAML»): DEF-06
_KEPT_CODES = ("secret_detected", "personal_data_detected")

logger = logging.getLogger("skh.onboarding")


@dataclass
class ItemAnalysis:
    item_id: str
    path: str
    size: int
    checksum: str
    parsed: Parsed
    content: str | None = None
    analysis: dict[str, Any] = field(default_factory=dict)
    decisions: dict[str, Any] = field(default_factory=dict)


def _hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _snippet(text: str) -> str:
    return " ".join(text.split())[:SNIPPET]


def _diag(severity: str, code: str, message: str, fld: str | None = None) -> dict[str, Any]:
    return Diagnostic(severity=severity, code=code, message=message, field=fld).model_dump()


# Markup the preview neutralises (raw HTML is escaped, unsafe link schemes dropped) but a reviewer must know about:
# it stays in the text of the draft (DEF-14). Detection only — the stored text is never changed by it.
# Linear in the text (PRE-02, RA4-01): the WHOLE staged text is scanned and `re` holds the GIL, so no expression here
# may backtrack over a run — each detector answers exactly what its former single expression answered.
_LINK_OR_ATTRIBUTE = r"(?:\]\(\s*+<?|\b(?:href|src|action|formaction|xlink:href)\s*=\s*+[\"']?|<)"
# `\s*+` (possessive): the run before an optional `<` / quote is never split two ways — the only matches it gives up
# could not reach a scheme anyway (a scheme never starts with `<` or a quote).


def _found(pattern: re.Pattern[str]) -> Callable[[str], bool]:
    return lambda text: pattern.search(text) is not None


def _inside_one_tag(opener: re.Pattern[str], rest: re.Pattern[str]) -> Callable[[str], bool]:
    """`opener[^>]*?rest` / `opener[^>]*rest`, searched in linear time. As one expression it rescanned to the next `>`
    — or to the end of the text — from EVERY opener (quadratic on many `<a` without `>`). Neither part contains `>`,
    so a match lies inside one `>`-free segment, and the first opener of a segment reaches every `rest` a later one
    reaches."""

    def found(text: str) -> bool:
        for segment in text.split(">"):
            start = opener.search(segment)
            if start is not None and rest.search(segment, start.end()) is not None:
                return True
        return False

    return found


_RISKY: tuple[tuple[str, Callable[[str], bool]], ...] = (
    ("теги <script>", _found(re.compile(r"<\s*script\b", re.IGNORECASE))),
    ("теги <style>", _found(re.compile(r"<\s*style\b", re.IGNORECASE))),
    (
        "встроенные фреймы и объекты (<iframe>, <object>, <embed>)",
        _found(re.compile(r"<\s*(?:iframe|frame|frameset|object|embed|applet)\b", re.IGNORECASE)),
    ),
    ("формы (<form>)", _found(re.compile(r"<\s*form\b", re.IGNORECASE))),
    (
        "атрибуты-обработчики событий (onerror=, onclick=…)",
        _inside_one_tag(
            re.compile(r"<[a-z]", re.IGNORECASE), re.compile(r"[\s/\"']on[a-z]+\s*=", re.IGNORECASE)
        ),
    ),
    (
        "ссылки javascript: / vbscript:",
        _found(re.compile(_LINK_OR_ATTRIBUTE + r"\s*(?:javascript|vbscript)\s*:", re.IGNORECASE)),
    ),
    (
        "ссылки data:text/html",
        _found(re.compile(_LINK_OR_ATTRIBUTE + r"\s*data\s*:\s*text/html", re.IGNORECASE)),
    ),
    (
        "<meta http-equiv> (перенаправление)",
        _inside_one_tag(re.compile(r"<\s*meta\b", re.IGNORECASE), re.compile(r"http-equiv", re.IGNORECASE)),
    ),
)


def risky_markup(text: str) -> list[str]:
    """What risky markup the WHOLE staged text carries (not only the preview window), in reviewer words."""
    return [label for label, found in _RISKY if found(text)]


def sensitive_kinds(text: str) -> list[str]:
    """Kinds of likely secrets / personal identifiers in a staged text (never the values)."""
    return [*find_secrets(text), *find_personal_identifiers(text)]


class _PinnedKnowledge:
    """The knowledge service with ONE reader's snapshot, fetched on the event loop: a worker thread never refreshes
    the repository or syncs the index; it only reads that snapshot (and the thread-safe search index)."""

    def __init__(self, inner: Any, snapshot: KnowledgeSnapshot) -> None:
        self._inner = inner
        self._snapshot = snapshot

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        return self._snapshot

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _PinnedAuthoring:
    """The authoring service whose ID suggestion is computed from ids taken on the event loop (no I/O off it)."""

    def __init__(self, inner: Any, taken: set[str]) -> None:
        self._inner = inner
        self._taken = taken

    async def allocate_id(self, user: UserContext, template: Any) -> str:
        prefix = template.id_prefix if template is not None else BLANK_ID_PREFIX
        return suggest_document_id(prefix, self._taken)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@dataclass(frozen=True)
class Analyzer:
    """One upload's analysis context: the single-file import preview pinned to the reader's snapshot (so it can run
    in a worker thread) and the bounded worker pool with its per-file deadline (DEF-07)."""

    metadata: MetadataService
    pool: WorkerPool

    @classmethod
    def pinned(
        cls, metadata: MetadataService, snapshot: KnowledgeSnapshot, taken: set[str], pool: WorkerPool
    ) -> Analyzer:
        clone = MetadataService(
            cast(Any, _PinnedKnowledge(metadata._knowledge, snapshot)),
            cast(Any, _PinnedAuthoring(metadata._authoring, taken)),
            metadata._repository,
        )
        return cls(clone, pool)


def run_coroutine[T](coro: Coroutine[Any, Any, T]) -> T:
    """Drives a coroutine whose awaits are already-resolved values (the pinned snapshot) to its result in THIS
    thread. A real suspension (I/O) off the event loop is a bug: refused loudly, never run on a second loop."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return cast(T, stop.value)
    coro.close()
    raise RuntimeError("onboarding analysis awaited real I/O in a worker thread")


def _refused_row(incoming: IncomingFile, ordinal: int, code: str, message: str) -> ItemAnalysis:
    data = incoming.data or b""
    checksum = hashlib.sha256(data).hexdigest()
    parsed = Parsed("none", "application/octet-stream", "invalid")
    item = ItemAnalysis(
        _hex(f"{ordinal}:{incoming.path}:{checksum}")[:16], incoming.path, len(data), checksum, parsed
    )
    item.analysis = _empty(incoming.path, [_diag("error", code, message)])
    item.decisions = {"excluded": True}
    return item


async def analyze_file(
    user: UserContext, incoming: IncomingFile, ordinal: int, analyzer: Analyzer, limits: Any
) -> ItemAnalysis:
    """One file → one row. Any failure of THIS file is a refused row of the batch, never a failed upload (DEF-02);
    so is a file whose analysis runs past the deadline (DEF-07). A busy server (`onboarding_busy`) fails the upload:
    it is not about this file."""
    try:
        return await _analyze_file(user, incoming, ordinal, analyzer, limits)
    except ApiError as exc:
        if exc.code == "onboarding_busy":
            raise
        return _failed(incoming, ordinal, exc)
    except AnalysisTimeout:
        logger.warning("onboarding analysis timeout path_chars=%d", len(incoming.path))
        return _refused_row(
            incoming,
            ordinal,
            "analysis_timeout",
            f"Разбор файла занял больше {analyzer.pool.file_seconds:g} с: файл исключён, остальные файлы пакета не "
            "затронуты. Упростите или разделите файл.",
        )
    except Exception as exc:  # a per-file boundary: the other files of the upload stay
        return _failed(incoming, ordinal, exc)


def _failed(incoming: IncomingFile, ordinal: int, exc: Exception) -> ItemAnalysis:
    logger.warning(
        "onboarding analysis failed path_chars=%d error=%s", len(incoming.path), type(exc).__name__
    )
    return _refused_row(
        incoming,
        ordinal,
        "analysis_failed",
        "Файл не удалось разобрать: он исключён, остальные файлы пакета не затронуты.",
    )


async def _analyze_file(
    user: UserContext, incoming: IncomingFile, ordinal: int, analyzer: Analyzer, limits: Any
) -> ItemAnalysis:
    """The whole per-file analysis in a worker thread, under the per-file deadline (DEF-07)."""
    return await analyzer.pool.run(
        lambda abandoned: _analyze_sync(user, incoming, ordinal, analyzer.metadata, limits, abandoned),
        analyzer.pool.file_seconds,
    )


def _analyze_sync(
    user: UserContext,
    incoming: IncomingFile,
    ordinal: int,
    metadata: MetadataService,
    limits: Any,
    abandoned: threading.Event,
) -> ItemAnalysis:
    data = incoming.data or b""
    checksum = hashlib.sha256(data).hexdigest()
    item_id = _hex(f"{ordinal}:{incoming.path}:{checksum}")[:16]
    if incoming.data is None:
        status = _REFUSED_STATUS.get(incoming.refused or "", "invalid")
        parsed = Parsed("none", "application/octet-stream", status)  # type: ignore[arg-type]
        item = ItemAnalysis(item_id, incoming.path, 0, "", parsed)
        item.analysis = _empty(
            incoming.path, [_diag("error", incoming.refused or "refused", incoming.refused_message or "")]
        )
        item.decisions = {"excluded": True}
        return item
    parsed = parse_file(incoming.path, data, limits)
    check(abandoned)
    item = ItemAnalysis(item_id, incoming.path, len(data), checksum, parsed)
    diagnostics = [d.model_dump() for d in parsed.diagnostics]
    if parsed.status != "parsed":
        item.analysis = _empty(incoming.path, diagnostics)
        item.decisions = {"excluded": True}
        return item
    text = parsed.text
    if len(text) > MAX_PROPOSED_CHARS:
        item.parsed.status = "invalid"
        diagnostics.append(
            _diag("error", "document_too_large", "Документ слишком большой для одного черновика.")
        )
        item.analysis = _empty(incoming.path, diagnostics)
        item.decisions = {"excluded": True}
        return item
    filename = incoming.path.rsplit("/", 1)[-1]  # ≤ MAX_PATH_CHARS = ImportPreviewRequest.filename (DEF-02)
    try:
        preview = run_coroutine(
            metadata.import_preview(user, ImportPreviewRequest(content=text, filename=filename))
        )
    except ApiError as exc:
        item.parsed.status = "invalid"
        diagnostics.append(_diag("error", exc.code, exc.message))
        item.analysis = _empty(incoming.path, diagnostics)
        item.decisions = {"excluded": True}
        return item
    check(abandoned)
    item.content = text
    preview_html = preview.preview_html
    if (
        len(preview.body) > PREVIEW_CHARS
    ):  # staged once: the preview is a window, the draft gets the whole text
        snapshot = run_coroutine(metadata._knowledge.snapshot(user))
        preview_html = render_html(
            preview.body[:PREVIEW_CHARS],
            metadata._knowledge.wikilink_resolver(snapshot),
            structured_tables=metadata._knowledge.structured_tables,
        )
        diagnostics.append(
            _diag(
                "info",
                "preview_truncated",
                f"Предпросмотр показывает первые {PREVIEW_CHARS:,} символов (из {len(preview.body):,}); в черновик "
                "попадёт весь текст.".replace(",", " "),
            )
        )
    for issue in preview.issues:
        if issue.code == "document_id_taken":
            continue  # an existing document: handled as UPDATE below, not an error
        if issue.code in _KEPT_CODES:
            continue  # said once below, for files with and without YAML alike
        code = (
            "invalid_yaml"
            if preview.state == "invalid_metadata" and issue.severity == "error"
            else issue.code
        )
        diagnostics.append(_diag(issue.severity, code, issue.message, issue.field))
    risky = risky_markup(text)
    if risky:  # DEF-14: neutralised in the preview, named to the reviewer (it stays in the draft's text)
        diagnostics.append(
            _diag(
                "warning",
                "risky_markup",
                f"В файле опасная разметка: {', '.join(risky)}. В предпросмотре она обезврежена (показана как текст "
                "или удалена), но останется в тексте черновика — проверьте файл перед импортом.",
            )
        )
    # DEF-06: the file NAME is checked too — it would reach a model prompt and become a draft title
    sensitive = sorted({*sensitive_kinds(text), *sensitive_kinds(incoming.path)})
    if sensitive:  # never sent to a model, never a draft (a draft goes to GitLab)
        diagnostics.append(
            _diag(
                "error",
                "secret_detected"
                if find_secrets(text) or find_secrets(incoming.path)
                else "personal_data_detected",
                f"В имени или тексте файла вероятные секреты или персональные данные ({', '.join(sensitive)}): он не "
                "отправляется модели и не импортируется. Удалите их и загрузите файл заново.",
            )
        )
    yaml_errors = [
        i
        for i in preview.issues
        if i.severity == "error" and i.code not in (*_KEPT_CODES, "document_id_taken")
    ]
    if preview.state == "invalid_metadata" and yaml_errors:
        diagnostics.append(
            _diag(
                "warning",
                "yaml_repair",
                "YAML файла некорректен: черновик будет создан из полей ниже (проверьте их), исходный YAML не "
                "сохранится.",
            )
        )
    fields: list[dict[str, Any]] = []
    for mf in preview.fields:
        origin = _ORIGIN.get(mf.origin, "heuristic")
        evidence = [Evidence(file=incoming.path, snippet=mf.note).model_dump()] if mf.note else []
        evidence += [
            Evidence(
                file=incoming.path,
                snippet=str(e),
                document_id=str(e) if ID_CANDIDATE_RE.fullmatch(str(e)) else None,
            ).model_dump()
            for e in mf.evidence
        ]
        fields.append(
            FieldSuggestion(
                field="template_id" if mf.field == "template" else mf.field,
                value=mf.value,
                origin=origin,
                evidence=[Evidence(**e) for e in evidence],
                needs_review=origin not in ("frontmatter", "system"),
                note=mf.note,
            ).model_dump()
        )
    for name in preview.missing:
        fields.append(
            FieldSuggestion(
                field=name, value=None, origin="heuristic", needs_review=True, note="не определено — укажите"
            ).model_dump()
        )
    meta = (
        dict(parse_document(text).metadata)
        if preview.has_frontmatter and preview.state != "invalid_metadata"
        else {}
    )
    has_valid_yaml = bool(meta) and preview.keeps_original_metadata
    template_id = next((f["value"] for f in fields if f["field"] == "template_id"), None)
    template_doc_type = None
    if template_id:
        tpl = metadata._authoring.registry.get(str(template_id))
        template_doc_type = tpl.doc_type.value if tpl is not None else None
    item.analysis = {
        "document_id": str(meta["id"]) if meta.get("id") else None,
        "declared_id": None if meta or not preview.has_frontmatter else _declared_id(text),
        "title": preview.title,
        "template_id": template_id,
        "doc_type": str(meta.get("type") or template_doc_type or "") or None,
        "operation": "create",
        "existing_doc": None,
        "fields": fields,
        "links": [],
        "diagnostics": diagnostics,
        "duplicates": [],
        "preview_html": preview_html,
        "body": preview.body,
        "body_preview": preview.body[:PREVIEW_CHARS],
        "has_frontmatter": preview.has_frontmatter,
        "has_valid_yaml": has_valid_yaml,
        "yaml_related_ids": [str(x) for x in (meta.get("related_ids") or [])] if has_valid_yaml else [],
        "content_hash": _hex(text),
        "diff": None,
        "diff_stats": None,
        "ai": {"state": "none"},
        "sensitive": sensitive,
        "risky_markup": risky,
    }
    item.decisions = {"excluded": True} if sensitive else {}
    return item


def _empty(path: str, diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "document_id": None,
        "title": path.rsplit("/", 1)[-1],
        "template_id": None,
        "doc_type": None,
        "operation": "skip",
        "existing_doc": None,
        "fields": [],
        "links": [],
        "diagnostics": diagnostics,
        "duplicates": [],
        "preview_html": "",
        "body": "",
        "body_preview": "",
        "has_frontmatter": False,
        "has_valid_yaml": False,
        "yaml_related_ids": [],
        "content_hash": "",
        "diff": None,
        "diff_stats": None,
        "ai": {"state": "none"},
    }


# failures a retry may fix (a busy server, an unexpected error, a parser installed later, an extractor hiccup): only
# for these the uploaded bytes are kept in staging (bounded by the quota, dropped with the batch) — DEF-15. A file
# refused at upload (unsafe path, nested archive, …) or deterministically invalid (binary, encoding) never is.
RETRYABLE_CODES = frozenset({"analysis_timeout", "analysis_failed", "parser_unavailable", "parse_failed"})


def failure_codes(analysis: dict[str, Any]) -> list[str]:
    return [str(d["code"]) for d in analysis.get("diagnostics") or [] if d.get("severity") == "error"]


def retryable(item: ItemAnalysis) -> bool:
    return item.parsed.status in ("invalid", "unsupported") and bool(
        RETRYABLE_CODES & set(failure_codes(item.analysis))
    )


def restore_item(row: Any) -> ItemAnalysis:
    """A stored row as it stood BEFORE the batch-level resolution (for re-resolving a re-parsed file against the
    rest of its batch): duplicates / conflicts / UPDATE are recomputed, the stored row itself is never written."""
    a = json.loads(row["analysis_json"])
    a["body"] = body_of(a, row["content"])
    a.update(duplicates=[], operation="create", existing_doc=None, diff=None, diff_stats=None)
    stored: ParseStatus = row["parse_status"]
    status: ParseStatus = "parsed" if stored in ("parsed", "duplicate", "conflict") else stored
    parsed = Parsed(row["parser"], row["media_type"], status)
    return ItemAnalysis(row["id"], row["path"], row["size"], row["checksum"], parsed, row["content"], a)


def stored_analysis(item: ItemAnalysis) -> dict[str, Any]:
    """What staging keeps of an analysis (DEF-08): the text lives once, in `content`. The body is not stored again —
    only where it starts in `content` (`body_start`) — and its preview window is cut from `content` when read."""
    a = {k: v for k, v in item.analysis.items() if k not in ("body", "body_preview")}
    body = str(item.analysis.get("body") or "")
    if body.strip():
        start = _body_start(item.content or "", body)
        if start is None:
            a["body"] = body  # not a suffix of the staged text (never expected): kept as it was
        else:
            a["body_start"] = start
    return a


def _body_start(content: str, body: str) -> int | None:
    stripped = body.strip("\n")
    start = len(content.rstrip("\n")) - len(stripped)
    return start if start >= 0 and content[start:].strip("\n") == stripped else None


def body_of(analysis: dict[str, Any], content: str | None) -> str:
    """The Markdown body of a staged file: stored (older rows) or cut from the staged text; "" once it is dropped."""
    if "body" in analysis:
        return str(analysis["body"] or "")
    start = analysis.get("body_start")
    if content is None or not isinstance(start, int):
        return ""
    return content[start:].strip("\n") + "\n"


def _declared_id(text: str) -> str | None:
    """The `id` a file's frontmatter names even when the YAML as a whole is unusable (to warn, never to act on)."""
    try:
        raw = load_frontmatter(split_frontmatter(text)[0]).get("id")
    except FrontmatterError:
        return None
    return str(raw) if raw and ID_CANDIDATE_RE.fullmatch(str(raw)) else None


def body_key(body: str) -> str:
    """The same text regardless of line wrapping and blank lines: a body identical to a draft or a document."""
    return _hex(" ".join(body.split()))


def resolve_batch(
    items: list[ItemAnalysis],
    snapshot: KnowledgeSnapshot,
    open_create_ids: set[str],
    open_draft_bodies: dict[str, str] | None = None,
) -> None:
    """Batch-level: UPDATE of existing documents, duplicates and conflicts, relation candidates (in place).

    `open_draft_bodies`: body key → document id of this author's OPEN create drafts. A file without a usable YAML id
    whose body is one of them — or the body of a document of the reader's snapshot — is a duplicate (DEF-09): an
    import of the same archive again never creates a second identical draft. IDs compare case-insensitively, as
    drafts and the knowledge base do (DEF-37)."""
    by_hash: dict[str, ItemAnalysis] = {}
    by_id: dict[str, list[ItemAnalysis]] = {}
    titles = {d.title.casefold(): d.id for d in snapshot.documents.values()}
    open_ids = {i.lower() for i in open_create_ids}
    drafts = open_draft_bodies or {}
    documents: dict[str, str] | None = None  # body key → document id, computed once when needed
    for item in items:
        if item.parsed.status != "parsed":
            continue
        a = item.analysis
        if item.checksum in by_hash:  # exact duplicate of an earlier file of this batch
            first = by_hash[item.checksum]
            item.parsed.status = "duplicate"
            a["operation"] = "skip"
            a["duplicates"].append(
                DuplicateRef(
                    kind="exact_hash", item_id=first.item_id, message=f"Точная копия «{first.path}»."
                ).model_dump()
            )
            item.decisions = {"excluded": True}
            continue
        by_hash[item.checksum] = item
        doc_id = a["document_id"]
        if not doc_id and str(a.get("body") or "").strip():
            key = body_key(str(a["body"]))
            if documents is None:
                documents = {body_key(d.body): d.id for d in snapshot.documents.values() if d.body.strip()}
            ref = None
            if key in drafts:
                ref = DuplicateRef(
                    kind="open_draft",
                    document_id=drafts[key],
                    message=f"Этот текст уже импортирован: открыт черновик {drafts[key]}. Второй черновик не "
                    "создаётся — правьте открытый черновик.",
                )
            elif key in documents:
                ref = DuplicateRef(
                    kind="existing_content",
                    document_id=documents[key],
                    message=f"Такой же текст уже есть в базе: {documents[key]}. Второй документ не создаётся.",
                )
            if ref is not None:
                item.parsed.status = "duplicate"
                a["operation"] = "skip"
                a["duplicates"].append(ref.model_dump())
                item.decisions = {"excluded": True}
                continue
        declared = a.get("declared_id")
        if not doc_id and declared and snapshot.get(declared) is not None:
            a["diagnostics"].append(
                _diag(
                    "warning",
                    "declared_id_not_used",
                    f"В файле указан ID {declared} существующего документа, но YAML некорректен: будет создан НОВЫЙ "
                    f"документ. Чтобы предложить изменение {declared}, исправьте YAML и загрузите файл снова.",
                    "id",
                )
            )
        if doc_id:
            existing = snapshot.get(doc_id)
            if existing is not None:
                a["existing_doc"] = ExistingDocRef(
                    document_id=existing.id,
                    title=existing.title,
                    revision=existing.revision,
                    status=existing.status.value,
                ).model_dump()
                if existing.raw.strip() == (item.content or "").strip():
                    item.parsed.status = "duplicate"
                    a["operation"] = "skip"
                    a["duplicates"].append(
                        DuplicateRef(
                            kind="existing_content",
                            document_id=existing.id,
                            message=f"Совпадает с текущей версией {existing.id}: изменений нет.",
                        ).model_dump()
                    )
                    item.decisions = {"excluded": True}
                    continue
                a["operation"] = "update"
                diff = compute_diff(existing.raw, item.content or "", existing.path)
                a["diff"] = [
                    ln.model_dump() if hasattr(ln, "model_dump") else ln for ln in diff.lines[:DIFF_LINES]
                ]
                a["diff_stats"] = {"additions": diff.additions, "deletions": diff.deletions}
                a["diagnostics"].append(
                    _diag(
                        "warning",
                        "existing_document",
                        f"{existing.id} уже есть в базе ({existing.status.value}): файл станет ПРЕДЛОЖЕНИЕМ ИЗМЕНЕНИЯ "
                        "через обычное ревью, документ не заменяется.",
                        "id",
                    )
                )
            elif doc_id.lower() in open_ids:
                item.parsed.status = "conflict"
                a["duplicates"].append(
                    DuplicateRef(
                        kind="open_draft",
                        document_id=doc_id,
                        message=f"Черновик нового документа {doc_id} уже открыт.",
                    ).model_dump()
                )
            by_id.setdefault(doc_id.lower(), []).append(item)
        title_hit = titles.get(str(a["title"]).casefold())
        if title_hit and title_hit != doc_id:
            a["duplicates"].append(
                DuplicateRef(
                    kind="similar_title",
                    document_id=title_hit,
                    message=f"Такое же название у {title_hit} (проверьте, не дубль ли).",
                ).model_dump()
            )
    for group in by_id.values():
        if len(group) < 2:
            continue
        for index, item in enumerate(group):
            others = [g for g in group if g is not item]
            doc_id, other_id = item.analysis["document_id"], others[0].analysis["document_id"]
            case = " (отличается только регистром)" if doc_id != other_id else ""
            item.parsed.status = "conflict"
            item.analysis["duplicates"].append(
                DuplicateRef(
                    kind="same_id",
                    item_id=others[0].item_id,
                    message=f"ID {doc_id} есть и в «{others[0].path}»{case}: создать можно только один файл с "
                    "этим ID.",
                ).model_dump()
            )
            if index > 0:
                item.decisions = {"excluded": True}
    batch_ids = {i.analysis["document_id"]: i.item_id for i in items if i.analysis.get("document_id")}
    for item in items:
        if item.parsed.status in ("invalid", "unsupported"):
            continue
        item.analysis["links"] = _links(item, snapshot, batch_ids)


def _links(
    item: ItemAnalysis, snapshot: KnowledgeSnapshot, batch_ids: dict[str, str]
) -> list[dict[str, Any]]:
    a = item.analysis
    own = a.get("document_id")
    body = a.get("body") or ""
    found: dict[str, dict[str, Any]] = {}

    def add(kind: str, target: str, line: int | None, snippet: str, selected: bool = False) -> None:
        if target == own or target in found:
            return
        doc = snapshot.get(target)
        state, title, in_batch = "missing", None, None
        if doc is not None:
            state, title = "resolved", doc.title
        elif target in batch_ids:
            state, in_batch = "in_batch", batch_ids[target]
        found[target] = CandidateLink(
            link_id=_hex(f"{item.item_id}:{kind}:{target}")[:12],
            link_kind=kind,
            target_document_id=target,
            target_title=title,
            target_item_id=in_batch,
            resolve_state=state,
            evidence=Evidence(file=item.path, line=line, snippet=_snippet(snippet)),
            selected_by_user=selected and state in ("resolved", "in_batch"),
        ).model_dump()

    for target in a.get("yaml_related_ids") or []:
        add("related_id", target, None, "related_ids в YAML файла", selected=True)
    for link in extract_wikilinks(body):
        if link.id_like:
            add("wikilink", link.target, link.line, link.excerpt)
            continue
        matches = [d for d in snapshot.documents.values() if d.title.casefold() == link.target.casefold()]
        key = f"title:{link.target}"
        if key in found:
            continue
        found[key] = CandidateLink(
            link_id=_hex(f"{item.item_id}:wikilink:{link.target}")[:12],
            link_kind="wikilink",
            target_document_id=matches[0].id if len(matches) == 1 else link.target,
            target_title=matches[0].title if len(matches) == 1 else None,
            resolve_state="resolved" if len(matches) == 1 else ("ambiguous" if matches else "missing"),
            evidence=Evidence(file=item.path, line=link.line, snippet=_snippet(link.excerpt)),
        ).model_dump()
    for lineno, line in enumerate(body.split("\n"), start=1):
        for target in id_candidates(line):
            if snapshot.get(target) is not None or target in batch_ids:
                add("mention", target, lineno, line)
    for f in a.get("fields") or []:
        if f["field"] != "related_ids" or f["origin"] == "frontmatter":
            continue
        values = f["value"] if isinstance(f["value"], list) else []
        for target in values:
            add("similar", str(target), None, f.get("note") or "похожий утверждённый документ")
    return list(found.values())
