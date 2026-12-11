"""Semantic import: the batch as a PROPOSED knowledge structure, computed at read time from the verified profiles
(docs/KNOWLEDGE_ONBOARDING.md «Семантический импорт»).

Nothing here is stored as knowledge, written to the index or to a graph. From the per-file profiles it derives:

* entity CANDIDATES of the batch — grouped by (kind, normalized name) only; a temporary identity `be:` per group,
  matched against the reader's VERIFIED entity graph (`Registry`, an existing entity keeps its key); never merged by a
  similar name: an alias named by a document or a whole-word prefix is a MERGE SUGGESTION a person accepts or rejects
  (the batch review's verdict is shown as evidence, never applied);
* entity relations in the shape of the M10 hypotheses (`RelationSuggestion`, `method: model`) — direction, domain /
  range and quotes were checked per file; here a denial in another file becomes a conflict that needs a reason, a
  planned / historical / denied relation is never selectable;
* links between documents (the declarable relation types and `references`) — resolved to another file of the batch
  or a document of the reader's snapshot; the second graph, never mixed with the entity one;
* tags normalized across the batch (an existing tag of the base wins, then a merge of the batch review, then the most
  frequent variant), conflicts (denials, contradictions, one name of two kinds, template notes) and the summary.

The same derivation serves the item card, the batch view, the bulk acceptance and the drafts: one source of truth.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.domain.entities import ENTITY_KEY_RE, KIND_LABELS, PREDICATE_LABELS, normalize_label
from app.domain.onboarding import (
    BatchConflict,
    DocRelationSuggestion,
    EntityMerge,
    ItemDecisions,
    ItemProfile,
    ProfileEntity,
    ProfileTag,
    QuoteRef,
    SemanticEntity,
    TagGroup,
)
from app.domain.ru_dates import quote_in_text
from app.services.onboarding.profile import DOC_LINK_TYPES, normalize_tag
from app.services.relationship_discovery.extract import Registry

DOC_RELATION_LABELS = {
    "references": "ссылается на",
    "depends_on": "зависит от",
    "consumes": "получает данные из",
    "produces": "создаёт / наполняет",
    "maps_to": "отображается в",
    "derived_from": "построен на основе",
    "describes": "описывает",
    "constrains": "ограничивает",
    "supersedes": "заменяет",
}
MODEL = "model"
_TRANSLIT = str.maketrans(
    {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
        "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
        "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "",
        "э": "e", "ю": "yu", "я": "ya",
    }
)  # fmt: skip
_STATE_REASONS = {
    "planned": "Связь запланирована — это не текущее состояние: принимать её как факт нельзя.",
    "historical": "Связь относится к прошлому состоянию: принимать её как текущую нельзя.",
}
NEGATIVE_REASON = "Текст отрицает эту связь: отрицание не подтверждает факт."


def _hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


def batch_entity_id(kind: str, name: str) -> str:
    return "be:" + _hash(kind, normalize_label(name))


def proposed_key(name: str, taken: set[str]) -> str:
    """`Atlas Catalog` → `ATLAS-CATALOG` (Russian transliterated), unique among `taken` (casefolded)."""
    base = re.sub(r"[^A-Z0-9]+", "-", name.casefold().translate(_TRANSLIT).upper()).strip("-")[:56].strip("-")
    if not ENTITY_KEY_RE.fullmatch(base or ""):
        base = "ENT-" + _hash(name)[:8].upper()
    key, n = base, 2
    while key.casefold() in taken:
        key, n = f"{base}-{n}", n + 1
    taken.add(key.casefold())
    return key


@dataclass
class Mention:
    item_id: str
    path: str
    name: str
    aliases: list[str]
    quote: str


@dataclass
class Group:
    entity_id: str
    kind: str
    name: str
    mentions: list[Mention] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    status: str = "new"
    existing_id: str | None = None
    candidates: list[str] = field(default_factory=list)
    key: str | None = None

    def labels(self) -> set[str]:
        return {normalize_label(self.name), *(normalize_label(a) for a in self.aliases)}


@dataclass
class ItemSemantics:
    profile: ItemProfile
    relations: list[dict[str, Any]]  # RelationSuggestion-shaped, method `model`
    tags: list[str]  # canonical forms
    effective_type: str | None = None


@dataclass
class BatchSemantics:
    groups: dict[str, Group]  # canonical groups after the accepted merges
    alias_of: dict[str, str]  # every group id → its canonical group id
    merges: list[EntityMerge]
    conflicts: list[BatchConflict]
    tags: list[TagGroup]
    items: dict[str, ItemSemantics]
    item_paths: dict[str, str]

    def entities(self) -> list[SemanticEntity]:
        return [
            SemanticEntity(
                entity_id=g.entity_id,
                key=g.key,
                kind=g.kind,
                kind_label=KIND_LABELS.get(g.kind, g.kind),
                name=g.name,
                aliases=g.aliases,
                status=g.status,
                existing_id=g.existing_id,
                documents=[QuoteRef(item_id=m.item_id, path=m.path, quote=m.quote) for m in g.mentions],
            )
            for g in sorted(self.groups.values(), key=lambda g: (g.kind, g.name.casefold()))
        ]


def profile_of(ai: dict[str, Any]) -> dict[str, Any] | None:
    profile = ai.get("profile")
    return profile if ai.get("state") == "done" and isinstance(profile, dict) else None


def _model_value(ai: dict[str, Any], name: str) -> Any:
    for s in ai.get("suggestions") or []:
        if s.get("field") == name and s.get("origin") == MODEL:
            return s.get("value")
    return None


def _effective(a: dict[str, Any], d: ItemDecisions, ai: dict[str, Any], name: str) -> Any:
    """The person's value, else the file's own YAML, else the model's, else the rules' guess (what the batch view
    counts — never applied)."""
    if name in d.fields:
        return d.fields[name]
    own = a.get("title") if name == "title" else a.get("doc_type")
    if own and (name == "title" or a.get("has_valid_yaml")):
        return own
    return _model_value(ai, name) or own


def build(
    rows: list[Any],
    *,
    registry: Registry,
    snapshot_docs: list[Any],
    vocabulary: set[str],
    review: dict[str, Any],
    merge_decisions: dict[str, str],
    fingerprints: dict[str, str],
    outcomes: dict[str, str] | None = None,
) -> BatchSemantics:
    """`rows`: the batch's items; `fingerprints`: item id → the fingerprint a CURRENT profile has (else stale);
    `review`: the batch review's verdicts (by merge / relation / item ids); `merge_decisions`: merge id → decision."""
    parsed: dict[str, tuple[Any, dict[str, Any], ItemDecisions, dict[str, Any]]] = {}
    paths: dict[str, str] = {}
    for row in rows:
        paths[row["id"]] = row["path"]
        ai = json.loads(row["ai_json"] or "{}")
        a = json.loads(row["analysis_json"] or "{}")
        d = ItemDecisions.model_validate(json.loads(row["decisions_json"] or "{}"))
        parsed[row["id"]] = (row, a, d, ai)
    profiles: dict[str, dict[str, Any]] = {}
    for item_id, (_, _, _, ai) in parsed.items():
        found = profile_of(ai)
        if found is not None:
            profiles[item_id] = found

    # --- entities: grouped by (kind, normalized name), matched against the verified graph -------------------------
    groups: dict[str, Group] = {}
    for item_id, profile in profiles.items():
        for e in profile.get("entities") or []:
            gid = batch_entity_id(e["kind"], e["name"])
            group = groups.setdefault(gid, Group(gid, e["kind"], e["name"]))
            group.mentions.append(
                Mention(
                    item_id, paths[item_id], e["name"], list(e.get("aliases") or []), e.get("quote") or ""
                )
            )
            for alias in e.get("aliases") or []:
                if normalize_label(alias) not in group.labels():
                    group.aliases.append(alias)
    conflicts: list[BatchConflict] = []
    for g in groups.values():
        _match_existing(g, registry, conflicts)

    # --- merge suggestions: an alias named by a document, or a whole-word prefix (never by itself) ---------------
    merges = _merge_candidates(groups, review.get("pairs") or {}, merge_decisions)
    parent = {gid: gid for gid in groups}

    def root(gid: str) -> str:
        while parent[gid] != gid:
            gid = parent[gid]
        return gid

    for m in merges:
        if m.decision != "accepted":
            continue
        a_id, b_id = (root(x) for x in m.entity_ids)
        if a_id == b_id:
            continue
        keep, absorb = _canonical(groups[a_id], groups[b_id], m)
        if keep.existing_id and absorb.existing_id and keep.existing_id != absorb.existing_id:
            continue  # two different entities of the graph: never merged here
        parent[absorb.entity_id] = keep.entity_id
        keep.mentions += absorb.mentions
        for alias in [absorb.name, *absorb.aliases]:
            if normalize_label(alias) not in keep.labels():
                keep.aliases.append(alias)
        if keep.status != "existing" and absorb.status == "existing":
            keep.status, keep.existing_id = "existing", absorb.existing_id
    alias_of = {gid: root(gid) for gid in groups}
    canonical = {gid: g for gid, g in groups.items() if alias_of[gid] == gid}

    # --- keys: an existing entity keeps its key; a new one gets a unique proposed key ----------------------------
    taken = {k for k in registry.keys}
    for g in sorted(canonical.values(), key=lambda g: (g.status != "existing", g.name.casefold())):
        if g.status == "existing" and g.existing_id:
            g.key = g.existing_id.split(":", 2)[2]
        elif g.status == "new":
            g.key = proposed_key(g.name, taken)
    by_name: dict[str, list[Group]] = {}
    for g in canonical.values():
        by_name.setdefault(normalize_label(g.name), []).append(g)
    for same in by_name.values():
        kinds = sorted({g.kind for g in same})
        if len(kinds) > 1:
            where = "; ".join(
                f"{KIND_LABELS.get(g.kind, g.kind)} в {', '.join(sorted({m.path for m in g.mentions}))}"
                for g in same
            )
            conflicts.append(
                BatchConflict(
                    kind="same_name_other_kind",
                    message=f"«{same[0].name}» названо сущностями разных видов ({where}): это разные сущности или "
                    "ошибка вида — решите при проверке, автоматически они не объединяются.",
                    item_ids=sorted({m.item_id for g in same for m in g.mentions}),
                )
            )

    # --- tags across the batch -----------------------------------------------------------------------------------
    tag_groups, canonical_tag = _tags(profiles, vocabulary, review.get("tag_merges") or [])

    # --- relations: negations of other files are conflicts ---------------------------------------------------
    def group_of(kind: str, name: str) -> Group | None:
        gid = batch_entity_id(kind, name)
        return canonical.get(alias_of.get(gid, ""))

    denials: dict[tuple[str, str, str], list[tuple[str, dict[str, Any]]]] = {}
    for item_id, profile in profiles.items():
        for r in profile.get("relations") or []:
            s, o = group_of(r["subject_kind"], r["subject"]), group_of(r["object_kind"], r["object"])
            if r["polarity"] == "negative" and s and o:
                denials.setdefault((s.entity_id, r["predicate"], o.entity_id), []).append((item_id, r))
    relation_verdicts: dict[str, dict[str, Any]] = review.get("relations") or {}
    titles = _titles(parsed, profiles)
    items: dict[str, ItemSemantics] = {}
    for item_id, profile in profiles.items():
        row, a, d, ai = parsed[item_id]
        chosen_rel = set(d.selected_relations or [])
        relations = []
        for r in profile.get("relations") or []:
            s, o = group_of(r["subject_kind"], r["subject"]), group_of(r["object_kind"], r["object"])
            if s is None or o is None:
                continue
            rel = _relation(item_id, r, s, o, denials, paths, relation_verdicts.get(r["rid"]))
            rel["selected_by_user"] = rel["relation_id"] in chosen_rel
            relations.append(rel)
            if rel["conflicts"]:
                conflicts.append(
                    BatchConflict(
                        kind="negation",
                        message=f"«{s.name} {PREDICATE_LABELS.get(r['predicate'], r['predicate'])} {o.name}»: "
                        f"другой файл это отрицает ({', '.join(sorted({c['path'] for c in rel['conflicts']}))}).",
                        item_ids=sorted({item_id, *(c["item_id"] for c in rel["conflicts"])}),
                        relation_ids=[rel["relation_id"]],
                        quotes=[QuoteRef(item_id=item_id, path=paths[item_id], quote=r["quote"])]
                        + [
                            QuoteRef(item_id=c["item_id"], path=c["path"], quote=c["excerpt"])
                            for c in rel["conflicts"]
                        ],
                    )
                )
        chosen_ent = set(d.selected_entities or [])
        entities: dict[str, ProfileEntity] = {}
        for e in profile.get("entities") or []:
            owner = group_of(e["kind"], e["name"])
            if owner is None or owner.entity_id in entities:
                continue
            g = owner
            entities[g.entity_id] = ProfileEntity(
                entity_id=g.entity_id,
                name=e["name"],
                kind=e["kind"],
                kind_label=KIND_LABELS.get(e["kind"], e["kind"]),
                aliases=list(e.get("aliases") or []),
                quote=e.get("quote") or "",
                key=g.key,
                status=g.status,
                existing_id=g.existing_id,
                selectable=g.status == "new" and g.key is not None,
                unresolved_reason=_entity_reason(g),
                selected_by_user=g.entity_id in chosen_ent
                or batch_entity_id(e["kind"], e["name"]) in chosen_ent,
            )
        doc_relations = _doc_relations(item_id, profile, parsed, titles, snapshot_docs, d, outcomes or {})
        doc_relations += _reviewed_links(
            item_id, review.get("doc_links") or [], parsed, doc_relations, d, outcomes
        )
        tags = [
            ProfileTag(
                tag=t["tag"],
                canonical=canonical_tag.get(t["tag"], t["tag"]),
                kind=t.get("kind") or "topic",
                reason=t.get("reason") or "",
                quote=t.get("quote") or "",
                existing=canonical_tag.get(t["tag"], t["tag"]) in vocabulary,
            )
            for t in profile.get("tags") or []
        ]
        items[item_id] = ItemSemantics(
            profile=ItemProfile(
                version=str(profile.get("version") or ""),
                stale=ai.get("fingerprint") != fingerprints.get(item_id),
                temporal=str(profile.get("temporal") or "unknown"),
                temporal_quote=str(profile.get("temporal_quote") or ""),
                tags=tags,
                terms=list(profile.get("terms") or []),
                entities=list(entities.values()),
                doc_relations=doc_relations,
                constraints=list(profile.get("constraints") or []),
                ambiguities=list(profile.get("ambiguities") or []),
                template_note=profile.get("template_note"),
                dropped=dict(profile.get("dropped") or {}),
            ),
            relations=relations,
            tags=list(dict.fromkeys(t.canonical for t in tags)),
            effective_type=_effective(a, d, ai, "type"),
        )
        if profile.get("template_note"):
            conflicts.append(
                BatchConflict(
                    kind="template_mismatch", message=str(profile["template_note"]), item_ids=[item_id]
                )
            )
        if profile.get("temporal") in ("historical", "planned"):
            conflicts.append(
                BatchConflict(
                    kind="planned_or_historical",
                    message=f"«{paths[item_id]}» описывает "
                    + ("прошлое" if profile["temporal"] == "historical" else "планируемое")
                    + " состояние: его связи не принимаются как текущие факты.",
                    item_ids=[item_id],
                    quotes=[
                        QuoteRef(
                            item_id=item_id, path=paths[item_id], quote=profile.get("temporal_quote") or ""
                        )
                    ]
                    if profile.get("temporal_quote")
                    else [],
                )
            )
    for c in review.get("contradictions") or []:
        ids = [i for i in c.get("item_ids") or [] if i in parsed]
        quotes = [
            QuoteRef(item_id=q["item_id"], path=paths.get(q["item_id"], ""), quote=q["quote"])
            for q in c["quotes"]
        ]
        if len(ids) >= 2 and quotes:
            conflicts.append(
                BatchConflict(
                    kind="contradiction",
                    message=f"Документы противоречат друг другу: {c.get('reason') or 'см. цитаты'}",
                    item_ids=ids,
                    quotes=quotes,
                    origin="batch_review",
                )
            )
    return BatchSemantics(
        groups=canonical,
        alias_of=alias_of,
        merges=merges,
        conflicts=conflicts,
        tags=tag_groups,
        items=items,
        item_paths=paths,
    )


