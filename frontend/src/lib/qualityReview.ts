import type { QualityCategory, QualityDecision, QualityFindingStatus, QualityReview, QualitySeverity } from "../api/types";

/* M12-G3 «Проверка качества» — Russian labels of the server's categories, severities and decisions. */

export const CATEGORY_LABEL: Record<QualityCategory, string> = {
  schema_error: "Ошибка метаданных",
  incomplete_section: "Неполный раздел",
  broken_reference: "Битая ссылка",
  stale_evidence: "Устаревшая опора",
  possible_contradiction: "Возможное противоречие",
  unclear_definition: "Неясная формулировка",
  possible_impact: "Возможное влияние",
};

export const SEVERITY_LABEL: Record<QualitySeverity, string> = {
  error: "Ошибка",
  warning: "Предупреждение",
  suggestion: "Совет",
};

export const FINDING_STATUS_LABEL: Record<QualityFindingStatus, string> = {
  pending_human_review: "Ждёт решения человека",
  confirmed: "Проверено человеком",
  rejected: "Отклонено",
  needs_clarification: "Требует уточнения",
};

export const DECISION_ACTIONS: { decision: QualityDecision; label: string }[] = [
  { decision: "confirmed", label: "Подтвердить" },
  { decision: "rejected", label: "Отклонить" },
  { decision: "needs_clarification", label: "Требует уточнения" },
];

export const QUALITY_READ_ONLY = "Замечания ничего не меняют в документе. Исправление — только через обычный черновик и MR.";

export const STALE_REVIEW_TEXT =
  "Документ изменился после проверки: результаты устарели, решения по замечаниям не сохраняются. Запустите проверку заново.";

function plural(n: number, one: string, few: string, many: string): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

/** «Замечаний: 3 — 1 ошибка, 2 предупреждения, 0 советов. Решено: 1.» */
export function qualitySummary(summary: QualityReview["summary"]): string {
  if (summary.total === 0) return "Замечаний нет.";
  return (
    `Замечаний: ${summary.total} — ${summary.errors} ${plural(summary.errors, "ошибка", "ошибки", "ошибок")}, ` +
    `${summary.warnings} ${plural(summary.warnings, "предупреждение", "предупреждения", "предупреждений")}, ` +
    `${summary.suggestions} ${plural(summary.suggestions, "совет", "совета", "советов")}. Решено: ${summary.decided}.`
  );
}
