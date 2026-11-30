import { useEffect, useState } from "react";
import { api } from "../api/client";
import type {
  CandidateEntityChoice,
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

/**
 * «<другая сущность> читает из этой сущности»: the relation seen from its object, with the case each preposition
 * needs (DEF-51: «читает из эту сущность» was wrong).
 */
export const INCOMING_PHRASE: Record<string, string> = {
  exposes: "предоставляет эту сущность",
  reads_from: "читает из этой сущности",
  writes_to: "записывает в эту сущность",
  represents: "представляет эту сущность",
  has_attribute: "содержит этот атрибут",
  applies_to: "применяется к этой сущности",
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
    // A relation declared by people in a document's metadata — verified only when that document is approved. Declared
    // and deprecated ones are never verified knowledge; they are told apart from a hypothesis (`ai_suggestion`, see
    // `overlayHypotheses`) by `describeEntityEdge` (DEF-21).
    origin: "canonical_metadata",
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
  origin: (origin) => (origin === "ai_suggestion" ? EDGE_STATE_TEXT.hypothesis : "Связь, объявленная в документе"),
};

/* --- the four kinds of edge on the entity map (DEF-21): drawn, described and voiced differently ------------------- */

/** verified — approved document; declared — unapproved document; deprecated — deprecated document; hypothesis — M10. */
export type EntityEdgeState = EntityStatus | "hypothesis";

/** A hypothesis overlay edge or node: its id starts with this prefix (never an entity id `ent:…`). */
export const HYPOTHESIS_PREFIX = "hyp:";

/** The node of a hypothesis end the reader may not see: `hyp:hidden:<candidate>:<side>` — never the entity's id. */
export const HIDDEN_END_PREFIX = `${HYPOTHESIS_PREFIX}hidden:`;

export const EDGE_STATE_TEXT: Record<EntityEdgeState, string> = {
  verified: "Подтверждённая связь из утверждённого документа",
  declared: "Не подтверждено: объявлено в неутверждённом документе",
  deprecated: "Не подтверждено: объявлено в устаревшем документе",
  hypothesis: "Гипотеза из «Связей на проверке»: найдена в тексте, человек её ещё не принял — не факт графа",
};

/** The legend of the entity map, in drawing order; `modifier` is the edge class `graph-edge--<modifier>`. */
export const EDGE_LEGEND: { state: EntityEdgeState; modifier: string; label: string }[] = [
  { state: "verified", modifier: "verified", label: "Подтверждённая связь — из утверждённого документа" },
  { state: "declared", modifier: "declared", label: "Объявлена в неутверждённом документе — не подтверждена" },
  { state: "deprecated", modifier: "deprecated", label: "Объявлена в устаревшем документе — не подтверждена" },
  { state: "hypothesis", modifier: "hypothesis", label: "Гипотеза из «Связей на проверке» — не принята человеком" },
];

const NODE_STATUS_TEXT: Record<EntityStatus, string> = {
  verified: "подтверждена",
  declared: "объявлена в неутверждённом документе",
  deprecated: "объявлена в устаревшем документе",
};

/** How the canvas draws and names an entity-map edge: `states` maps a declared edge id to its status. */
export function describeEntityEdge(edge: GraphEdge, states: ReadonlyMap<string, EntityStatus>): { modifier: string; text: string } {
  const state: EntityEdgeState = edge.id.startsWith(HYPOTHESIS_PREFIX) ? "hypothesis" : (states.get(edge.id) ?? (edge.verified ? "verified" : "declared"));
  return { modifier: state, text: EDGE_STATE_TEXT[state] };
}

/** How the canvas voices an entity-map node: an entity's own status, or a name only a hypothesis mentions. */
export function describeEntityNode(node: GraphNode): { modifier: string | null; status: string } {
  if (node.id.startsWith(HIDDEN_END_PREFIX)) return { modifier: "hypothesis", status: "конец гипотезы: недоступна вам или вне фильтра статуса" };
  if (node.id.startsWith(HYPOTHESIS_PREFIX)) return { modifier: "hypothesis", status: "гипотеза из «Связей на проверке», не в графе" };
  const status = (Object.entries(NODE_STATUS) as [EntityStatus, string][]).find(([, drawn]) => drawn === node.status)?.[0] ?? "verified";
  return { modifier: null, status: NODE_STATUS_TEXT[status] };
}

/** «Документ DEMO-INT-001, ревизия sha256:1a2b3c…» — a short, readable revision for citations. */
export function shortRevision(revision: string): string {
  const value = revision.includes(":") ? (revision.split(":", 2)[1] ?? revision) : revision;
  return value.length > 10 ? `${value.slice(0, 10)}…` : value;
}

/** `ent:<kind>:<KEY>` → its kind and key: the id is stable, the name may change. */
export function parseEntityId(id: string): { kind: EntityKind | null; key: string } {
  const [prefix, kind, ...rest] = id.split(":");
  if (prefix !== "ent" || !kind || !rest.length) return { kind: null, key: id };
  return { kind: Object.prototype.hasOwnProperty.call(ENTITY_KIND_LABEL, kind) ? (kind as EntityKind) : null, key: rest.join(":") };
}

/** An end or an option the reader's graph does not name: never its key or name. */
export const HIDDEN_ENTITY_LABEL = "скрытая сущность";

/** An option of an ambiguous name: «STAGE · SYS-STAGE-ARIS · область SYS-ARIS» — or «скрытая сущность» if not named. */
export function entityChoiceLabel(id: string, choices: readonly CandidateEntityChoice[] | undefined): string {
  const found = choices?.find((c) => c.id === id);
  if (!found) return HIDDEN_ENTITY_LABEL;
  return [found.name, parseEntityId(found.id).key, found.scope ? `область ${found.scope}` : null].filter(Boolean).join(" · ");
}

/** The API's batch limit for `GET /api/entity-graph/entities?ids=`. */
const IDS_PER_REQUEST = 100;

/**
 * Entities named only by id (the other end of a hypothesis), read in batches of 100 with the reader's rights
 * (`GET /api/entity-graph/entities?ids=`): `null` — unknown, hidden from this reader or outside the status filter (the
 * API simply leaves them out, all three alike); missing — not read yet or the request failed.
 */
export function useEntitySummaries(ids: readonly string[], status?: string): ReadonlyMap<string, EntitySummary | null> {
  const key = [...new Set(ids)].sort().join("\n");
  const [found, setFound] = useState<ReadonlyMap<string, EntitySummary | null>>(() => new Map());
  useEffect(() => {
    if (!key) return undefined;
    let active = true;
    const wanted = key.split("\n");
    const batches: string[][] = [];
    for (let i = 0; i < wanted.length; i += IDS_PER_REQUEST) batches.push(wanted.slice(i, i + IDS_PER_REQUEST));
    void Promise.all(
      batches.map((batch) =>
        api.entities({ ids: batch.join(","), status, limit: IDS_PER_REQUEST }).then(
          (page) => batch.map((id): [string, EntitySummary | null] => [id, page.items.find((e) => e.id === id) ?? null]),
          // a failed batch says nothing about visibility: its ids stay unread (not drawn), never «hidden»
          () => [] as [string, EntitySummary | null][],
        ),
      ),
    ).then((answers) => {
      if (active) setFound(new Map(answers.flat()));
    });
    return () => {
      active = false;
    };
  }, [key, status]);
  return found;
}