# --- entities -------------------------------------------------------------------------------------------------------
def _match_existing(g: Group, registry: Registry, conflicts: list[BatchConflict]) -> None:
    """The reader's VERIFIED entity of the same kind named like the group (its name first, then an alias)."""
    other_kind: set[str] = set()
    for labels in ([g.name], g.aliases):
        hits: set[str] = set()
        for label in labels:
            resolution, found = registry.lookup(label)
            if resolution == "unknown":
                continue
            for eid, kind in found:
                (hits if kind == g.kind else other_kind).add(eid)
        if len(hits) == 1:
            g.status, g.existing_id = "existing", next(iter(hits))
            return
        if len(hits) > 1:
            g.status, g.candidates = "ambiguous", sorted(hits)
            return
    if other_kind:
        conflicts.append(
            BatchConflict(
                kind="same_name_other_kind",
                message=f"«{g.name}» ({KIND_LABELS.get(g.kind, g.kind)}) в графе уже есть как сущность другого "
                f"вида ({', '.join(sorted(other_kind))}): проверьте вид, автоматически они не объединяются.",
                item_ids=sorted({m.item_id for m in g.mentions}),
            )
        )


def _entity_reason(g: Group) -> str | None:
    if g.status == "existing":
        return f"Уже есть в графе ({g.key}): связи сошлются на неё по ключу, объявлять заново не нужно."
    if g.status == "ambiguous":
        return "Название соответствует нескольким сущностям графа — уточните вручную после импорта."
    return None


