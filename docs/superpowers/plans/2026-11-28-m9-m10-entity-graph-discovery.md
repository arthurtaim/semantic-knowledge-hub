# M9 + M10 Entity Knowledge Graph & Relationship Discovery — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline). Steps are TDD: test first, watch it fail, implement, pass.

**Goal:** a verified, typed entity graph projected from approved documents (M9), plus evidence-grounded relationship candidates with human review whose accepted results reach the graph only through the existing document governance (M10), integrated with M8 «Массовый импорт».

**Spec:** `SKH_M9_M10_Entity_Graph_Relationship_Discovery/` (owner package, not committed): 01 boundaries, 02 entity model, 03 API/UI, 04 pipeline, 05 review/provenance, 06 acceptance (EG-01..10, RD-01..14, ≥ 50 labelled examples), 07 migration/rollback.

**Base:** `feature/m8-ai-knowledge-onboarding` af9551f (M8 + review fixes, deployed). Branch `feature/m9-m10-entity-graph-discovery`.

## Gap report (current → target)

| Area | Today | Target |
|---|---|---|
| Graph | `services/graph.py`: document/template graph built in memory from the reader's snapshot, cached per (generation, snapshot version); typed `relations` doc→doc, WikiLinks as `references` | + entity graph: typed entities (system, integration, dataset, business_entity, attribute, constraint) and typed relations with domain/range, evidence (doc, revision, field, span), status `verified/declared/deprecated` |
| Source of truth | frontmatter `relations:` (people) | + frontmatter `entities:` / `entity_relations:` (people or an accepted M10 candidate through a reviewed draft) — Git-controlled, parsed in `domain/schema.py` |
| Consistency | doc graph = projection of the same snapshot as FTS (generation label `g<N>`) | entity graph = projection of the same snapshot, same generation, cached per reader snapshot (ACL by construction), last healthy projection kept on a build failure |
| Discovery | none (M8 has WikiLink/ID candidates only, `bound_to_entity_graph: false`) | rule extractor (always) + optional provider-neutral model extractor; quote-grounded verification; resolution; conflicts; stale; review queue; promotion via UPDATE drafts |
| Candidates store | — | app_state tables `discovery_*` (schema-versioned, additive), audit events, rejection suppression |
| UI | `/graph` (Global/Local/Query) | `/graph/entities` «Предметные сущности» (list by kind, paged; inspector with evidence; neighbourhood; path; opt-in candidate overlay), `/graph/discovery` review queue; M8 inspector section «Сущности и связи» |

## Decisions (ADR-051..053 to be written)

1. Canonical entity facts are DECLARATIONS in approved Markdown (`entities`, `entity_relations` with an optional exact `quote`); the read model is a pure function of the snapshot — no second source of truth, no Neo4j / vector DB.
2. Entity id = `ent:<kind>:<KEY>` (author-chosen KEY, upper-case pattern like document ids); same KEY+kind in several documents = one entity with several provenance refs; same NAME with different keys never merges; a reference by alias that matches several entities = `ambiguous` (not projected).
3. Status from sources: approved → `verified`; draft / in_review → `declared` (hidden by default); deprecated → `deprecated`. An edge keeps every supporting evidence independently and disappears when none survives.
4. M10 candidates never enter the graph: «Принять» marks a candidate for submission; «Отправить на ревью» creates an ordinary UPDATE draft adding the declaration (with the exact quote) to the source document; verified only after merge + sync.

## Tasks

1. **M9 ontology + parsing** — `domain/entities.py` (kinds, predicates, domain/range, key pattern, ontology version), `schema.py` parses/validates `entities`/`entity_relations` (errors like `relations`), `records.py` carries them on `DocumentRecord`. Tests: schema cases.
2. **M9 projection** — `services/entity_graph.py`: build (deterministic ids, merge, resolver, status, evidence spans, dangling/ambiguous/domain-range diagnostics), `EntityGraphService` cache + last-healthy fallback. Tests EG-01..05, EG-09, EG-10.
3. **M9 API** — `/api/entity-graph/{ontology,entities,entities/{id},entities/{id}/neighbors,path,diagnostics,preview,proposals}`; ACL (EG-06), paging (EG-07, 260 docs), regression of `/api/graph/*` (EG-08).
4. **M9 fixtures + UI** — entity declarations in some DEMO fixtures (knowledge-eval before/after, mock-kb-validate); `/graph/entities` page; vitest. **Gate A** report.
5. **M10 extraction** — `services/discovery/` chunking (sections with offsets), rule extractor (mentions, cue verbs, negation), `adapters/ai/discovery_protocol.py` (strict JSON, quotes), provider methods + scripted model, verification, resolution, validation. Tests RD-01..04, RD-06, RD-12.
6. **M10 store, runs, review, promotion** — `DiscoveryStore` (schema v1, migration + rollback tests), background bounded runs, review (accept/reject/edit/needs_more_evidence, stale 409, idempotent, audit), suppression, preview-promotion + submit → UPDATE drafts; RD-05, RD-07..11, RD-13, RD-14.
7. **M10 UI** — `/graph/discovery` queue; candidate overlay (opt-in, dashed) in the entity view; vitest.
8. **M8 integration** — batch analysis runs the extractor across the staged files (+ verified registry); inspector «Сущности и связи»; confirm writes the selected declarations into the drafts (both create paths).
9. **Evaluation** — ≥ 50 labelled synthetic cases (train/dev/eval split, eval held out), `app.evaluation.discovery_eval`, report (P/R/F1 for entities and relations, unsupported evidence rate, ambiguity errors, candidates per doc), marked `SCRIPTED_ONLY`.
10. **E2E** — `@gitlab` scenario: ZIP → candidates → accept → drafts → MR → merge (double) → sync → entity graph + doc graph views → API shows the verified relation; rejected/stale/unapproved never canonical.
11. **Docs, regression, review** — `docs/ENTITY_GRAPH.md`, `docs/RELATIONSHIP_DISCOVERY.md`, API v0.12, ADRs, user guide, README/CLAUDE.md; one `make check`, knowledge-eval, mock-kb-validate; independent review; one fix pass.

## Review focus (not covered by the spec's own cases)

- A quote that exists in the body but in another section than the relation describes — accepted (span is recorded), reviewer sees it.
- A document that is deprecated but still the only evidence — edge `deprecated`, never `verified`.
- An alias added later that makes an old reference ambiguous — the old edge stops projecting with a diagnostic (no arbitrary choice).
- A candidate accepted, then its document changes before submit — submit blocked (stale), nothing written.
- Cyrillic names and keys normalisation in resolution (casefold, ё→е).
