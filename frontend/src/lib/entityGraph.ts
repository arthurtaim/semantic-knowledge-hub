import type {
  EntityEdge,
  EntityKind,
  EntityStatus,
  EntitySummary,
  GraphEdge,
  GraphNode,
  GraphNodeKind,
} from "../api/types";
import type { GraphLabels } from "./graph";

/* M9 «Предметные сущности» drawn with the knowledge map's canvas: an entity becomes a GraphNode of a matching kind
 * (systems, integrations, datasets and business entities keep the colours and shapes of the document map), a typed
 * relation a GraphEdge. Only the drawing is shared — the entity view has its own labels and its own API. */

export const ENTITY_KIND_LABEL: Record<EntityKind, string> = {
  system: "Система",
  integration: "Интеграция",
  dataset: "Датасет",
  business_entity: "Бизнес-сущность",
  attribute: "Атрибут",
  constraint: "Ограничение / правило",
};

export const ENTITY_KIND_ORDER: EntityKind[] = ["system", "integration", "dataset", "business_entity", "attribute", "constraint"];

export const PREDICATE_LABEL: Record<string, string> = {
  exposes: "предоставляет",
  reads_from: "читает из",
  writes_to: "записывает в",
  represents: "представляет",
  has_attribute: "содержит атрибут",
  applies_to: "применяется к",
};

export const ENTITY_STATUS_LABEL: Record<EntityStatus, string> = {
  verified: "Подтверждено",
  declared: "Объявлено, не утверждено",
  deprecated: "Устарело",
};

const NODE_KIND: Record<EntityKind, GraphNodeKind> = {
  system: "source_system",
  integration: "integration",
  dataset: "dataset",
  business_entity: "semantic_entity",
  attribute: "attribute",
  constraint: "constraint",
};
const ENTITY_KIND_OF = Object.fromEntries(Object.entries(NODE_KIND).map(([k, v]) => [v, k])) as Record<string, EntityKind>;

/** The canvas styles a node by a document status: verified → approved, declared → draft, deprecated → deprecated. */
const NODE_STATUS: Record<EntityStatus, string> = { verified: "approved", declared: "draft", deprecated: "deprecated" };

export function entityNode(entity: EntitySummary): GraphNode {
  return {
    id: entity.id,
    kind: NODE_KIND[entity.kind],
    label: entity.name,
    document_id: null,
    doc_type: null,
    status: NODE_STATUS[entity.status],
    owner: null,
    source_kind: "local_markdown",
    revision: null,
    version: null,
    url: null,
    synthetic: entity.synthetic,
    expires_at: null,
    degree: entity.degree,
  };
}

export function entityEdge(edge: EntityEdge): GraphEdge {
  const first = edge.evidence[0];
  return {
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: edge.predicate,
    // declared / deprecated relations are drawn as unconfirmed (dashed) — never as verified knowledge
    origin: edge.status === "verified" ? "canonical_metadata" : "ai_suggestion",
    verified: edge.status === "verified",
    declared_in: first?.document_id ?? null,
    field: first?.field ?? null,
    path: first?.path ?? null,
    revision: first?.revision ?? null,
    status: "active",
    expires_at: null,
    feedback: null,
    provenance: edge.evidence.map((e) => `${e.document_id} · ${e.field}`),
  };
}

export const ENTITY_LABELS: GraphLabels = {
  kind: (kind) => ENTITY_KIND_LABEL[ENTITY_KIND_OF[kind] ?? (kind as EntityKind)] ?? kind,
  relation: (type) => PREDICATE_LABEL[type] ?? type,
  origin: (origin) => (origin === "canonical_metadata" ? "Подтверждённая связь из утверждённого документа" : "Не подтверждено: объявлено в неутверждённом или устаревшем документе"),
};

/** «Документ DEMO-INT-001, ревизия sha256:1a2b3c…» — a short, readable revision for citations. */
export function shortRevision(revision: string): string {
  const value = revision.includes(":") ? (revision.split(":", 2)[1] ?? revision) : revision;
  return value.length > 10 ? `${value.slice(0, 10)}…` : value;
}
