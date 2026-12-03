import type { DocumentImportance } from "../api/types";

/*
 * Importance of a document (docs/DOCUMENT_SCHEMA.md «importance»): how important the document is for understanding
 * and working in the team — a person's MANUAL choice, never computed and never set by an AI. It is not the status, a
 * priority, a confidence or a quality mark, and the UI keeps it apart from the status (one quiet neutral label, no
 * colours of its own). The Russian names and explanations live here only; the server's are app/domain/importance.py.
 */

export interface ImportanceLevel {
  value: DocumentImportance;
  /** «T1» */
  code: string;
  /** «Опорный» */
  name: string;
  /** What the level means (the tooltip and the editor's explanation). */
  meaning: string;
  /** Typical documents of the level. */
  examples: string;
}

export const IMPORTANCE_VALUES: readonly DocumentImportance[] = ["t1", "t2", "t3", "t4"];

export const IMPORTANCE_LEVELS: Record<DocumentImportance, ImportanceLevel> = {
  t1: {
    value: "t1",
    code: "T1",
    name: "Опорный",
    meaning: "Основополагающий документ: ключевые определения, принципы, архитектура.",
    examples: "глоссарий семантического слоя, целевая архитектура, принципы моделирования",
  },
  t2: {
    value: "t2",
    code: "T2",
    name: "Значимый",
    meaning: "Существенная спецификация, контракт или решение.",
    examples: "спецификация витрины, контракт интеграции, архитектурное решение (ADR)",
  },
  t3: {
    value: "t3",
    code: "T3",
    name: "Рабочий",
    meaning: "Документ для текущей операционной или технической работы.",
    examples: "регламент загрузки, маппинг атрибутов, инструкция по сопровождению",
  },
  t4: {
    value: "t4",
    code: "T4",
    name: "Справочный",
    meaning: "Вспомогательный, информационный или исследовательский материал.",
    examples: "заметки встречи, обзор, исследование вариантов",
  },
};

/** The filter value and name of a document without a level. */
export const UNDEFINED_IMPORTANCE = "none";
export const UNDEFINED_NAME = "Не определён";
export const UNDEFINED_TEXT = "Важность не определена";
export const UNDEFINED_MEANING =
  "Уровень важности не выбран. Его выбирает человек: ни тип, ни шаблон, ни ИИ уровень не назначают.";
/** What importance is (and is not) — one sentence for hints and tooltips. */
export const IMPORTANCE_NOTE =
  "Важность — насколько документ важен для понимания и работы команды. Это не статус, не приоритет и не достоверность.";

export function isImportance(value: unknown): value is DocumentImportance {
  return typeof value === "string" && (IMPORTANCE_VALUES as readonly string[]).includes(value);
}

/** «T2 — Значимый» (the select, the dialog's preview); «Не определён». */
export function importanceLabel(value: DocumentImportance | null | undefined): string {
  return value ? `${IMPORTANCE_LEVELS[value].code} — ${IMPORTANCE_LEVELS[value].name}` : UNDEFINED_NAME;
}

/** «T2 · Значимый» (the document card, the catalog); «Важность не определена». */
export function importanceShort(value: DocumentImportance | null | undefined): string {
  return value ? `${IMPORTANCE_LEVELS[value].code} · ${IMPORTANCE_LEVELS[value].name}` : UNDEFINED_TEXT;
}

/** The tooltip: what the level means. */
export function importanceMeaning(value: DocumentImportance | null | undefined): string {
  return value ? `${importanceLabel(value)}: ${IMPORTANCE_LEVELS[value].meaning}` : UNDEFINED_MEANING;
}

/** «По важности»: T1 → T2 → T3 → T4 → «Не определён». */
export function importanceRank(value: DocumentImportance | null | undefined): number {
  return value ? IMPORTANCE_VALUES.indexOf(value) : IMPORTANCE_VALUES.length;
}
