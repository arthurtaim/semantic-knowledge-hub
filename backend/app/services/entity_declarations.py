"""A structured change of a document's entity declarations (M9 preview / proposal, M10 promotion).

Only the `entities:` and `entity_relations:` blocks of the frontmatter are rewritten — every other key and the body stay
byte-for-byte, so the reviewer's diff shows exactly the declarations added or removed. The result is validated by the
same `parse_document` the knowledge base uses, and its graph impact is computed by projecting the reader's snapshot with
the changed document — nothing is written here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import assemble_snapshot, build_record
from app.domain.entities import normalize_label
from app.domain.models import DocumentRecord, LoadIssue, ValidationIssue
from app.domain.schema import load_frontmatter, parse_document, split_frontmatter
from app.services.entity_graph import EntityGraph, EntityRelation, GraphDiagnostic, build_entity_graph

_BLOCKS = ("entities", "entity_relations")
_TOP_KEY_RE = re.compile(r"^[A-Za-z_][\w-]*\s*:")
_ENTITY_ORDER = ("key", "kind", "name", "aliases", "scope", "description")
_RELATION_ORDER = ("subject", "predicate", "object", "quote")


class _IndentedDumper(yaml.SafeDumper):
    """Lists indented under their key (`entities:\\n  - key: …`), like the hand-written documents."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)


@dataclass
class DeclarationChange:
    add_entities: list[dict[str, Any]] = field(default_factory=list)
    add_relations: list[dict[str, Any]] = field(default_factory=list)
    remove_relations: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ChangeImpact:
    new_entities: list[str]
    new_relations: list[EntityRelation]
    removed_relations: list[EntityRelation]
    diagnostics: list[GraphDiagnostic]
    after: EntityGraph


def _clean(item: dict[str, Any], order: tuple[str, ...]) -> dict[str, Any]:
    return {k: item[k] for k in order if item.get(k) not in (None, "", [], ())}


def _triple(item: Any) -> tuple[str, str, str] | None:
    if not isinstance(item, dict):
        return None
    return (
        normalize_label(str(item.get("subject", ""))),
        str(item.get("predicate", "")),
        normalize_label(str(item.get("object", ""))),
    )


def _replace_blocks(yaml_text: str, blocks: dict[str, list[dict[str, Any]]]) -> str:
    kept: list[str] = []
    skipping = False
    for line in yaml_text.split("\n"):
        if _TOP_KEY_RE.match(line):
            skipping = line.split(":", 1)[0].strip() in _BLOCKS
        if not skipping:
            kept.append(line)
    text = "\n".join(kept).rstrip("\n")
    for name in _BLOCKS:
        if blocks.get(name):
            dumped = yaml.dump(
                {name: blocks[name]},
                Dumper=_IndentedDumper,
                allow_unicode=True,
                sort_keys=False,
                default_flow_style=None,
                width=1000,
            )
            text += "\n" + dumped.rstrip("\n")
    return text + "\n"


def apply_declarations(raw: str, change: DeclarationChange) -> str:
    """The document with the change applied to its `entities` / `entity_relations` (everything else unchanged).
    Adding an entity whose key is already declared, or a relation already declared, is a no-op."""
    yaml_text, _ = split_frontmatter(raw)
    meta = load_frontmatter(yaml_text)
    entities = [e for e in (meta.get("entities") or []) if isinstance(e, dict)]
    keys = {str(e.get("key")) for e in entities}
    for item in change.add_entities:
        if str(item.get("key")) not in keys:
            entities.append(_clean(item, _ENTITY_ORDER))
            keys.add(str(item.get("key")))
    remove = {_triple(r) for r in change.remove_relations}
    relations = [r for r in (meta.get("entity_relations") or []) if _triple(r) not in remove]
    existing = {_triple(r) for r in relations}
    for item in change.add_relations:
        if _triple(item) not in existing:
            relations.append(_clean(item, _RELATION_ORDER))
            existing.add(_triple(item))
    lines = raw.replace("\r\n", "\n").split("\n")
    closing = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    rest = "\n".join(lines[closing + 1 :])
    return (
        "---\n"
        + _replace_blocks(yaml_text, {"entities": entities, "entity_relations": relations})
        + "---\n"
        + rest
    )


def validate(raw: str) -> list[ValidationIssue]:
    return list(parse_document(raw).errors)


def changed_record(doc: DocumentRecord, raw: str) -> DocumentRecord | None:
    issues: list[LoadIssue] = []
    return build_record(
        raw.encode("utf-8"),
        path=doc.path,
        source=doc.source,
        source_uri_for=doc.source_uri.replace(doc.id, "{id}"),
        revision="preview",
        updated_at=doc.updated_at,
        is_demo=doc.is_demo,
        issues=issues,
    )


def impact(
    snapshot: KnowledgeSnapshot, before: EntityGraph, doc: DocumentRecord, raw: str
) -> ChangeImpact | None:
    """What the entity graph of this reader would become if the change were approved, merged and synced."""
    record = changed_record(doc, raw)
    if record is None:
        return None
    others = [d for d in snapshot.documents.values() if d.id != doc.id]
    after = build_entity_graph(
        assemble_snapshot([*others, record], snapshot.version + "+preview", []), before.generation
    )
    old = {(r.subject_id, r.predicate, r.object_id) for r in before.relations}
    new = {(r.subject_id, r.predicate, r.object_id) for r in after.relations}
    return ChangeImpact(
        new_entities=sorted(set(after.entities) - set(before.entities)),
        new_relations=[r for r in after.relations if (r.subject_id, r.predicate, r.object_id) not in old],
        removed_relations=[
            r for r in before.relations if (r.subject_id, r.predicate, r.object_id) not in new
        ],
        diagnostics=[d for d in after.diagnostics if d.document_id == doc.id],
        after=after,
    )
