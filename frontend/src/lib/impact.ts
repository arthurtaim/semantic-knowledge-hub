import type { ImpactChange, ImpactEvidence, ImpactEvidenceKind, ImpactLabel, ImpactPreview } from "../api/types";
import { ENTITY_KIND_LABEL, ENTITY_STATUS_LABEL, PREDICATE_LABEL } from "./entityGraph";
import { pluralRu, shortRevision } from "./labels";

/*
 * «Влияние изменений» (M12-G2, docs/DOCUMENT_IMPACT.md): the words of the read-only preview. The server decides what is
 * listed and why; this module only says it in Russian.
 */

export const IMPACT_COPY = "Возможно затронутые документы — проверьте контекст и источники.";
export const IMPACT_READ_ONLY = "Предпросмотр ничего не изменил: черновиков, задач и записей в GitLab не создано.";

export const IMPACT_LABEL: Record<ImpactLabel, string> = {
  may_require_review: "Может потребовать проверки",
  related_only: "Связано",
};

export const EVIDENCE_LABEL: Record<ImpactEvidenceKind, string> = {
  wikilink_backlink: "WikiLink в тексте",
  related_ids: "related_ids",
  typed_relation: "Типизированная связь",
  entity_reference: "Объявление связи сущностей",
  entity_declaration: "Объявление сущности",
};

const VIA_LABEL: Record<NonNullable<ImpactChange["via"]>, string> = {
  wikilink: "WikiLink",
  related_ids: "related_ids",
  typed_relation: "типизированная связь",
};

/** «Изменение может затронуть: 2 видимых документа, 0 сущностей и 1 задачу» — counts of what the reader can see. */
export function impactSummary(summary: ImpactPreview["summary"]): string {
  const docs = `${summary.documents} ${pluralRu(summary.documents, "видимый документ", "видимых документа", "видимых документов")}`;
  const entities = `${summary.entities} ${pluralRu(summary.entities, "сущность", "сущности", "сущностей")}`;
  const tasks = `${summary.tasks} ${pluralRu(summary.tasks, "задачу", "задачи", "задач")}`;
  return `Изменение может затронуть: ${docs}, ${entities} и ${tasks}`;
}

/** One line of evidence: what links, where, in which revision of the source. */
export function evidenceText(evidence: ImpactEvidence): string {
  let kind = EVIDENCE_LABEL[evidence.kind];
  if (evidence.kind === "typed_relation" && evidence.relation) kind += ` «${evidence.relation}»`;
  if (evidence.kind === "entity_reference" && evidence.relation) kind += ` «${predicate(evidence.relation)}»`;
  const where = evidence.line ? `строка ${evidence.line}` : evidence.field;
  return `${kind}, ${where} · ${evidence.source_document_id}, ревизия ${shortRevision(evidence.source_revision)}`;
}

export function entityStatus(status: string | null | undefined): string {
  if (!status) return "—";
  return ENTITY_STATUS_LABEL[status as keyof typeof ENTITY_STATUS_LABEL] ?? status;
}

export function entityKind(kind: string | null | undefined): string {
  if (!kind) return "—";
  return ENTITY_KIND_LABEL[kind as keyof typeof ENTITY_KIND_LABEL] ?? kind;
}

function predicate(value: string | null | undefined): string {
  if (!value) return "—";
  return PREDICATE_LABEL[value] ?? value;
}

function target(change: ImpactChange): string {
  if (!change.target_found) return `${change.target_id} — ${change.note ?? "не найден среди доступных"}`;
  return change.target_title ? `${change.target_id} — ${change.target_title}` : `${change.target_id}`;
}

/** The title of a structural change (and, for text, its section; the text itself is shown as «Было / Стало»). */
export function describeChange(change: ImpactChange): { title: string } {
  const via = change.via ? VIA_LABEL[change.via] : "";
  const triple = `${change.subject} ${predicate(change.predicate)} ${change.object}`;
  const name = `«${change.name ?? change.entity_id}»`;
  switch (change.kind) {
    case "text_change":
      return { title: change.section ? `Текст — раздел «${change.section}»` : "Текст" };
    case "link_added":
      return { title: `Добавлена ссылка (${via}) на ${target(change)}` };
    case "link_removed":
      return { title: `Удалена ссылка (${via}) на ${target(change)}` };
    case "field_changed":
      return { title: `Поле «${change.field}»: ${change.before ?? "—"} → ${change.after ?? "—"}` };
    case "entity_added":
      return { title: `Новая сущность ${name} (${entityKind(change.entity_kind)})` };
    case "entity_removed":
      return { title: `Сущность ${name} исчезнет из графа` };
    case "entity_changed":
      return { title: `Меняется объявление сущности ${name}` };
    case "entity_status_changed":
      return { title: `Статус сущности ${name}: ${entityStatus(change.status_before)} → ${entityStatus(change.status_after)}` };
    case "entity_source_removed":
      return { title: `Сущность ${name} остаётся: объявлена также в ${change.remaining_sources.join(", ")}` };
    case "entity_relation_added":
      return { title: `Новая связь ${triple}` };
    case "entity_relation_removed":
      return { title: `Связь ${triple} исчезнет из графа` };
    case "entity_relation_status_changed":
      return { title: `Статус связи ${triple}: ${entityStatus(change.status_before)} → ${entityStatus(change.status_after)}` };
    case "entity_relation_source_removed":
      return { title: `Связь ${triple} остаётся: подтверждена также в ${change.remaining_sources.join(", ")}` };
  }
}
