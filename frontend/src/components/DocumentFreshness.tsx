import type { ReactNode } from "react";
import type { DocumentDetail, DocumentFreshness, FreshnessState } from "../api/types";
import {
  canConfirmFreshness,
  FRESHNESS_REASON_LABEL,
  FRESHNESS_STATE_LABEL,
  freshnessTone,
  NEEDS_REVIEW_NOTE,
  SOURCE_STALE_NOTE,
  STATUS_NOT_AUTOMATIC,
} from "../lib/freshness";
import { IMPORTANCE_LEVELS } from "../lib/importance";
import { formatDate } from "../lib/labels";
import { Notice } from "./Feedback";

export const CONFIRM_FRESHNESS_LABEL = "Предложить подтверждение проверки";

const NO_DEADLINE: Partial<Record<FreshnessState, string>> = {
  needs_classification: "Не рассчитана: у документа нет уровня важности",
  never_reviewed: "Не рассчитана: дата проверки не указана",
  review_date_invalid: "Не рассчитана: дата проверки в будущем",
  deprecated_document: "Не требуется: документ устарел",
  not_applicable: "Не требуется: документ вне цикла проверки",
};

function Row({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function NextReview({ doc, freshness }: { doc: DocumentDetail; freshness: DocumentFreshness }) {
  if (!freshness.next_review_at) return <span className="muted">{NO_DEADLINE[freshness.state] ?? "Не рассчитана"}</span>;
  const level = doc.importance ? IMPORTANCE_LEVELS[doc.importance].code : null;
  return (
    <>
      <time dateTime={freshness.next_review_at}>{formatDate(freshness.next_review_at)}</time>
      {level && freshness.interval_days ? (
        <span className="muted">
          {" "}
          · {level}: каждые {freshness.interval_days} дней
        </span>
      ) : null}
    </>
  );
}

/**
 * «Актуальность» of «Сведения о документе» (M12-G1, docs/DOCUMENT_FRESHNESS.md): the server's evaluation of the
 * reader's revision — the last HUMAN review (`reviewed_at`), the next deadline by the importance level (never an
 * invented one), the revision and the policy — and that the approval status never changes by itself.
 */
export function DocumentFreshnessSection({ doc, onConfirm }: { doc: DocumentDetail; onConfirm?: () => void }) {
  const freshness = doc.freshness;
  if (!freshness) return null;
  const tone = freshnessTone(freshness.state);
  return (
    <section className="doc-details__group doc-freshness" aria-labelledby="meta-freshness-title">
      <h3 id="meta-freshness-title">Плановая проверка</h3>
      <p className="muted">{STATUS_NOT_AUTOMATIC} Сроки считает сервер по дате человеческой проверки и уровню важности.</p>
      <dl className="doc-details__fields">
        <Row term="Состояние">
          <span className={`doc-freshness__state doc-freshness__state--${tone}`}>{FRESHNESS_STATE_LABEL[freshness.state]}</span>
          {freshness.reasons.length > 0 ? (
            <ul className="doc-freshness__reasons">
              {freshness.reasons.map((reason) => (
                <li key={reason}>{FRESHNESS_REASON_LABEL[reason]}</li>
              ))}
            </ul>
          ) : null}
        </Row>
        <Row term="Последняя проверка человеком">
          {freshness.reviewed_at ? (
            <time dateTime={freshness.reviewed_at}>{formatDate(freshness.reviewed_at)}</time>
          ) : (
            <span className="muted">не указана</span>
          )}
        </Row>
        <Row term="Следующая проверка">
          <NextReview doc={doc} freshness={freshness} />
        </Row>
        <Row term="Оценка">
          <span className="doc-details__note">
            ревизия <code className="doc-id">{freshness.source_revision}</code> · правило <code>{freshness.policy_version}</code> · на{" "}
            {formatDate(freshness.evaluated_on)} (UTC)
          </span>
        </Row>
      </dl>
      {freshness.needs_review ? <Notice tone="warning">{NEEDS_REVIEW_NOTE}</Notice> : null}
      {freshness.state === "source_stale" ? <Notice tone="info">{SOURCE_STALE_NOTE}</Notice> : null}
      {onConfirm && canConfirmFreshness(doc) ? (
        <button type="button" className="link-button doc-freshness__confirm" onClick={onConfirm}>
          {CONFIRM_FRESHNESS_LABEL}
        </button>
      ) : null}
    </section>
  );
}