def _words(label: str) -> list[str]:
    return normalize_label(label).split()


def _merge_candidates(
    groups: dict[str, Group], verdicts: dict[str, dict[str, Any]], decisions: dict[str, str]
) -> list[EntityMerge]:
    """Pairs of the same kind that MAY be one entity: one names the other as its alias in a document, or one name is a
    whole-word prefix of the other («Vega» / «Vega DWH»). Candidates come from an index of labels and first words —
    never every pair of the batch."""
    by_label: dict[tuple[str, str], list[Group]] = {}
    by_first: dict[tuple[str, str], list[Group]] = {}
    for g in groups.values():
        by_label.setdefault((g.kind, normalize_label(g.name)), []).append(g)
        words = _words(g.name)
        if words:
            by_first.setdefault((g.kind, words[0]), []).append(g)
    found: dict[str, EntityMerge] = {}

    def add(a: Group, b: Group, basis: str, evidence: list[QuoteRef]) -> None:
        if a.entity_id == b.entity_id:
            return
        ids = sorted([a.entity_id, b.entity_id])
        merge_id = "em:" + _hash(*ids)
        if merge_id in found and found[merge_id].basis == "alias":
            return
        verdict = verdicts.get(merge_id) or {}
        names = [groups[i].name for i in ids]
        found[merge_id] = EntityMerge(
            merge_id=merge_id,
            entity_ids=ids,
            names=names,
            basis=basis,
            evidence=evidence,
            model_verdict=verdict.get("verdict")
            if verdict.get("verdict") in ("same", "different", "unclear")
            else None,
            model_reason=verdict.get("reason"),
            decision=decisions.get(merge_id, "pending"),
        )

    for g in groups.values():
        for m in g.mentions:
            for alias in m.aliases:
                for other in by_label.get((g.kind, normalize_label(alias)), []):
                    add(g, other, "alias", [QuoteRef(item_id=m.item_id, path=m.path, quote=m.quote)])
        words = _words(g.name)
        if not words:
            continue
        for other in by_first.get((g.kind, words[0]), []):
            ow = _words(other.name)
            short, long_ = (words, ow) if len(words) < len(ow) else (ow, words)
            if len(short) < len(long_) and long_[: len(short)] == short and len("".join(short)) >= 3:
                add(g, other, "similar_name", [])
    return sorted(found.values(), key=lambda m: m.names)


