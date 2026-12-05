"""Knowledge document format: Markdown with YAML frontmatter (see docs/DOCUMENT_SCHEMA.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode, Node

from app.domain.entities import (
    ENTITY_KEY_RE,
    MAX_ALIAS_CHARS,
    MAX_DESCRIPTION_CHARS,
    MAX_ENTITIES,
    MAX_ENTITY_ALIASES,
    MAX_ENTITY_RELATIONS,
    MAX_NAME_CHARS,
    MAX_QUOTE_CHARS,
    MAX_REF_CHARS,
    EntityKind,
    EntityPredicate,
    locate_quote,
    normalize_label,
    predicate_allows,
)
from app.domain.importance import IMPORTANCE_KEY, INVALID_IMPORTANCE_MESSAGE, parse_importance
from app.domain.markdown import ParsedMarkdown, parse_markdown
from app.domain.models import DocStatus, DocType, RelationType, ValidationIssue
from app.domain.safety import find_personal_identifiers, find_secrets
from app.domain.structured_table import STRUCTURED_TABLE_INVALID

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
OWNER_RE = re.compile(r"^[^\s\x00-\x1f][^\x00-\x1f]{0,99}$")
MAX_FRONTMATTER_BYTES = 16 * 1024
# Real frontmatter nests a few levels (entities → relations → fields). A hard limit keeps a hostile block from
# reaching Python's recursion limit inside the YAML composer (PRE-01).
MAX_FRONTMATTER_DEPTH = 32
MIN_BODY_CHARS = 20

REQUIRED_FIELDS = ("id", "title", "type", "status", "owner", "tags")
OPTIONAL_FIELDS = (
    "reviewed_at",
    "updated_at",
    "related_ids",
    "relations",
    "aliases",
    "version",
    "synthetic",
    "template",
    "template_version",
    "source_refs",
    "summary",
    "confluence_page_id",
    "entities",
    "entity_relations",
    IMPORTANCE_KEY,
)
# Errors that do not keep a document out of the knowledge snapshot: the value is treated as undefined and the error is
# reported as a load issue and on the document. In authoring, proposals and import they still block like any error.
# A broken ```skh-table block (M12-G4) keeps an approved document readable: the page shows an explicit notice instead of
# the table, the snapshot lists a load issue, and a draft with it cannot go to review.
LOAD_TOLERATED_ERRORS = frozenset({"invalid_importance", STRUCTURED_TABLE_INVALID})
VERSION_RE = re.compile(r"^\d{1,4}(?:\.\d{1,4}){0,2}$")
TEMPLATE_REF_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
MAX_RELATION_TARGETS = 50
MAX_ALIASES = 20
# `references` is reserved for plain related_ids; typed relations use the other types.
DECLARABLE_RELATIONS = tuple(r.value for r in RelationType if r is not RelationType.references)
UNASSIGNED_OWNERS = {"unassigned", "none", "tbd", "-", "нет"}


def is_valid_document_id(value: str) -> bool:
    return bool(ID_RE.fullmatch(value)) and ".." not in value


_YAML_TAG_PREFIX = "tag:yaml.org,2002:"


class _StrictSafeLoader(yaml.SafeLoader):
    """SafeLoader that rejects YAML aliases (billion-laughs), explicit tags (`!!bool`, `!!int`, `!foo`), duplicate mapping
    keys and deep nesting. Frontmatter is plain YAML: an explicit tag asks a constructor to build a value from text the
    resolver did not choose, and several of them fail with KeyError / IndexError / AttributeError / TypeError instead of
    a YAML error (PRE-01, re-audit NEW-2)."""

    _depth = 0

    def compose_node(self, parent: Node | None, index: Any) -> Node | None:
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()  # type: ignore[no-untyped-call]
            raise yaml.composer.ComposerError(
                None, None, "YAML aliases/anchors are not allowed", event.start_mark
            )
        if (tag := getattr(self.peek_event(), "tag", None)) is not None:  # type: ignore[no-untyped-call]
            event = self.peek_event()  # type: ignore[no-untyped-call]
            shown = "!!" + tag[len(_YAML_TAG_PREFIX) :] if tag.startswith(_YAML_TAG_PREFIX) else tag
            raise yaml.composer.ComposerError(
                None, None, f"explicit YAML tags are not allowed ({shown[:40]})", event.start_mark
            )
        if self._depth >= MAX_FRONTMATTER_DEPTH:
            event = self.peek_event()  # type: ignore[no-untyped-call]
            raise yaml.composer.ComposerError(
                None, None, f"YAML nesting deeper than {MAX_FRONTMATTER_DEPTH} levels", event.start_mark
            )
        self._depth += 1
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ConstructorError(
                    None, None, f"duplicate key {key!r} in frontmatter", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


class FrontmatterError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def split_frontmatter(text: str) -> tuple[str, str]:
    """Return (yaml_text, markdown_body). Raises FrontmatterError if the block is missing."""
    normalized = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        raise FrontmatterError("frontmatter_missing", "Документ должен начинаться с YAML-блока '---'.")
    end = normalized.find("\n---", 4)
    while end != -1:
        after = normalized[end + 4 : end + 5]
        if after in ("", "\n"):
            break
        end = normalized.find("\n---", end + 4)
    if end == -1:
        raise FrontmatterError("frontmatter_unterminated", "YAML-блок не закрыт строкой '---'.")
    yaml_text = normalized[4:end]
    body = normalized[end + 4 :].lstrip("\n")
    if len(yaml_text.encode("utf-8")) > MAX_FRONTMATTER_BYTES:
        raise FrontmatterError("frontmatter_too_large", "YAML-блок слишком большой.")
    return yaml_text, body


def load_frontmatter(yaml_text: str) -> dict[str, Any]:
    """Parse a frontmatter block. Every content problem is a FrontmatterError, never another exception (PRE-01):
    a single bad file must stay a load issue of that file, not a 500 for the catalog or a failed start."""
    try:
        data = yaml.load(yaml_text, Loader=_StrictSafeLoader)  # noqa: S506 - strict SafeLoader subclass
    except yaml.YAMLError as exc:
        problem = getattr(exc, "problem", None) or "синтаксическая ошибка"
        mark = getattr(exc, "problem_mark", None)
        where = f" (строка {mark.line + 1})" if mark is not None else ""
        raise FrontmatterError("frontmatter_invalid_yaml", f"Некорректный YAML: {problem}{where}.") from exc
    except (ValueError, OverflowError, KeyError, IndexError, AttributeError, TypeError) as exc:
        # The YAML resolver turns `2026-02-30` / `2026-13-01` into a date and the constructor fails with ValueError.
        # The other types are defence in depth: explicit tags, whose constructors raise them, are refused above.
        raise FrontmatterError(
            "frontmatter_invalid_yaml",
            "Некорректный YAML: значение не может быть прочитано (например, несуществующая дата).",
        ) from exc
    except RecursionError as exc:  # defence in depth; the depth limit above normally stops earlier
        raise FrontmatterError(
            "frontmatter_invalid_yaml",
            f"Некорректный YAML: вложенность больше {MAX_FRONTMATTER_DEPTH} уровней.",
        ) from exc
    if not isinstance(data, dict):
        raise FrontmatterError("frontmatter_not_mapping", "YAML-блок должен быть словарём полей.")
    if _has_lone_surrogate(data):
        # A double-quoted YAML escape (`"\\ud800"`) builds a string that is not valid Unicode: it cannot be stored,
        # indexed or returned as UTF-8 (the FTS insert failed with UnicodeEncodeError at start-up — re-audit NEW-2).
        raise FrontmatterError(
            "frontmatter_invalid_yaml",
            "Некорректный YAML: значение содержит недопустимый символ Unicode (одиночный суррогат, например \\ud800).",
        )
    return data


_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def _has_lone_surrogate(value: Any) -> bool:
    """True when any string key or value of the loaded frontmatter holds a UTF-16 surrogate code point. The depth is
    bounded by MAX_FRONTMATTER_DEPTH and the size by MAX_FRONTMATTER_BYTES, so the walk is small."""
    if isinstance(value, str):
        return _SURROGATE_RE.search(value) is not None
    if isinstance(value, dict):
        return any(_has_lone_surrogate(k) or _has_lone_surrogate(v) for k, v in value.items())
    if isinstance(value, list | tuple | set):
        return any(_has_lone_surrogate(v) for v in value)
    return False


@dataclass
class ParsedDocument:
    """Result of parsing; `errors` make the document invalid, `warnings` are advisory."""

    metadata: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    markdown: ParsedMarkdown | None = None
    issues: list[ValidationIssue] = field(default_factory=list)
    extra_metadata: dict[str, str] = field(default_factory=dict)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def is_valid(self) -> bool:
        return not self.errors

    @property
    def fatal_errors(self) -> list[ValidationIssue]:
        """Errors that keep the document out of the knowledge snapshot (all but `LOAD_TOLERATED_ERRORS`)."""
        return [i for i in self.errors if i.code not in LOAD_TOLERATED_ERRORS]

    @property
    def document_id(self) -> str | None:
        value = self.metadata.get("id")
        return value if isinstance(value, str) else None


def _err(code: str, message: str, field_name: str | None = None) -> ValidationIssue:
    return ValidationIssue(severity="error", code=code, message=message, field=field_name)


def _warn(code: str, message: str, field_name: str | None = None) -> ValidationIssue:
    return ValidationIssue(severity="warning", code=code, message=message, field=field_name)


def _string_list(value: Any, field_name: str, issues: list[ValidationIssue]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str | int | float) for v in value):
        issues.append(_err("invalid_list", f"Поле `{field_name}` должно быть списком строк.", field_name))
        return []
    items = [str(v).strip() for v in value]
    if any(not v for v in items):
        issues.append(_err("empty_list_item", f"Поле `{field_name}` содержит пустые значения.", field_name))
    return [v for v in items if v]


def _parse_relations(value: Any, issues: list[ValidationIssue]) -> list[tuple[str, str]]:
    """`relations: {depends_on: [ID, …], maps_to: [ID]}` → [(type, target)] in declaration order."""
    if value is None:
        return []
    if not isinstance(value, dict):
        issues.append(
            _err(
                "invalid_relations",
                "Поле `relations` должно быть словарём «тип связи: [ID, …]».",
                "relations",
            )
        )
        return []
    result: list[tuple[str, str]] = []
    total = 0
    for rel_type, targets in value.items():
        name = str(rel_type)
        if name not in DECLARABLE_RELATIONS:
            issues.append(
                _err(
                    "unknown_relation_type",
                    f"Неизвестный тип связи `{name}`. Допустимо: {', '.join(DECLARABLE_RELATIONS)}.",
                    "relations",
                )
            )
            continue
        items = _string_list(targets if isinstance(targets, list) else [targets], f"relations.{name}", issues)
        for target in items:
            if not is_valid_document_id(target):
                issues.append(
                    _err(
                        "invalid_relation_target",
                        f"Некорректный ID `{target}` в `relations.{name}`.",
                        "relations",
                    )
                )
                continue
            if (name, target) not in result:
                result.append((name, target))
        total += len(items)
    if total > MAX_RELATION_TARGETS:
        issues.append(_err("too_many_relations", "В `relations` не более 50 ссылок.", "relations"))
        return result[:MAX_RELATION_TARGETS]
    return result


def _date_value(value: Any) -> date | None:
    """A YAML date / datetime or an ISO `YYYY-MM-DD` string as a date; None for anything else. A datetime with an
    offset is the UTC calendar day of that moment — the day the freshness policy counts (DEF-M12-010)."""
    if isinstance(value, datetime):
        return (value.astimezone(UTC) if value.tzinfo is not None else value).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _parse_date(value: Any, issues: list[ValidationIssue]) -> date | None:
    if value is None or value == "":
        return None
    parsed = _date_value(value)
    if parsed is None:
        issues.append(
            _err("invalid_date", "Поле `reviewed_at` должно быть датой YYYY-MM-DD или null.", "reviewed_at")
        )
    return parsed


_ENTITY_FIELDS = {"key", "kind", "name", "aliases", "scope", "description"}
_RELATION_FIELDS = {"subject", "predicate", "object", "quote"}


def _parse_entities(value: Any, issues: list[ValidationIssue]) -> list[dict[str, Any]]:
    """`entities: [{key, kind, name, aliases?, scope?, description?}]` (M9 ontology, docs/ENTITY_GRAPH.md)."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        issues.append(
            _err("invalid_entities", "Поле `entities` — список сущностей {key, kind, name}.", "entities")
        )
        return []
    if len(value) > MAX_ENTITIES:
        issues.append(
            _err("too_many_entities", f"В `entities` не более {MAX_ENTITIES} сущностей.", "entities")
        )
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        where = f"entities[{index}]"
        extra = {str(k) for k in item} - _ENTITY_FIELDS
        if extra:
            issues.append(_err("invalid_entity", f"{where}: неизвестные поля {sorted(extra)}.", "entities"))
            continue
        key, kind, name = item.get("key"), item.get("kind"), item.get("name")
        if not isinstance(key, str) or not ENTITY_KEY_RE.fullmatch(key):
            issues.append(
                _err(
                    "invalid_entity_key",
                    f"{where}: `key` — заглавные латинские буквы, цифры, «-», «_», «.».",
                    "entities",
                )
            )
            continue
        if kind not in {k.value for k in EntityKind}:
            issues.append(
                _err("unknown_entity_kind", f"{where}: неизвестный вид сущности `{kind}`.", "entities")
            )
            continue
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME_CHARS:
            issues.append(
                _err(
                    "invalid_entity_name",
                    f"{where}: нужно название до {MAX_NAME_CHARS} символов.",
                    "entities",
                )
            )
            continue
        if key in seen:
            issues.append(_err("duplicate_entity", f"Сущность `{key}` объявлена дважды.", "entities"))
            continue
        seen.add(key)
        aliases = _string_list(item.get("aliases"), f"{where}.aliases", issues)
        if len(aliases) > MAX_ENTITY_ALIASES or any(len(a) > MAX_ALIAS_CHARS for a in aliases):
            issues.append(
                _err(
                    "invalid_entity_aliases",
                    f"{where}: не более {MAX_ENTITY_ALIASES} псевдонимов.",
                    "entities",
                )
            )
            continue
        scope = item.get("scope")
        if scope is not None and (not isinstance(scope, str) or not ENTITY_KEY_RE.fullmatch(scope)):
            issues.append(_err("invalid_entity_scope", f"{where}: `scope` — ключ сущности.", "entities"))
            continue
        description = item.get("description")
        if description is not None and (
            not isinstance(description, str) or len(description) > MAX_DESCRIPTION_CHARS
        ):
            issues.append(
                _err(
                    "invalid_entity_description",
                    f"{where}: описание до {MAX_DESCRIPTION_CHARS} символов.",
                    "entities",
                )
            )
            continue
        out.append(
            {
                "key": key,
                "kind": kind,
                "name": name.strip(),
                "aliases": list(dict.fromkeys(aliases)),
                "scope": scope,
                "description": description.strip() if isinstance(description, str) else None,
                "index": index,
            }
        )
    return out


