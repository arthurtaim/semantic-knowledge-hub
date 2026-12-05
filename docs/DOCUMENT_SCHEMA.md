# Knowledge document schema and governance

## 1. Canonical content
Team knowledge consists of UTF-8 Markdown files with YAML frontmatter stored in a **separate GitLab repository**. The application code repository in GitHub has only synthetic fixture examples. The local workspace used during development is `.gitignore`d.

Example:

```md
---
id: SEM-INT-ARIS-001
title: ARIS metadata integration overview
type: integration
status: draft
owner: semantic-layer-team
reviewed_at: null
tags: [metadata, aris, integration]
related_ids: [SEM-ARCH-001]
source_refs: []
---

# ARIS metadata integration overview

> DEMO ONLY — synthetic placeholder. Replace with bank-approved sources in GitLab.

## Purpose
This page is a documentation-template example, not a bank architecture fact.

## Open questions
- Which attributes are transferred?
- Which restrictions apply?
```

Required fields: `id`, `title`, `type`, `status`, `owner`, `tags`. Optional: `importance` (`t1`…`t4`, below), `reviewed_at`, `updated_at` (`YYYY-MM-DD`, the date the document was last changed — the catalog's «Обновлён»; a value that is not a date is a warning, never a load error), `related_ids`, `source_refs`, `confluence_page_id` (prefer separate sync-state mapping to avoid putting platform-specific IDs in content), `summary`. Since M5 the publisher **ignores** `confluence_page_id` (warning `frontmatter_page_id_ignored`): the target page comes only from the application's mapping (`docs/CONFLUENCE_MAPPING.md`). New documents get their front matter generated from templates (`docs/DOCUMENT_TEMPLATES.md`).

### Review date (`reviewed_at`, optional)

`reviewed_at: YYYY-MM-DD` is the day a **person** last re-read the document and confirmed it — not the commit date
and not `updated_at`. M12-G1 «Актуальность» (`docs/DOCUMENT_FRESHNESS.md`) applies the review interval of the
importance level to it (T1 90, T2 180, T3 365, T4 730 days; without a level the general `REVIEW_STALE_DAYS`). A future
date is a warning (`review_date_future`), never «reviewed today». SKH changes it only through «Подтвердить
актуальность» — a change proposal of ONLY this line, merged by a person in GitLab; overdue never changes `status`.

### Importance (`importance`, optional)

How important the document is for understanding and working in the team — a **person's manual judgement**. It is
NOT the status, a task priority, confidence, confidentiality or quality. Nothing computes it: not the type, the
template, the title or text, the status, the link count, an AI, a search result or the graph position. The scale is
fixed (four levels), not configurable.

| YAML | Level | Meaning | Typical documents (synthetic examples) |
|---|---|---|---|
| `importance: t1` | **T1 — Опорный** | Основополагающий документ: ключевые определения, принципы, архитектура | glossary of the semantic layer, target architecture, modelling principles |
| `importance: t2` | **T2 — Значимый** | Существенная спецификация, контракт или решение | a mart specification, an integration contract, an ADR |
| `importance: t3` | **T3 — Рабочий** | Документ для текущей операционной или технической работы | a load runbook, an attribute mapping, a support instruction |
| `importance: t4` | **T4 — Справочный** | Вспомогательный, информационный или исследовательский материал | meeting notes, an overview, a research of options |
| (no field) | **Не определён** | Nobody has chosen a level yet | every document written before the field existed |

Rules (`app/domain/importance.py` is the one place of the values, names and explanations):

- Only the four exact lower-case values are valid. `T2`, `high`, a number, a list, an empty string are an
  `invalid_importance` error with a message listing `t1`–`t4`. When the knowledge snapshot is loaded such a document
  **stays visible** with the level treated as undefined; the error is a load issue (`GET /api/knowledge/issues`) and a
  remark on the document. In authoring, proposals and import it is a blocking validation error.
- Absent (or `importance: null`) is «Не определён» and is never replaced by a default level. The application writes
  `importance:` only when a level is set — never `importance: null`.
- A change of an existing file touches only that line (`set_importance`: replace / insert after `status:` / remove),
  so the GitLab diff of a level change is exactly one line; every other byte and every unknown YAML field is kept —
  comments, quoting, line endings (LF / CRLF / mixed) and a BOM included. The key is found by the YAML parser (a quoted
  `"importance":` key too); a layout where the line cannot be changed alone (e.g. a one-line `{…}` front matter) is
  refused with `422 importance_layout_unsupported`, never re-serialised.
  Re-saving a draft, applying a template, syncing and reopening keep the field.
- A NEW document needs a level before «Готово к ревью» / the GitLab submission (`422 importance_required`); saving a
  draft without one is allowed. An edit of an existing document that never had a level is never blocked.
- AI never sets or changes it: AI-created drafts have no level; an AI-originated change proposal that changes it is a
  validation error (`ai_cannot_change_importance`); an AI edit suggestion that changes it gets the person's level back
  with a visible warning. The assistant may show the level as a document fact; it is not confidence: T1 does not make
  a draft citable and T4 does not stop an approved document from being cited.
- Importance is not part of search ranking or the assistant's relevance; the catalog can filter and sort by it
  (`docs/API_CONTRACTS.md`, «Документы»).

YAML before / after a level change of an existing document (`POST /api/documents/{id}/importance`, then review, MR,
merge and sync):

```yaml
# before: no level («Не определён»)          # after: «Изменить важность» → T1
---                                          ---
id: SEM-GLOSS-001                            id: SEM-GLOSS-001
title: Глоссарий семантического слоя         title: Глоссарий семантического слоя
type: glossary                               type: glossary
status: approved                             status: approved
owner: semantic-layer-team                   importance: t1
tags: [glossary]                             owner: semantic-layer-team
reviewed_at: 2026-11-20                      tags: [glossary]
---                                          reviewed_at: 2026-11-20
                                             ---
```

The diff of that proposal is one added line, `+importance: t1`; T1 → T2 is `-importance: t1` / `+importance: t2`, and
«Не определён» removes the line.

### Entity declarations (M9, optional)

`entities: [{key, kind, name, aliases?, scope?, description?}]` and `entity_relations: [{subject, predicate, object,
quote?}]` declare domain entities and typed relations between them (ontology `skh-entities/1`: kinds `system`,
`integration`, `dataset`, `business_entity`, `attribute`, `constraint`; predicates `exposes`, `reads_from`,
`writes_to`, `represents`, `has_attribute`, `applies_to` with domain / range). A malformed block, an unknown kind or
predicate, a quote that is not in the body or a domain / range violation between entities of the same document is a
document error. Details: `docs/ENTITY_GRAPH.md`.

### Body format: tables with merged cells (`skh-table/1`, M12-G4)

The body is CommonMark + GFM tables; raw HTML is never interpreted (`html: False`). GFM has no merged cells, so a
table with `rowspan` / `colspan` is a **fenced code block** whose info string's first word is exactly `skh-table` and
whose content is ONE JSON object `{"schema":"skh-table/1","rows":R,"columns":C,"cells":[…]}` — every cell
`{id, r, c, rowspan, colspan, text, header?, align?, merged_from?}`, together covering every grid position exactly once.
Format, limits, validation codes, the canonical one-cell-per-line form and merge / unmerge semantics:
`docs/ADR_M12_STRUCTURED_TABLES.md`; user guide: `docs/DOCUMENT_TABLES.md` §4.

- The file stores the block as typed; the server never rewrites it. GitLab shows it as code (JSON).
- An invalid block is the document error `structured_table_invalid` (`field: body`, «Таблица skh-table № N: …»). A
  draft keeps its text, but «Готово к ревью» is refused until the block is fixed. In the knowledge snapshot the error
  is load-tolerated: the document stays visible, with the error as a remark. With the flag OFF, an invalid block
  that a change proposal leaves byte for byte as in the base document (a pre-M12 code block in the language
  `skh-table`) is a warning, not an error, so it never blocks an edit elsewhere (DEF-M12-025, ADR §10).
- Sections, citations, the assistant and FTS see the cell texts only (reading order), never the JSON keys —
  independent of the display flag.
- `STRUCTURED_TABLES_ENABLED` (default off) only decides whether SKH and the Confluence publisher SHOW the block as a
  table; with it off the block stays an ordinary code block, exactly as before M12-G4.

## 2. Controlled vocabulary
- `type`: `overview`, `architecture`, `domain`, `integration`, `process`, `decision`, `standard`, `glossary`.
- `status`: `draft`, `in_review`, `approved`, `deprecated`.
- `importance`: `t1`, `t2`, `t3`, `t4`, or absent («Не определён») — independent of `status`.
- `owner`: stable team/user identifier; avoid unmaintained free-text where possible.
- `id`: unique immutable logical identifier, case insensitive uniqueness check.

## 3. Lifecycle
`draft -> in_review -> approved -> deprecated` with revisions via GitLab MR. AI may suggest any state but may not move to `approved` or directly publish without authorized human action and protected-branch approval. Reconsidering `deprecated` creates an MR, not a silent status mutation.

## 4. Checks
- YAML parses; known fields validated and unknown fields handled explicitly.
  The frontmatter loader is strict: at most 16 KB, no aliases/anchors, no explicit tags (`!!bool`, `!!int`, `!!str`,
  `!custom` — frontmatter is plain YAML), no duplicate keys, nesting of at most 32 levels, and no string that is not
  valid Unicode (a lone surrogate from a double-quoted escape such as `"\ud800"`). A value YAML cannot build (an
  impossible date such as `2026-02-30`), a tag, a lone surrogate or a too-deep block is the same error
  `frontmatter_invalid_yaml` as a syntax error: the file becomes a load issue of its own, the rest of the catalog,
  search and start-up keep working, and a draft with such content is saved with the error and cannot be sent to
  review (PRE-01).
- Stable unique IDs, correct links/relations, headings, nonempty meaningful body.
- Approved documents require owner, meaningful source provenance when they claim external requirements, and recent human review as policy determines.
- Cross-references must resolve or be labeled external. Do not pretend all Confluence source pages are downloadable.
- Disallow secrets and likely personal/customer identifiers in public fixture data.

## 5. Citations/provenance
Each returned source carries `source_type` (`local`, `gitlab`, `confluence`), `document_id`, `title`, `source_uri`, `revision`, `status`, optional `section`, `excerpt` and `retrieved_at`. Only cite content actually returned from authorized adapters.

## 6. Storage mapping
GitLab: authoritative `.md` files and supporting `.png/.svg` diagrams where approved. GitHub: application code, schema validators, documentation **about the application**, and synthetic fixtures only. Never write corporate content into GitHub issues or CI logs.