def _canonical(a: Group, b: Group, merge: EntityMerge) -> tuple[Group, Group]:
    """Which name stays: an entity of the graph, else the one whose document names the other as its alias, else the
    longer (more specific) name."""
    if a.existing_id and not b.existing_id:
        return a, b
    if b.existing_id and not a.existing_id:
        return b, a
    if merge.basis == "alias":
        if normalize_label(b.name) in {normalize_label(x) for m in a.mentions for x in m.aliases}:
            return a, b
        if normalize_label(a.name) in {normalize_label(x) for m in b.mentions for x in m.aliases}:
            return b, a
    return (a, b) if len(a.name) >= len(b.name) else (b, a)


# --- relations ------------------------------------------------------------------------------------------------------
def _endpoint(g: Group) -> dict[str, Any]:
    resolution = {"existing": "resolved", "ambiguous": "ambiguous"}.get(g.status, "new")
    return {
        "label": g.name,
        "kind": g.kind,
        "resolution": resolution,
        "entity_id": g.existing_id,
        "candidates": list(g.candidates),
        "proposed_key": g.key if g.status == "new" else None,
        "batch_entity_id": g.entity_id,
    }


def _relation(
    item_id: str,
    r: dict[str, Any],
    s: Group,
    o: Group,
    denials: dict[tuple[str, str, str], list[tuple[str, dict[str, Any]]]],
    paths: dict[str, str],
    verdict: dict[str, Any] | None,
) -> dict[str, Any]:
    conflicts = []
    if r["polarity"] == "positive":
        for other_item, n in denials.get((s.entity_id, r["predicate"], o.entity_id), []):
            conflicts.append(
                {
                    "kind": "negation",
                    "item_id": other_item,
                    "path": paths[other_item],
                    "document_id": None,
                    "source": "batch",
                    "excerpt": n["quote"],
                    "start_offset": n["start"],
                    "end_offset": n["end"],
                    "requires_reason": True,
                    "message": f"Файл «{paths[other_item]}» отрицает эту связь.",
                }
            )
    reason: str | None = None
    if r["polarity"] == "negative":
        reason = NEGATIVE_REASON
    elif r["state"] in _STATE_REASONS:
        reason = _STATE_REASONS[r["state"]]
    elif not r.get("both_named", True):
        reason = "Цитата не называет оба конца связи — проверьте и объявите вручную."
    elif "ambiguous" in (s.status, o.status):
        reason = "Конец связи соответствует нескольким сущностям графа — уточните вручную."
    explanation = "Предложение модели по цитате файла; не проверено человеком."
    if verdict and verdict.get("verdict") in ("confirm", "reject", "unclear"):
        label = {"confirm": "подтверждена", "reject": "отклонена", "unclear": "не ясна"}[verdict["verdict"]]
        explanation += (
            f" Сверка пакета: {label}" + (f" — {verdict['reason']}" if verdict.get("reason") else "") + "."
        )
    return {
        "relation_id": r["rid"],
        "triple_key": f"{s.entity_id}|{r['predicate']}|{o.entity_id}",
        "subject": _endpoint(s),
        "predicate": r["predicate"],
        "predicate_label": PREDICATE_LABELS.get(r["predicate"], r["predicate"]),
        "object": _endpoint(o),
        "excerpt": r["quote"],
        "section": None,
        "start_offset": r["start"],
        "end_offset": r["end"],
        "method": MODEL,
        "certainty": "explicit",
        "explanation": explanation,
        "selectable": reason is None,
        "unresolved_reason": reason,
        "conflicts": conflicts,
        "polarity": r["polarity"],
        "state": r["state"],
        "review_verdict": (verdict or {}).get("verdict"),
    }


