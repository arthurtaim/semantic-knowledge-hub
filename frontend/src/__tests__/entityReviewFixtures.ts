import type { EntityDetail, EntityEdge, EntityEvidence, EntityPage, EntitySubgraph, EntitySummary, RelationCandidate } from "../api/types";

/* Fixtures of the M9/M10 audit-remediation tests (entity map, discovery, quote links). */

export function summary(overrides: Partial<EntitySummary>): EntitySummary {
  return {
    id: "ent:integration:INT-ARIS-CAT",
    kind: "integration",
    kind_label: "Интеграция",
    key: "INT-ARIS-CAT",
    name: "ARIS → Catalog",
    aliases: [],
    status: "verified",
    degree: 2,
    sources: 1,
    synthetic: true,
    scope: null,
    ...overrides,
  };
}

export const FLOW = summary({});
export const ARIS = summary({ id: "ent:system:SYS-ARIS", kind: "system", kind_label: "Система", key: "SYS-ARIS", name: "ARIS", degree: 1 });
export const OLD = summary({ id: "ent:system:SYS-OLD", kind: "system", kind_label: "Система", key: "SYS-OLD", name: "Старая шина", status: "deprecated" });
export const DRAFTED = summary({ id: "ent:dataset:DS-DRAFT", kind: "dataset", kind_label: "Датасет", key: "DS-DRAFT", name: "Черновой датасет", status: "declared" });
export const FAR = summary({ id: "ent:dataset:DATASET-FAR", kind: "dataset", kind_label: "Датасет", key: "DATASET-FAR", name: "Дальний справочник", degree: 1 });

export function evidence(overrides: Partial<EntityEvidence> = {}): EntityEvidence {
  return {
    document_id: "DEMO-INT-001",
    document_title: "ARIS → Catalog: обзор потока",
    revision: "sha256:1a2b3c4d5e6f7a8b",
    status: "approved",
    field: "entity_relations[0]",
    path: "integrations/DEMO-INT-001.md",
    section: "Источник и получатель",
    start_offset: 10,
    end_offset: 60,
    excerpt: "Поток только читает ARIS",
    snippet_hash: "h",
    url: "/documents/DEMO-INT-001",
    ...overrides,
  };
}

export function edge(id: string, source: EntitySummary, target: EntitySummary, predicate: EntityEdge["predicate"], status: EntityEdge["status"], label: string): EntityEdge {
  return { id, source: source.id, target: target.id, predicate, predicate_label: label, status, evidence: [evidence()] };
}

export function page(items: EntitySummary[], total = items.length): EntityPage {
  return { items, total, next_cursor: null, generation: "g7", stale: false, fingerprint: "f", ontology_version: "skh-entities/1" };
}

export function detail(of: EntitySummary, relations: EntityDetail["relations"] = []): EntityDetail {
  return {
    ...of,
    description: null,
    provenance: [],
    relations,
    documents: [{ id: "DEMO-INT-001", title: "ARIS → Catalog: обзор потока", status: "approved", revision: "sha256:1a2b", url: "/documents/DEMO-INT-001" }],
    diagnostics: [],
    generation: "g7",
    stale: false,
    ontology_version: "skh-entities/1",
  };
}

export function near(nodes: EntitySummary[], edges: EntityEdge[]): EntitySubgraph {
  return { nodes, edges, focus: nodes[0]!.id, total_nodes: nodes.length, partial: false, next_cursor: null, generation: "g7", stale: false };
}

export function hypothesis(overrides: Partial<RelationCandidate>): RelationCandidate {
  return {
    id: "d".repeat(32),
    extraction_run_id: "r".repeat(32),
    source_doc_id: "DEMO-INT-001",
    source_title: "ARIS → Catalog",
    source_revision: "sha256:aaa",
    current_source_revision: "sha256:aaa",
    source_status: "approved",
    triple_key: "t",
    supporting_documents: 1,
    subject: { label: "INT-ARIS-CAT", kind: "integration", resolution: "resolved", entity_id: FLOW.id, candidates: [], proposed_key: null },
    predicate: "writes_to",
    predicate_label: "записывает в",
    object: { label: "DATASET-NEW", kind: "dataset", resolution: "new", entity_id: null, candidates: [], proposed_key: "DATASET-NEW" },
    section: null,
    start_offset: 0,
    end_offset: 10,
    excerpt: "q",
    excerpt_hash: "h",
    confidence: 0.7,
    method: "rule",
    certainty: "explicit",
    explanation: "e",
    model_provider: null,
    model_version: null,
    prompt_version: null,
    review_state: "pending_review",
    reviewer: null,
    reviewed_at: null,
    rejection_reason: null,
    supersedes_candidate: null,
    proposal_id: null,
    revision: 1,
    created_at: 1,
    conflicts: [],
    ...overrides,
  };
}
