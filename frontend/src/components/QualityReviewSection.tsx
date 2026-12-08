import { useEffect, useId, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type {
  QualityDecision,
  QualityEvidence,
  QualityFinding,
  QualityRequestedMode,
  QualityReview,
  QualityReviewState,
  QualityScope,
} from "../api/types";
import { documentEditHref } from "../lib/authoring";
import { formatDateTime, shortRevision, STATUS_LABEL } from "../lib/labels";
import { quoteHref } from "../lib/quoteLink";
import {
  CATEGORY_LABEL,
  DECISION_ACTIONS,
  FINDING_STATUS_LABEL,
  QUALITY_READ_ONLY,
  qualitySummary,
  SEVERITY_LABEL,
  STALE_REVIEW_TEXT,
} from "../lib/qualityReview";
import { ErrorState, Loading, Notice } from "./Feedback";
import { Button, buttonClass } from "./ui/Button";

/*
 * M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md). The reviewer PROPOSES findings — by a rule, or by the
 * model with quotes the server located in the exact document and revision — and a person decides each one. A rules-only
 * review is never presented as AI; nothing here writes the document: a fix is an ordinary draft and MR.
 */

/** A document of the reader's snapshot, or a change proposal (`editHref`: where its own editor is — a new document is
 * edited in the new-document editor, a change in the proposal editor). */
export type QualityTarget = { kind: "document"; id: string; revision: string } | { kind: "draft"; id: string; editHref: string };

function toError(err: unknown): ApiError {
  return err instanceof ApiError ? err : new ApiError(0, "network_error", String(err), null);
}

function EvidenceRow({ evidence, ownText }: { evidence: QualityEvidence; ownText: boolean }) {
  const place = [
    evidence.section ? `раздел «${evidence.section}»` : null,
    evidence.line ? `строка ${evidence.line}` : null,
    evidence.field ? `поле ${evidence.field}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <li className="quality-evidence">
      <div className="quality-evidence__head">
        <Link to={`/documents/${encodeURIComponent(evidence.document_id)}`} className="text-link">
          <code className="doc-id">{evidence.document_id}</code> {evidence.title}
        </Link>
        <span className="muted">
          {evidence.status ? ` · ${STATUS_LABEL[evidence.status] ?? evidence.status}` : ""} · ревизия {shortRevision(evidence.revision)}
          {place ? ` · ${place}` : ""}
        </span>
      </div>
      {evidence.quote ? <blockquote className="quality-evidence__quote">{evidence.quote}</blockquote> : null}
      {evidence.quote && evidence.verified_quote ? (
        ownText ? (
          <span className="muted">цитата из текста предложения</span>
        ) : (
          <Link
            to={quoteHref(`/documents/${encodeURIComponent(evidence.document_id)}`, evidence.quote, evidence.section, null)}
            className="text-link"
          >
            Открыть цитату
          </Link>
        )
      ) : null}
    </li>
  );
}

function FindingRow({
  finding,
  review,
  busy,
  onDecide,
}: {
  finding: QualityFinding;
  review: QualityReview;
  busy: boolean;
  onDecide: (decision: QualityDecision) => void;
}) {
  // the proposal's own text is not the document's: its quotes cannot be opened on the document page
  const ownText = (e: QualityEvidence) => review.target === "draft" && e.document_id === review.document_id && e.revision === review.reviewed_revision;
  return (
    <li className={`quality-finding quality-finding--${finding.severity}`}>
      <div className="quality-finding__head">
        <span className={`quality-severity quality-severity--${finding.severity}`}>{SEVERITY_LABEL[finding.severity]}</span>
        <span className="quality-finding__category">{CATEGORY_LABEL[finding.category]}</span>
        <span className={`quality-origin quality-origin--${finding.origin}`}>
          {finding.origin === "ai" ? "ИИ — предложение модели" : "Правило"}
        </span>
        {finding.hypothesis ? <span className="quality-flag">Гипотеза</span> : null}
        {finding.evidence_state === "insufficient_evidence" ? <span className="quality-flag">Недостаточно доказательств</span> : null}
      </div>
      <p className="quality-finding__statement">{finding.statement}</p>
      {finding.template ? (
        <p className="muted">
          {`Шаблон ${finding.template.id} v${finding.template.version} — ${
            finding.template.pinned ? "версия закреплена в документе" : "текущая версия (в документе не закреплена)"
          }`}
        </p>
      ) : null}
      {finding.confidence !== null ? (
        <p className="muted">{`Оценка модели: ${Math.round(finding.confidence * 100)}%`}</p>
      ) : null}
      {finding.impact ? (
        <p>
          <a href="#impact-title" className="text-link">
            Открыть «Влияние изменений»
          </a>
        </p>
      ) : null}
      {finding.evidence.length > 0 ? (
        <ul className="quality-finding__evidence" aria-label="Доказательства">
          {finding.evidence.map((e) => (
            <EvidenceRow key={`${e.document_id}-${e.field ?? ""}-${e.line ?? ""}-${e.quote ?? ""}`} evidence={e} ownText={ownText(e)} />
          ))}
        </ul>
      ) : null}
      <div className="quality-finding__decision">
        <span className={`quality-status quality-status--${finding.status}`}>{FINDING_STATUS_LABEL[finding.status]}</span>
        {finding.decided_by ? (
          <span className="muted">
            {" "}
            · {finding.decided_by}
            {finding.decided_at ? `, ${formatDateTime(finding.decided_at)}` : ""}
          </span>
        ) : null}
        <div className="button-row quality-finding__actions">
          {DECISION_ACTIONS.map((action) => (
            <Button
              key={action.decision}
              size="sm"
              variant="secondary"
              aria-pressed={finding.status === action.decision}
              disabled={busy || review.stale}
              onClick={() => onDecide(action.decision)}
            >
              {action.label}
            </Button>
          ))}
        </div>
      </div>
    </li>
  );
}

function Result({
  review,
  busy,
  onDecide,
}: {
  review: QualityReview;
  busy: boolean;
  onDecide: (finding: QualityFinding, decision: QualityDecision) => void;
}) {
  const rejected = Object.values(review.model_rejected).reduce((a, b) => a + b, 0);
  return (
    <div className="quality__result">
      <p className="quality__mode">
        <strong>{review.mode === "rules_and_ai" ? `Проверка по правилам и ИИ · модель ${review.model_id ?? "—"}` : "Проверка по правилам"}</strong>
      </p>
      <p className="muted">
        {qualitySummary(review.summary)} Ревизия {shortRevision(review.reviewed_revision)}, политика {review.policy_version},{" "}
        {formatDateTime(review.created_at)}.
      </p>
      {review.stale ? (
        <Notice tone="warning">
          <p>{STALE_REVIEW_TEXT}</p>
        </Notice>
      ) : null}
      {review.warnings.length > 0 ? (
        <Notice tone={review.degraded ? "warning" : "info"}>
          <ul className="quality__warnings">
            {review.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Notice>
      ) : null}
      {review.findings.length === 0 ? (
        <p className="muted">Замечаний нет.</p>
      ) : (
        <ul className="quality__findings">
          {review.findings.map((f) => (
            <FindingRow key={f.id} finding={f} review={review} busy={busy} onDecide={(d) => onDecide(f, d)} />
          ))}
        </ul>
      )}
      {review.model_context.length > 0 ? (
        <p className="muted">{`Модель прочитала, кроме этого документа: ${review.model_context.join(", ")}.`}</p>
      ) : null}
      {rejected > 0 ? <p className="muted">{`Отброшено замечаний модели без проверенной цитаты: ${rejected}.`}</p> : null}
      {review.notes.length > 0 ? (
        <ul className="muted quality__notes">
          {review.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** «Проверка качества» of a document (its «Проверка качества» tab) or of a change proposal's text (M12-G3). */
export function QualityReviewSection({ target }: { target: QualityTarget }) {
  const titleId = useId();
  const [state, setState] = useState<QualityReviewState | null>(null);
  const [review, setReview] = useState<QualityReview | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [runError, setRunError] = useState<ApiError | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [mode, setMode] = useState<QualityRequestedMode>("rules");
  const [scope, setScope] = useState<QualityScope>("linked");
  const [running, setRunning] = useState(false);
  const [deciding, setDeciding] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const revision = target.kind === "document" ? target.revision : null;

  useEffect(() => {
    let alive = true;
    setState(null);
    setLoadError(null);
    api
      .qualityReviewState(target.kind, target.id)
      .then((s) => {
        if (!alive) return;
        setState(s);
        setReview(s.latest);
      })
      .catch((err: unknown) => alive && setLoadError(toError(err)));
    return () => {
      alive = false;
    };
  }, [target.kind, target.id, revision, attempt]);

  async function run() {
    setRunning(true);
    setRunError(null);
    setDecisionError(null);
    try {
      setReview(
        await api.runQualityReview(target.kind, target.id, {
          ...(target.kind === "document" ? { base_revision: target.revision } : {}),
          mode,
          scope,
        }),
      );
    } catch (err) {
      setRunError(toError(err));
    } finally {
      setRunning(false);
    }
  }

  async function decide(finding: QualityFinding, decision: QualityDecision) {
    if (!review) return;
    setDeciding(true);
    setDecisionError(null);
    try {
      setReview(await api.decideQualityFinding(review.review_id, finding.id, decision));
    } catch (err) {
      const error = toError(err);
      setDecisionError(error.message);
      if (error.status === 409) setReview({ ...review, stale: true });
    } finally {
      setDeciding(false);
    }
  }

  const aiAvailable = state?.model.available ?? false;
  const fixHref = target.kind === "document" ? documentEditHref(target.id) : target.editHref;
  return (
    <section className="quality" aria-labelledby={titleId}>
      <h2 id={titleId}>Проверка качества</h2>
      <p className="muted">
        Замечания предлагают правила и, если доступна, модель — с точными цитатами. Решение по каждому замечанию принимает
        человек.
      </p>
      {loadError ? (
        <ErrorState error={loadError} onRetry={() => setAttempt((n) => n + 1)} title="Проверка качества недоступна" />
      ) : !state ? (
        <Loading label="Загружаем проверку качества…" />
      ) : (
        <>
          <fieldset className="quality__controls">
            <legend>Режим проверки</legend>
            <label className="quality__option">
              <input type="radio" name={`${titleId}-mode`} checked={mode === "rules"} onChange={() => setMode("rules")} />
              Быстрая (правила)
            </label>
            <label className="quality__option">
              <input
                type="radio"
                name={`${titleId}-mode`}
                checked={mode === "ai"}
                disabled={!aiAvailable}
                onChange={() => setMode("ai")}
              />
              Расширенная (с ИИ)
            </label>
            {!aiAvailable && state.model.reason ? <p className="muted quality__reason">{state.model.reason}</p> : null}
            <label className="quality__depth">
              Глубина{" "}
              <select value={scope} onChange={(e) => setScope(e.target.value as QualityScope)}>
                <option value="linked">Документ и связанные документы</option>
                <option value="document">Только документ</option>
              </select>
            </label>
          </fieldset>
          <div className="button-row">
            <Button variant={review ? "secondary" : "primary"} onClick={() => void run()} disabled={running}>
              {running ? "Проверяем…" : "Проверить"}
            </Button>
          </div>
          {runError ? <ErrorState error={runError} title="Проверка не выполнена" /> : null}
          {decisionError ? (
            <Notice tone="warning">
              <p>{decisionError}</p>
            </Notice>
          ) : null}
          {review ? <Result review={review} busy={deciding} onDecide={(f, d) => void decide(f, d)} /> : null}
          <p className="muted quality__footer">
            {QUALITY_READ_ONLY}{" "}
            <Link to={fixHref} className={buttonClass("secondary", "sm")}>
              Исправить в черновике
            </Link>
          </p>
        </>
      )}
    </section>
  );
}