# --- links between documents ----------------------------------------------------------------------------------------
def _titles(
    parsed: dict[str, tuple[Any, dict[str, Any], ItemDecisions, dict[str, Any]]], profiles: dict[str, Any]
) -> dict[str, set[str]]:
    """Normalized names a file of the batch can be referred to by: its title (the person's, the file's, the model's),
    its file name without the extension and its own ID."""
    out: dict[str, set[str]] = {}
    for item_id, (row, a, d, ai) in parsed.items():
        if row["parse_status"] not in ("parsed", "conflict"):
            continue
        names = {
            d.fields.get("title"),
            a.get("title"),
            _model_value(ai, "title"),
            row["path"].rsplit("/", 1)[-1].rsplit(".", 1)[0],
            a.get("document_id"),
        }
        out[item_id] = {normalize_label(str(n)) for n in names if n}
    return out


def target_document_id(
    target: str,
    parsed: dict[str, tuple[Any, dict[str, Any], ItemDecisions, dict[str, Any]]],
    outcomes: dict[str, str],
) -> str | None:
    _row, a, _, _ = parsed[target]
    return a.get("document_id") or outcomes.get(target)


def _doc_relations(
    item_id: str,
    profile: dict[str, Any],
    parsed: dict[str, tuple[Any, dict[str, Any], ItemDecisions, dict[str, Any]]],
    titles: dict[str, set[str]],
    snapshot_docs: list[Any],
    d: ItemDecisions,
    outcomes: dict[str, str],
) -> list[DocRelationSuggestion]:
    chosen = set(d.selected_doc_relations or [])
    out = []
    for link in profile.get("doc_links") or []:
        wanted = normalize_label(link["target"])
        in_batch = [i for i, names in titles.items() if i != item_id and wanted in names]
        docs = [
            doc
            for doc in snapshot_docs
            if doc.id.casefold() == link["target"].strip().casefold() or normalize_label(doc.title) == wanted
        ]
        state, target_item, target_doc, target_path = "missing", None, None, None
        if len(in_batch) == 1:
            state, target_item = "in_batch", in_batch[0]
            target_doc = target_document_id(target_item, parsed, outcomes)
            target_path = parsed[target_item][0]["path"]
        elif len(in_batch) > 1 or len(docs) > 1:
            state = "ambiguous"
        elif len(docs) == 1:
            state, target_doc = "resolved", docs[0].id
        out.append(
            _doc_relation(
                rel_id=link["lid"],
                predicate=link["type"],
                target_label=link["target"],
                state=state,
                target_item=target_item,
                target_path=target_path,
                target_doc=target_doc,
                excerpt=link["quote"],
                polarity=link["polarity"],
                link_state=link["state"],
                origin="profile",
                reason="",
                selected=link["lid"] in chosen,
            )
        )
    return out


