import type { OnboardingRunPhase, OnboardingRunState } from "../../api/types";

/* Semantic import (AI Knowledge Onboarding 2.0): the Russian words of the AI analysis, its profiles and the batch view.
 * The model's output is a suggestion with a quote; no confidence percentage is ever shown. */

export const RUN_STATE_LABEL: Record<OnboardingRunState, string> = {
  idle: "не запускался",
  running: "идёт",
  pausing: "приостанавливается…",
  paused: "на паузе",
  stopped: "остановлен",
  interrupted: "прерван",
  completed: "завершён",
  cancelled: "отменён",
};

export const RUN_PHASE_LABEL: Record<OnboardingRunPhase, string> = {
  profiles: "профили документов",
  batch_review: "сверка всего пакета",
  done: "готово",
};

/** The run is working: the panel polls it. */
export const RUN_ACTIVE = new Set<OnboardingRunState>(["running", "pausing"]);
/** A run that stopped before the end: «Продолжить» picks up the files left. */
export const RUN_RESUMABLE = new Set<OnboardingRunState>(["paused", "stopped", "interrupted"]);

export const TEMPORAL_LABEL: Record<string, string> = {
  current: "описывает действующее состояние",
  planned: "описывает планируемое состояние",
  historical: "описывает прошлое состояние",
  mixed: "смешанное: действующее и планируемое или прошлое",
  unknown: "время не определено",
};

export const POLARITY_BADGE: Record<string, string> = { negative: "отрицание" };
export const STATE_BADGE: Record<string, string> = { planned: "планируется", historical: "в прошлом" };
export const VERDICT_BADGE: Record<string, string> = {
  confirm: "сверка пакета: подтверждено",
  reject: "сверка пакета: отклонено",
  unclear: "сверка пакета: неясно",
};

export const ENTITY_STATUS_LABEL: Record<string, string> = {
  new: "новая",
  existing: "есть в базе",
  ambiguous: "неоднозначно",
};

export const RESOLVE_LABEL: Record<string, string> = {
  resolved: "найден в базе",
  in_batch: "в этом пакете",
  missing: "не найден",
  ambiguous: "неоднозначно",
};

export const TAG_KIND_LABEL: Record<string, string> = {
  topic: "тема",
  system: "система",
  integration: "интеграция",
  business: "бизнес",
  technical: "техническое",
  service: "сервис",
};

export const MERGE_BASIS_LABEL: Record<string, string> = {
  alias: "совпадает псевдоним",
  similar_name: "похожие названия",
};

export const MERGE_VERDICT_LABEL: Record<string, string> = {
  same: "модель считает, что это одна сущность",
  different: "модель считает, что это разные сущности",
  unclear: "модель не смогла решить",
};

export const MERGE_DECISION_LABEL: Record<string, string> = {
  pending: "не решено",
  accepted: "вы решили: одна сущность",
  rejected: "вы решили: разные сущности",
};

export const CONFLICT_KIND_LABEL: Record<string, string> = {
  negation: "Отрицание",
  contradiction: "Противоречие",
  same_name_other_kind: "Одно имя — разные виды",
  template_mismatch: "Шаблон не подходит",
  planned_or_historical: "Планируемое или прошлое",
};

export const CONFLICT_ORIGIN_LABEL: Record<string, string> = {
  rules: "по правилам",
  batch_review: "сверка пакета",
};

export const DOC_RELATION_ORIGIN_LABEL: Record<string, string> = {
  profile: "из профиля файла",
  batch_review: "из сверки пакета",
};

/** Kinds of what the server dropped from a profile (a quote not found in the text, an unknown kind…). */
export const DROPPED_LABEL: Record<string, string> = {
  type: "тип",
  title: "название",
  summary: "описание",
  owner: "владелец",
  quotes: "цитаты",
  tags: "теги",
  entities: "сущности",
  relations: "связи сущностей",
  doc_links: "связи документов",
  constraints: "ограничения",
};

export const ACCEPT_PART_LABEL: Record<string, string> = {
  fields: "Поле",
  tags: "Теги",
  entities: "Сущность",
  relations: "Связь сущностей",
  doc_relations: "Связь документов",
};

export function valueText(value: unknown): string {
  if (Array.isArray(value)) return value.map(String).join(", ");
  return value === null || value === undefined || value === "" ? "—" : String(value);
}
