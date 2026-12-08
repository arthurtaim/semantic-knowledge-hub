import type { ActualityStatus, DocumentActuality } from "../api/types";

/*
 * «Актуальность» (docs/DOCUMENT_ACTUALITY.md): the analyst's assessment of a document. Independent of the approval
 * status and of the M12-G1 review cycle («Плановая проверка»); changed directly in the document window, without a
 * change proposal or an MR. The server keeps the same rules (app/domain/actuality.py) and checks them again.
 */

export const ACTUALITY_STATUSES: readonly ActualityStatus[] = ["unreviewed", "current", "needs_clarification", "outdated"];

export const ACTUALITY_LABEL: Record<ActualityStatus, string> = {
  unreviewed: "Не оценён",
  current: "Актуален",
  needs_clarification: "Требует уточнения",
  outdated: "Неактуален",
};

export const ACTUALITY_MEANING: Record<ActualityStatus, string> = {
  unreviewed: "Аналитик ещё не оценивал, актуально ли содержание.",
  current: "Аналитик подтвердил, что содержание соответствует текущему положению дел.",
  needs_clarification: "В документе есть сведения, которые нужно уточнить: см. комментарий аналитика.",
  outdated: "Содержание не соответствует текущему положению дел; документ полезен как исторический источник.",
};

/** «Требует уточнения» and «Неактуален» need a comment: the next reader (and the assistant) relies on it. */
export const COMMENT_REQUIRED: ReadonlySet<ActualityStatus> = new Set<ActualityStatus>(["needs_clarification", "outdated"]);
export const MIN_COMMENT_CHARS = 10;
export const MAX_COMMENT_CHARS = 2000;

/** The catalog filter key in the address (`/documents?view=table&actuality=outdated`). */
export const ACTUALITY_PARAM = "actuality";

export type ActualityTone = "muted" | "ok" | "warn" | "danger";

export function actualityTone(status: ActualityStatus): ActualityTone {
  switch (status) {
    case "current":
      return "ok";
    case "needs_clarification":
      return "warn";
    case "outdated":
      return "danger";
    default:
      return "muted";
  }
}

export function isActualityStatus(value: string): value is ActualityStatus {
  return (ACTUALITY_STATUSES as readonly string[]).includes(value);
}

/** Why the comment cannot go with this status (null: it can) — the same rule as the server's. */
export function commentProblem(status: ActualityStatus, comment: string): string | null {
  // counted in characters (code points), as the server counts them — not in UTF-16 units
  if (COMMENT_REQUIRED.has(status) && [...comment.trim()].length < MIN_COMMENT_CHARS) {
    return `Для статуса «${ACTUALITY_LABEL[status]}» нужен комментарий: что именно неактуально или требует уточнения (не короче ${MIN_COMMENT_CHARS} символов).`;
  }
  return null;
}

/** The status of an entry from the server; an older server without the field reads as «Не оценён». */
export function actualityOf(entry: { actuality?: DocumentActuality | null }): ActualityStatus {
  return entry.actuality?.status ?? "unreviewed";
}

export const EARLIER_REVISION_NOTE = "Оценка дана более ранней ревизии документа: текст мог измениться после неё.";
export const NOT_A_STATUS_NOTE =
  "Это оценка содержания, а не статус утверждения: она сохраняется сразу, без предложения изменения и ревью в GitLab, и не меняет ревизию документа.";