def _doc_relation(
    *,
    rel_id: str,
    predicate: str,
    target_label: str,
    state: str,
    target_item: str | None,
    target_path: str | None,
    target_doc: str | None,
    excerpt: str,
    polarity: str,
    link_state: str,
    origin: str,
    reason: str,
    selected: bool,
) -> DocRelationSuggestion:
    why: str | None = None
    if polarity == "negative":
        why = NEGATIVE_REASON
    elif link_state in _STATE_REASONS:
        why = _STATE_REASONS[link_state]
    elif state == "missing":
        why = "Документ с таким названием не найден ни в пакете, ни в базе."
    elif state == "ambiguous":
        why = "Названию соответствует несколько документов — укажите связь вручную."
    return DocRelationSuggestion(
        rel_id=rel_id,
        predicate=predicate,
        predicate_label=DOC_RELATION_LABELS.get(predicate, predicate),
        target_label=target_label,
        target_item_id=target_item,
        target_path=target_path,
        target_document_id=target_doc,
        resolve_state=state,
        excerpt=excerpt,
        polarity=polarity,
        state=link_state,
        origin=origin,
        reason=reason,
        selectable=why is None,
        unresolved_reason=why,
        selected_by_user=selected,
    )


def _reviewed_links(
    item_id: str,
    links: list[dict[str, Any]],
    parsed: dict[str, tuple[Any, dict[str, Any], ItemDecisions, dict[str, Any]]],
    existing: list[DocRelationSuggestion],
    d: ItemDecisions,
    outcomes: dict[str, str] | None,
) -> list[DocRelationSuggestion]:
    """Links between files the batch review found (quote verified in the source file by the runner)."""
    have = {(r.predicate, r.target_item_id) for r in existing}
    chosen = set(d.selected_doc_relations or [])
    out = []
    for link in links:
        if link.get("from") != item_id or link.get("to") not in parsed or (link["type"], link["to"]) in have:
            continue
        have.add((link["type"], link["to"]))
        rel_id = "dl:" + _hash(item_id, link["type"], link["to"])
        target_row = parsed[link["to"]][0]
        out.append(
            _doc_relation(
                rel_id=rel_id,
                predicate=link["type"],
                target_label=target_row["path"],
                state="in_batch",
                target_item=link["to"],
                target_path=target_row["path"],
                target_doc=target_document_id(link["to"], parsed, outcomes or {}),
                excerpt=link.get("quote") or "",
                polarity="positive",
                link_state="current",
                origin="batch_review",
                reason=link.get("reason") or "",
                selected=rel_id in chosen,
            )
        )
    return out


