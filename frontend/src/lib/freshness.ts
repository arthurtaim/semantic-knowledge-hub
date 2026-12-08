import type { DocStatus, DocumentFreshness, FreshnessReason, FreshnessState } from "../api/types";

/*
 * M12-G1 «Плановая проверка» (docs/DOCUMENT_FRESHNESS.md; the analyst's «Актуальность» is lib/actuality.ts): Russian words for the server's evaluation. The client never
 * re-computes a deadline — it shows the server's `freshness` (one rule, one place: app/domain/freshness.py).
 */

export const FRESHNESS_STATE_LABEL: Record<FreshnessState, string> = {
  current: "Проверка в срок",
  overdue_for_review: "Срок проверки истёк",
  never_reviewed: "Не проверялся",
  needs_classification: "Нет уровня важности",
  review_date_invalid: "Дата проверки в будущем",
  deprecated_document: "Устарел по жизненному циклу",
  not_applicable: "Вне цикла проверки",
  source_stale: "Индекс временно устарел",
};

export const FRESHNESS_REASON_LABEL: Record<FreshnessReason, string> = {
  source_stale: "Индекс временно устарел",
  status_deprecated: "Документ выведен из работы (устарел)",
  review_date_missing: "Не проверялся",
  review_date_future: "Дата проверки в будущем",
  importance_missing: "Нет уровня важности",
  review_deadline_passed: "Истёк срок проверки по уровню важности",
  review_older_than_general_limit: "Давно не проверялся (старше общего срока)",
  owner_missing: "Нет владельца",
};

/** `warn` — the review date is due or wrong; `info` — a gap to fill; `muted` — outside the review cycle. */
export type FreshnessTone = "normal" | "warn" | "info" | "muted";

export function freshnessTone(state: FreshnessState): FreshnessTone {
  switch (state) {
    case "overdue_for_review":
    case "never_reviewed":
    case "review_date_invalid":
      return "warn";
    case "needs_classification":
    case "source_stale":
      return "info";
    case "deprecated_document":
    case "not_applicable":
      return "muted";
    default:
      return "normal";
  }
}

export const STATUS_NOT_AUTOMATIC = "Статус утверждения не меняется автоматически.";
export const NEEDS_REVIEW_NOTE =
  "Этот документ требует повторной проверки по принятой политике. Это не означает, что он автоматически стал неутверждённым.";
export const SOURCE_STALE_NOTE =
  "Индекс временно устарел: сроки показаны по последней проиндексированной ревизии. Окончательный вывод — после синхронизации.";

/** The catalog's reasons (URL key `reason`): the pack's wording; «Давно не проверялся» covers both overdue rules. */
export interface ReviewReasonFilter {
  value: string;
  label: string;
  reasons: readonly FreshnessReason[];
}

export const REVIEW_REASON_FILTERS: readonly ReviewReasonFilter[] = [
  { value: "overdue", label: "Давно не проверялся", reasons: ["review_deadline_passed", "review_older_than_general_limit"] },
  { value: "never", label: "Не проверялся", reasons: ["review_date_missing"] },
  { value: "future", label: "Дата проверки в будущем", reasons: ["review_date_future"] },
  { value: "importance", label: "Нет уровня важности", reasons: ["importance_missing"] },
  { value: "owner", label: "Нет владельца", reasons: ["owner_missing"] },
  { value: "index", label: "Индекс временно устарел", reasons: ["source_stale"] },
];

/** Whether the evaluation carries one of the reasons of a catalog value (an unknown value matches nothing). */
export function hasReviewReason(freshness: DocumentFreshness | null | undefined, value: string): boolean {
  const filter = REVIEW_REASON_FILTERS.find((f) => f.value === value);
  return Boolean(freshness && filter && freshness.reasons.some((reason) => filter.reasons.includes(reason)));
}

/** Today on the UTC calendar (YYYY-MM-DD) — the day the server evaluates on, whatever the browser's zone. */
export function utcToday(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

/**
 * «Предложить подтверждение проверки» exists for an approved document or one in review, and only when the server
 * evaluates freshness (a draft is edited directly; a deprecated document is out of use).
 */
export function canConfirmFreshness(doc: { status: DocStatus; freshness?: DocumentFreshness | null }): boolean {
  return Boolean(doc.freshness) && (doc.status === "approved" || doc.status === "in_review");
}
