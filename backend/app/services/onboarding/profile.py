"""Semantic import: the server's verification of ONE model profile (docs/KNOWLEDGE_ONBOARDING.md «Семантический
импорт»). Nothing the model says is kept without evidence in the file itself:

* every quote must be found in the file (fields: the whole text; entities and relations: the body a draft keeps);
* type and template are judged together — a template of another type is never kept; when the type has exactly one
  active template it is offered instead (and the reason is said), none — the document goes without a template;
* a summary keeps every supporting quote (≥ one long enough), an owner must be named by its quote (inflection-
  tolerant), a tag is normalized (kebab-case) and needs a quote or the base's own vocabulary — a field name is no tag;
* entities only of skh-entities/1, aliases only as written in the file; relations only with the existing predicates
  inside their domain / range, between entities of the profile; a denial, a plan or a history stays what it is;
* links to other documents only with the declarable relation types.

What is dropped is counted (`dropped`), never silently. The profile is a PROPOSAL: nothing here is applied.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from app.adapters.ai.onboarding_profile_protocol import PROFILE_VERSION, ProfileReply
from app.domain.entities import (
    EntityKind,
    EntityPredicate,
    locate_quote,
    normalize_label,
    predicate_allows,
)
from app.domain.models import DocType
from app.domain.onboarding import Evidence, FieldSuggestion
from app.domain.ru_dates import normalize_quote, quote_in_text

DOC_LINK_TYPES = (
    "references",
    "depends_on",
    "consumes",
    "produces",
    "maps_to",
    "derived_from",
    "describes",
    "constrains",
    "supersedes",
)
TAG_KINDS = ("topic", "system", "integration", "business", "technical", "service")
TEMPORAL = ("current", "historical", "planned", "mixed", "unknown")
MIN_SUMMARY_QUOTE = 20
_WORD = re.compile(r"\w+", re.UNICODE)


def normalize_tag(raw: str) -> str | None:
    """`Catalog Registration` → `catalog-registration`. A code identifier (`asset_key`), a number or a phrase is not a
    topic tag: None."""
    text = raw.strip().casefold().replace("ё", "е")
    if "_" in text and " " not in text:
        return None
    text = re.sub(r"[\s/_.]+", "-", text)
    text = re.sub(r"[^\w-]+", "", text, flags=re.UNICODE)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    if not text or text.replace("-", "").isdigit() or len(text) > 40 or text.count("-") > 4:
        return None
    return text


def supports(value: str, quote: str) -> bool:
    """The quote names the value: verbatim, or every significant word of it by its stem (Russian inflection:
    «командой эксплуатации» supports «Команда эксплуатации»)."""
    v, q = normalize_quote(value), normalize_quote(quote)
    if v and v in q:
        return True
    words = [w for w in _WORD.findall(v) if len(w) > 2]
    quoted = _WORD.findall(q)
    return bool(words) and all(any(x.startswith(w[: max(4, len(w) - 2)]) for x in quoted) for w in words)


def fingerprint(checksum: str, model: str, templates: list[tuple[str, str, int]]) -> str:
    """What a profile was made for: the file's bytes, the protocol, the model and the template set. Another value
    makes the profile stale — the next run redoes it (a new call, no new place in the batch budget)."""
    raw = "|".join([PROFILE_VERSION, model, checksum, *(f"{t}:{k}:{v}" for t, k, v in sorted(templates))])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class VerifiedProfile:
    suggestions: list[FieldSuggestion] = field(default_factory=list)
    profile: dict[str, Any] = field(default_factory=dict)
    dropped_fields: int = 0


def _rid(item_id: str, *parts: str) -> str:
    return hashlib.sha256("|".join([item_id, *parts]).encode()).hexdigest()[:16]


def verify_profile(
    reply: ProfileReply,
    *,
    item_id: str,
    path: str,
    content: str,
    body: str,
    templates: list[Any],
    vocabulary: set[str],
    model: str,
) -> VerifiedProfile:
    """`templates`: the registry's active templates (id, doc_type, listed, status); `vocabulary`: tags of the base."""
    out = VerifiedProfile()
    dropped: dict[str, int] = {}
    note = f"предложение модели ({model}), не проверено человеком"

    def drop(kind: str) -> None:
        dropped[kind] = dropped.get(kind, 0) + 1

    def quoted(quote: str | None, text: str = content) -> bool:
        return bool(quote) and quote_in_text(str(quote), text)

    def add(name: str, value: Any, quotes: list[str] | None = None, basis: str = "") -> None:
        out.suggestions.append(
            FieldSuggestion(
                field=name,
                value=value,
                origin="model",
                evidence=[Evidence(file=path, snippet=q[:160]) for q in quotes or []],
                note=f"{note}{'; ' + basis if basis else ''}",
            )
        )

    # --- type and template, together -------------------------------------------------------------------------
    doc_type = reply.doc_type if reply.doc_type in {t.value for t in DocType} else None
    if reply.doc_type and doc_type is None:
        drop("type")
    active = [t for t in templates if t.listed and t.status == "active"]
    template_note: str | None = None
    if doc_type:
        add("type", doc_type)
        own = [t for t in active if t.doc_type == doc_type]
        chosen = next((t for t in own if t.id == reply.template_id), None)
        if chosen is not None:
            add("template_id", chosen.id)
        elif len(own) == 1:
            add("template_id", own[0].id, basis="единственный активный шаблон этого типа")
            if reply.template_id:
                template_note = (
                    f"Модель предложила шаблон «{reply.template_id}», он не подходит к типу «{doc_type}»: "
                    f"предложен шаблон «{own[0].id}»."
                )
        elif not own:
            add("template_id", None, basis="для этого типа нет активного шаблона")
            template_note = f"Для типа «{doc_type}» нет активного шаблона: документ без шаблона."
        elif reply.template_id:
            template_note = (
                f"Модель предложила шаблон «{reply.template_id}», он не подходит к типу «{doc_type}»: "
                "выберите шаблон этого типа."
            )
    # --- title, summary, owner: each with its quotes ------------------------------------------------------------
    if reply.title:
        if quoted(reply.title_quote) and normalize_quote(reply.title) in normalize_quote(
            str(reply.title_quote)
        ):
            add("title", reply.title, [str(reply.title_quote)])
        else:
            drop("title")
    if reply.summary:
        found = [q for q in reply.summary_quotes if quoted(q)]
        if found and max(len(normalize_quote(q)) for q in found) >= MIN_SUMMARY_QUOTE:
            add("summary", reply.summary, found)
        else:
            drop("summary")
        if len(found) < len(reply.summary_quotes):
            drop("quotes")
    if reply.owner:
        if quoted(reply.owner_quote) and supports(reply.owner, str(reply.owner_quote)):
            add("owner", reply.owner, [str(reply.owner_quote)])
        else:
            drop("owner")
    # --- tags -----------------------------------------------------------------------------------------------
    known = {normalize_tag(t) or t: t for t in vocabulary}
    tags: list[dict[str, Any]] = []
    for raw in reply.tags:
        tag = normalize_tag(str(raw.get("tag") or ""))
        quote = str(raw.get("quote") or "")
        if tag is None or not (quoted(quote) or tag in known) or tag in {t["tag"] for t in tags}:
            drop("tags")
            continue
        kind = raw.get("kind") if raw.get("kind") in TAG_KINDS else "topic"
        tags.append(
            {
                "tag": known.get(tag, tag),
                "kind": kind,
                "reason": str(raw.get("reason") or ""),
                "quote": quote if quoted(quote) else "",
            }
        )
    if tags:
        add("tags", [t["tag"] for t in tags], [t["quote"] for t in tags if t["quote"]][:3])
    # --- entities (skh-entities/1) ------------------------------------------------------------------------
    folded_body = normalize_label(body)
    entities: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in reply.entities:
        name, kind, quote = raw.get("name"), raw.get("kind"), str(raw.get("quote") or "")
        if not name or kind not in {k.value for k in EntityKind} or locate_quote(quote, body) is None:
            drop("entities")
            continue
        aliases = [a for a in raw.get("aliases") or [] if normalize_label(a) != normalize_label(name)]
        if not any(supports(n, quote) for n in (name, *aliases)):
            drop("entities")
            continue
        aliases = [a for a in aliases if normalize_label(a) in folded_body]
        key = (str(kind), normalize_label(str(name)))
        if key in entities:
            entities[key]["aliases"] = list(dict.fromkeys([*entities[key]["aliases"], *aliases]))
            continue
        entities[key] = {"name": str(name), "kind": str(kind), "aliases": aliases, "quote": quote}

    def named(label: str) -> dict[str, Any] | None:
        n = normalize_label(label)
        hits = [
            e
            for e in entities.values()
            if n in {normalize_label(e["name"]), *map(normalize_label, e["aliases"])}
        ]
        return hits[0] if len(hits) == 1 else None

    # --- relations between them -----------------------------------------------------------------------------
    relations: list[dict[str, Any]] = []
    for raw in reply.relations:
        predicate, quote = raw.get("predicate"), str(raw.get("quote") or "")
        subject, obj = named(str(raw.get("subject") or "")), named(str(raw.get("object") or ""))
        span = locate_quote(quote, body)
        if (
            predicate not in {p.value for p in EntityPredicate}
            or subject is None
            or obj is None
            or subject is obj
            or span is None
            or not predicate_allows(
                EntityPredicate(predicate), EntityKind(subject["kind"]), EntityKind(obj["kind"])
            )
        ):
            drop("relations")
            continue
        names = (subject["name"], *subject["aliases"]), (obj["name"], *obj["aliases"])
        named_s, named_o = (any(supports(n, quote) for n in group) for group in names)
        if not (named_s or named_o):
            drop("relations")
            continue
        polarity = "negative" if raw.get("polarity") == "negative" else "positive"
        state = raw.get("state") if raw.get("state") in ("planned", "historical") else "current"
        rid = _rid(
            item_id,
            normalize_label(subject["name"]),
            str(predicate),
            normalize_label(obj["name"]),
            polarity,
            str(state),
        )
        if rid in {r["rid"] for r in relations}:
            continue
        relations.append(
            {
                "rid": rid,
                "subject": subject["name"],
                "subject_kind": subject["kind"],
                "predicate": predicate,
                "object": obj["name"],
                "object_kind": obj["kind"],
                "polarity": polarity,
                "state": state,
                "quote": body[span[0] : span[1]],
                "start": span[0],
                "end": span[1],
                "both_named": named_s and named_o,
            }
        )
    # --- links to other documents ---------------------------------------------------------------------------
    doc_links: list[dict[str, Any]] = []
    for raw in reply.doc_links:
        target, kind, quote = raw.get("target"), raw.get("type"), str(raw.get("quote") or "")
        if not target or kind not in DOC_LINK_TYPES or not quoted(quote):
            drop("doc_links")
            continue
        polarity = "negative" if raw.get("polarity") == "negative" else "positive"
        state = raw.get("state") if raw.get("state") in ("planned", "historical") else "current"
        lid = "dl:" + _rid(item_id, str(kind), normalize_label(str(target)), polarity)[:12]
        if lid not in {d["lid"] for d in doc_links}:
            doc_links.append(
                {
                    "lid": lid,
                    "target": str(target),
                    "type": kind,
                    "polarity": polarity,
                    "state": state,
                    "quote": quote,
                }
            )
    terms = [
        {"term": str(t["term"]), "quote": str(t["quote"])}
        for t in reply.terms
        if t.get("term") and quoted(t.get("quote"))
    ]
    constraints = [
        {"text": str(c["text"]), "quote": str(c["quote"])}
        for c in reply.constraints
        if c.get("text") and quoted(c.get("quote"))
    ]
    dropped["constraints"] = len(reply.constraints) - len(constraints)
    temporal = reply.temporal if reply.temporal in TEMPORAL else "unknown"
    temporal_quote = reply.temporal_quote if quoted(reply.temporal_quote) else ""
    out.profile = {
        "version": PROFILE_VERSION,
        "temporal": temporal,
        "temporal_quote": temporal_quote or "",
        "tags": tags,
        "terms": terms,
        "entities": list(entities.values()),
        "relations": relations,
        "doc_links": doc_links,
        "constraints": constraints,
        "ambiguities": list(reply.ambiguities),
        "template_note": template_note,
        "dropped": {k: v for k, v in dropped.items() if v},
    }
    out.dropped_fields = sum(dropped.get(k, 0) for k in ("title", "summary", "owner", "type"))
    return out