# --- tags -----------------------------------------------------------------------------------------------------------
def _fold(tag: str) -> str:
    return tag.replace("-", "")


def _tags(
    profiles: dict[str, dict[str, Any]], vocabulary: set[str], merges: list[dict[str, Any]]
) -> tuple[list[TagGroup], dict[str, str]]:
    """Variants of one tag (case, hyphens, spaces — normalized already; a hyphen-less spelling folded here) become
    ONE canonical form: an existing tag of the base, else the batch review's choice, else the most frequent variant.
    A merge of the review applies only when every tag of it occurs in the batch and its target is one of them."""
    known = {normalize_tag(t) or t: t for t in vocabulary}
    known_folded = {_fold(k): v for k, v in known.items()}
    count: Counter[str] = Counter()
    kinds: dict[str, Counter[str]] = {}
    items: dict[str, list[str]] = {}
    for item_id, profile in profiles.items():
        for t in profile.get("tags") or []:
            count[t["tag"]] += 1
            kinds.setdefault(t["tag"], Counter())[t.get("kind") or "topic"] += 1
            items.setdefault(t["tag"], []).append(item_id)
    parent = {t: t for t in count}
    by_fold: dict[str, str] = {}
    for tag in sorted(count, key=lambda t: (-count[t], t)):
        f = _fold(tag)
        if f in by_fold:
            parent[tag] = by_fold[f]
        else:
            by_fold[f] = tag
    for merge in merges:
        tags = [t for t in merge.get("tags") or [] if t in count]
        to = str(merge.get("to") or "")
        if len(tags) >= 2 and to in tags:
            for t in tags:
                parent[_root(parent, t)] = _root(parent, to)
    canonical: dict[str, str] = {}
    members: dict[str, list[str]] = {}
    for tag in count:
        members.setdefault(_root(parent, tag), []).append(tag)
    groups = []
    for root, variants in members.items():
        existing = next(
            (
                known.get(v) or known_folded.get(_fold(v))
                for v in variants
                if v in known or _fold(v) in known_folded
            ),
            None,
        )
        name = existing or max(variants, key=lambda v: (count[v], v == root, -len(v)))
        for v in variants:
            canonical[v] = name
        kind = sum((kinds[v] for v in variants), Counter()).most_common(1)[0][0]
        groups.append(
            TagGroup(
                tag=name,
                kind=kind,
                count=len({i for v in variants for i in items[v]}),
                variants=sorted(variants),
                existing=existing is not None,
                item_ids=sorted({i for v in variants for i in items[v]}),
            )
        )
    return sorted(groups, key=lambda g: (-g.count, g.tag)), canonical