def _parse_entity_relations(
    value: Any, entities: list[dict[str, Any]], body: str, issues: list[ValidationIssue]
) -> list[dict[str, Any]]:
    """`entity_relations: [{subject, predicate, object, quote?}]`. A quote must be an excerpt of the body; when both
    endpoints are declared in this document their kinds must fit the predicate (cross-document checks happen when
    the entity graph is projected)."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        issues.append(
            _err(
                "invalid_entity_relations",
                "Поле `entity_relations` — список {subject, predicate, object, quote}.",
                "entity_relations",
            )
        )
        return []
    if len(value) > MAX_ENTITY_RELATIONS:
        issues.append(
            _err(
                "too_many_entity_relations",
                f"Не более {MAX_ENTITY_RELATIONS} связей сущностей.",
                "entity_relations",
            )
        )
        return []
    local: dict[str, dict[str, Any]] = {}
    for entity in entities:
        for label in (entity["key"], entity["name"], *entity["aliases"]):
            local.setdefault(normalize_label(label), entity)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for index, item in enumerate(value):
        where = f"entity_relations[{index}]"
        extra = {str(k) for k in item} - _RELATION_FIELDS
        if extra:
            issues.append(
                _err(
                    "invalid_entity_relation",
                    f"{where}: неизвестные поля {sorted(extra)}.",
                    "entity_relations",
                )
            )
            continue
        subject, predicate, obj, quote = (
            item.get("subject"),
            item.get("predicate"),
            item.get("object"),
            item.get("quote"),
        )
        if not all(isinstance(v, str) and v.strip() and len(v) <= MAX_REF_CHARS for v in (subject, obj)):
            issues.append(
                _err("invalid_entity_relation", f"{where}: нужны `subject` и `object`.", "entity_relations")
            )
            continue
        assert isinstance(subject, str) and isinstance(obj, str)
        if predicate not in {p.value for p in EntityPredicate}:
            issues.append(
                _err(
                    "unknown_predicate", f"{where}: неизвестный тип связи `{predicate}`.", "entity_relations"
                )
            )
            continue
        if normalize_label(subject) == normalize_label(obj) or (
            local.get(normalize_label(subject)) is not None
            and local.get(normalize_label(subject)) is local.get(normalize_label(obj))
        ):
            issues.append(
                _err(
                    "self_entity_relation",
                    f"{where}: сущность не может быть связана сама с собой.",
                    "entity_relations",
                )
            )
            continue
        if quote is not None and (
            not isinstance(quote, str) or len(quote) > MAX_QUOTE_CHARS or locate_quote(quote, body) is None
        ):
            issues.append(
                _err(
                    "entity_quote_not_found",
                    f"{where}: цитаты нет в тексте документа — связь без опоры.",
                    "entity_relations",
                )
            )
            continue
        subject_entity, object_entity = local.get(normalize_label(subject)), local.get(normalize_label(obj))
        if (
            subject_entity is not None
            and object_entity is not None
            and not predicate_allows(
                EntityPredicate(predicate),
                EntityKind(subject_entity["kind"]),
                EntityKind(object_entity["kind"]),
            )
        ):
            issues.append(
                _err(
                    "domain_range_violation",
                    f"{where}: связь `{predicate}` недопустима между «{subject_entity['kind']}» и «{object_entity['kind']}».",
                    "entity_relations",
                )
            )
            continue
        triple = (normalize_label(subject), str(predicate), normalize_label(obj))
        if triple in seen:
            issues.append(
                _err("duplicate_entity_relation", f"{where}: такая связь уже объявлена.", "entity_relations")
            )
            continue
        seen.add(triple)
        out.append(
            {
                "subject": subject.strip(),
                "predicate": predicate,
                "object": obj.strip(),
                "quote": quote.strip() if isinstance(quote, str) else None,
                "index": index,
            }
        )
    return out


def parse_document(text: str, *, expected_id: str | None = None) -> ParsedDocument:
    """Parse and validate a knowledge document. Never raises for content problems."""
    result = ParsedDocument()
    try:
        yaml_text, body = split_frontmatter(text)
        raw_meta = load_frontmatter(yaml_text)
    except FrontmatterError as exc:
        result.issues.append(_err(exc.code, exc.message))
        return result

    issues = result.issues
    meta: dict[str, Any] = {}

    for name in REQUIRED_FIELDS:
        if name not in raw_meta or raw_meta[name] in (None, "", []):
            if name == "tags" and raw_meta.get("tags") == []:
                continue
            issues.append(_err("missing_field", f"Отсутствует обязательное поле `{name}`.", name))

    doc_id = raw_meta.get("id")
    if doc_id is not None:
        if not isinstance(doc_id, str) or not is_valid_document_id(doc_id):
            issues.append(
                _err(
                    "invalid_id",
                    "Поле `id` должно содержать латиницу, цифры, '-', '_' или '.' (до 128 символов).",
                    "id",
                )
            )
        else:
            meta["id"] = doc_id
            if expected_id is not None and doc_id.lower() != expected_id.lower():
                issues.append(
                    _err("id_changed", f"Нельзя менять `id` документа (ожидается {expected_id}).", "id")
                )

    title = raw_meta.get("title")
    if title is not None:
        if not isinstance(title, str) or not title.strip() or len(title) > 300:
            issues.append(
                _err("invalid_title", "Поле `title` должно быть непустой строкой до 300 символов.", "title")
            )
        else:
            meta["title"] = title.strip()

    for name, enum_cls in (("type", DocType), ("status", DocStatus)):
        value = raw_meta.get(name)
        if value is None:
            continue
        allowed = ", ".join(e.value for e in enum_cls)
        if not isinstance(value, str) or value not in enum_cls._value2member_map_:
            issues.append(_err(f"invalid_{name}", f"Поле `{name}` должно быть одним из: {allowed}.", name))
        else:
            meta[name] = enum_cls(value)

    owner = raw_meta.get("owner")
    if owner is not None:
        if not isinstance(owner, str) or not OWNER_RE.fullmatch(owner.strip()):
            issues.append(
                _err(
                    "invalid_owner", "Поле `owner` должно быть идентификатором команды/пользователя.", "owner"
                )
            )
        else:
            meta["owner"] = owner.strip()

    if "tags" in raw_meta:
        meta["tags"] = list(
            dict.fromkeys(t.lower() for t in _string_list(raw_meta.get("tags"), "tags", issues))
        )
    related = _string_list(raw_meta.get("related_ids"), "related_ids", issues)
    bad_related = [r for r in related if not is_valid_document_id(r)]
    if bad_related:
        issues.append(
            _err("invalid_related_id", "Некорректные идентификаторы в `related_ids`.", "related_ids")
        )
    meta["related_ids"] = [r for r in related if is_valid_document_id(r)]
    meta["relations"] = _parse_relations(raw_meta.get("relations"), issues)
    if meta.get("id") and any(t.lower() == str(meta["id"]).lower() for _, t in meta["relations"]):
        issues.append(
            _err("self_relation", "Документ не может ссылаться сам на себя в `relations`.", "relations")
        )
    meta["entities"] = _parse_entities(raw_meta.get("entities"), issues)
    meta["entity_relations"] = _parse_entity_relations(
        raw_meta.get("entity_relations"), meta["entities"], body, issues
    )
    aliases = _string_list(raw_meta.get("aliases"), "aliases", issues)
    if len(aliases) > MAX_ALIASES or any(len(a) > 120 for a in aliases):
        issues.append(_err("invalid_aliases", "Не более 20 псевдонимов длиной до 120 символов.", "aliases"))
    meta["aliases"] = aliases[:MAX_ALIASES]
    version = raw_meta.get("version")
    if version is not None:
        text_version = str(version).strip()
        if isinstance(version, bool) or not VERSION_RE.fullmatch(text_version):
            issues.append(
                _err("invalid_version", "Поле `version` должно быть вида 1, 1.2 или 1.2.3.", "version")
            )
        else:
            meta["version"] = text_version
    synthetic = raw_meta.get("synthetic")
    if synthetic is not None and not isinstance(synthetic, bool):
        issues.append(_err("invalid_synthetic", "Поле `synthetic` должно быть true или false.", "synthetic"))
    meta["synthetic"] = synthetic is True
    template_ref = raw_meta.get("template")
    if template_ref is not None:
        if not isinstance(template_ref, str) or not TEMPLATE_REF_RE.fullmatch(template_ref):
            issues.append(
                _err("invalid_template_ref", "Поле `template` — идентификатор шаблона.", "template")
            )
        else:
            meta["template"] = template_ref
    template_version = raw_meta.get("template_version")
    if template_version is not None:
        if (
            isinstance(template_version, bool)
            or not isinstance(template_version, int)
            or template_version < 1
        ):
            issues.append(
                _err(
                    "invalid_template_version",
                    "Поле `template_version` — целое число ≥ 1.",
                    "template_version",
                )
            )
        else:
            meta["template_version"] = template_version
    meta["source_refs"] = _string_list(raw_meta.get("source_refs"), "source_refs", issues)
    meta["reviewed_at"] = _parse_date(raw_meta.get("reviewed_at"), issues)
    # `updated_at`: the date the author last changed the document (shown as «Обновлён» in the catalog). Optional;
    # a value that is not a date is a warning, kept as extra metadata — it never rejects a document that loaded
    # before the field was known, and the date is never taken from the file or the index instead.
    updated_raw = raw_meta.get("updated_at")
    meta["updated_at"] = _date_value(updated_raw)
    if updated_raw not in (None, "") and meta["updated_at"] is None:
        result.extra_metadata["updated_at"] = str(updated_raw)[:200]
        issues.append(
            _warn(
                "invalid_updated_at",
                "Поле `updated_at` должно быть датой YYYY-MM-DD — дата обновления не показана.",
                "updated_at",
            )
        )

    # `importance` (docs/DOCUMENT_SCHEMA.md): a person's level t1…t4; absent is «Не определён», never a default.
    importance, invalid_importance = parse_importance(raw_meta.get(IMPORTANCE_KEY))
    meta[IMPORTANCE_KEY] = importance
    if invalid_importance:
        issues.append(_err("invalid_importance", INVALID_IMPORTANCE_MESSAGE, IMPORTANCE_KEY))

    summary = raw_meta.get("summary")
    if summary is not None:
        if not isinstance(summary, str):
            issues.append(_err("invalid_summary", "Поле `summary` должно быть строкой.", "summary"))
        else:
            meta["summary"] = summary.strip()[:1000] or None

    for key, value in raw_meta.items():
        key_str = str(key)
        if key_str in REQUIRED_FIELDS or key_str in OPTIONAL_FIELDS:
            if key_str == "confluence_page_id" and value is not None:
                result.extra_metadata[key_str] = str(value)[:200]
            continue
        result.extra_metadata[key_str] = str(value)[:200]
        issues.append(
            _warn(
                "unknown_field",
                f"Неизвестное поле `{key_str}` сохранено как дополнительные метаданные.",
                key_str,
            )
        )

    if len(body.strip()) < MIN_BODY_CHARS:
        issues.append(_err("empty_body", "Тело документа пустое или слишком короткое."))
    if not re.search(r"^#{1,6}\s+\S", body, flags=re.MULTILINE):
        issues.append(_warn("no_heading", "В документе нет ни одного заголовка Markdown."))
    if re.search(r"<\s*(script|iframe|object|embed|style)\b", body, flags=re.IGNORECASE) or re.search(
        r"\]\(\s*(javascript|data|vbscript):", body, flags=re.IGNORECASE
    ):
        issues.append(_warn("unsafe_markup", "Небезопасная разметка будет экранирована при отображении."))

    secrets = find_secrets(text)
    if secrets:
        issues.append(
            _err("secret_detected", f"Обнаружены вероятные секреты ({', '.join(secrets)}). Удалите их.")
        )
    pii = find_personal_identifiers(text)
    if pii:
        issues.append(
            _err("personal_data_detected", f"Обнаружены вероятные персональные данные ({', '.join(pii)}).")
        )

    if meta.get("status") == DocStatus.approved:
        if meta.get("reviewed_at") is None:
            issues.append(
                _warn("approved_without_review", "Утверждённый документ без даты проверки `reviewed_at`.")
            )
        if str(meta.get("owner", "")).lower() in UNASSIGNED_OWNERS:
            issues.append(
                _warn("approved_without_owner", "Утверждённый документ без назначенного владельца.")
            )

    result.metadata = meta
    result.body = body
    result.markdown = parse_markdown(body, title_fallback=str(meta.get("title", "")))
    for ordinal, problem in result.markdown.table_problems:
        issues.append(_err(STRUCTURED_TABLE_INVALID, f"Таблица skh-table № {ordinal}: {problem}", "body"))
    return result