def _root(parent: dict[str, str], tag: str) -> str:
    while parent[tag] != tag:
        tag = parent[tag]
    return tag


# --- the preliminary graph --------------------------------------------------------------------------------------------
_NODE_KIND = {
    "system": "source_system",
    "integration": "integration",
    "dataset": "dataset",
    "business_entity": "semantic_entity",
    "attribute": "attribute",
    "constraint": "constraint",
}


def _node(node_id: str, kind: str, label: str, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": node_id,
        "kind": kind,
        "label": label,
        "document_id": extra.get("document_id"),
        "doc_type": extra.get("doc_type"),
        "status": status,
        "owner": None,
        "source_kind": "local_markdown",
        "revision": None,
        "version": None,
        "url": None,
        "synthetic": False,
        "expires_at": None,
        "degree": 0,
    }


def _edge(
    edge_id: str, source: str, target: str, kind: str, path: str, provenance: list[str]
) -> dict[str, Any]:
    return {
        "id": edge_id,
        "source": source,
        "target": target,
        "type": kind,
        "origin": "ai_suggestion",  # a hypothesis of the batch: never verified knowledge
        "verified": False,
        "declared_in": None,
        "field": None,
        "path": path,
        "revision": None,
        "status": "candidate",
        "expires_at": None,
        "feedback": None,
        "provenance": provenance,
    }


def preview_graph(sem: BatchSemantics, layer: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Two graphs, never mixed: `entities` — entity candidates and the relations between them (denials excluded);
    `documents` — the files of the batch and the links between documents."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}
    if layer == "documents":
        for item_id, item in sem.items.items():
            nodes[item_id] = _node(
                item_id, "document", sem.item_paths[item_id], "draft", doc_type=item.effective_type
            )
        for item_id, item in sem.items.items():
            for rel in item.profile.doc_relations:
                if rel.polarity == "negative":
                    continue
                target = rel.target_item_id or (
                    f"doc:{rel.target_document_id}" if rel.target_document_id else None
                )
                if target is None:
                    continue
                if target not in nodes:
                    nodes[target] = _node(
                        target,
                        "document",
                        rel.target_document_id or rel.target_label,
                        "approved",
                        document_id=rel.target_document_id,
                    )
                edges[rel.rel_id] = _edge(
                    rel.rel_id, item_id, target, rel.predicate, sem.item_paths[item_id], [rel.excerpt]
                )
    else:
        for g in sem.groups.values():
            nodes[g.entity_id] = _node(
                g.entity_id,
                _NODE_KIND.get(g.kind, g.kind),
                g.name,
                "approved" if g.status == "existing" else "draft",
            )
        for item_id, item in sem.items.items():
            for found in item.relations:
                if found["polarity"] == "negative":
                    continue
                s, o = found["subject"]["batch_entity_id"], found["object"]["batch_entity_id"]
                edges.setdefault(
                    found["relation_id"],
                    _edge(
                        found["relation_id"],
                        s,
                        o,
                        found["predicate"],
                        sem.item_paths[item_id],
                        [found["excerpt"]],
                    ),
                )
    degree: Counter[str] = Counter()
    for e in edges.values():
        degree[e["source"]] += 1
        degree[e["target"]] += 1
    for node_id, node in nodes.items():
        node["degree"] = degree[node_id]
    return list(nodes.values()), list(edges.values())


def verified_quote(quote: str, content: str | None) -> bool:
    return bool(quote and content) and quote_in_text(quote, content or "")


__all__ = [
    "DOC_LINK_TYPES",
    "BatchSemantics",
    "ItemSemantics",
    "batch_entity_id",
    "build",
    "preview_graph",
    "profile_of",
    "proposed_key",
    "verified_quote",
]
