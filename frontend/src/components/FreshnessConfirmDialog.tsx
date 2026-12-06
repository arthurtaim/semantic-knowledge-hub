import { useId, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { DocStatus, DocumentFreshness, DocumentImportance, ProposalDetail } from "../api/types";
import { STATUS_NOT_AUTOMATIC, utcToday } from "../lib/freshness";
import { importanceLabel } from "../lib/importance";
import { AUTHORING_ERROR_TITLE, formatDate, PROPOSAL_ERROR_TITLE } from "../lib/labels";
import { ErrorState, Notice } from "./Feedback";
import { buttonClass } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { ExpandableTextarea } from "./ui/ExpandableTextarea";

/** The revision or the policy changed after the dialog opened: reload the document and confirm again. */
const CONFLICT_CODES = new Set(["revision_conflict", "freshness_policy_changed"]);
const ERROR_TITLE: Record<string, string> = { freshness_policy_changed: "Правила актуальности изменились" };
const MIN_REASON = 3;
const MAX_REASON = 1500;
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

function toApiError(err: unknown): ApiError {
  return err instanceof ApiError ? err : new ApiError(0, "client_error", String(err), null);
}

export interface FreshnessConfirmDocument {
  id: string;
  title: string;
  status: DocStatus;
  revision: string;
  reviewed_at: string | null;
  importance?: DocumentImportance | null;
  freshness?: DocumentFreshness | null;
}

interface FreshnessConfirmDialogProps {
  doc: FreshnessConfirmDocument;
  onClose: () => void;
  /** The change proposal was created (the page opens it). */
  onCreated: (proposal: ProposalDetail) => void;
  /** A conflict: load the document again (the dialog then works on the new revision and policy). */
  onReload: () => void;
}

/**
 * «Подтвердить актуальность» (M12-G1): the person states the day they re-read THIS revision and what they checked →
 * a preview of the one changed line → a CHANGE PROPOSAL of ONLY `reviewed_at`. Nothing is written to the document
 * here: the proposal goes through the normal check, review, GitLab MR, merge and sync; until then the catalog keeps the
 * old date. The revision and the policy the person saw are sent and checked by the server (409).
 */
export function FreshnessConfirmDialog({ doc, onClose, onCreated, onReload }: FreshnessConfirmDialogProps) {
  const today = utcToday();
  const [day, setDay] = useState(today);
  const [reason, setReason] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const dateRef = useRef<HTMLInputElement>(null);
  const noteId = useId();
  const dateHintId = useId();
  const reasonHintId = useId();
  const inFlight = useRef(false);

  // After «Обновить документ» the dialog works on the new revision: the conflict is resolved, the input is kept.
  const [seenRevision, setSeenRevision] = useState(doc.revision);
  const [seenPolicy, setSeenPolicy] = useState(doc.freshness?.policy_version);
  if (doc.revision !== seenRevision || doc.freshness?.policy_version !== seenPolicy) {
    setSeenRevision(doc.revision);
    setSeenPolicy(doc.freshness?.policy_version);
    setError(null);
  }

  const dayValid = ISO_DAY.test(day);
  const future = dayValid && day > today;
  const unchanged = dayValid && day === doc.reviewed_at;
  const dateIssue = !dayValid
    ? "Укажите дату проверки."
    : future
      ? `Дата проверки не может быть позже сегодняшней (сегодня по UTC ${formatDate(today)}).`
      : unchanged
        ? "Эта дата уже указана в документе — изменений нет."
        : null;
  const reasonText = reason.trim();
  const reasonValid = reasonText.length >= MIN_REASON;
  const conflict = error !== null && CONFLICT_CODES.has(error.code);
  const policyVersion = doc.freshness?.policy_version;

  async function confirm() {
    setAttempted(true);
    if (dateIssue || !reasonValid || !policyVersion || inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const proposal = await api.confirmFreshness(doc.id, {
        base_revision: doc.revision,
        policy_version: policyVersion,
        reviewed_at: day,
        reason: reasonText,
      });
      onCreated(proposal);
    } catch (err) {
      setError(toApiError(err));
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  return (
    <Dialog
      title="Подтвердить актуальность"
      onClose={onClose}
      initialFocus={dateRef}
      describedBy={noteId}
      className="importance-dialog freshness-dialog"
      footer={
        <>
          <button type="button" className={buttonClass("secondary")} disabled={pending} onClick={onClose}>
            Отмена
          </button>
          <button type="button" className={buttonClass("primary")} disabled={pending || conflict} onClick={() => void confirm()}>
            {pending ? "Создаём предложение…" : "Создать предложение изменения"}
          </button>
        </>
      }
    >
      <p id={noteId} className="muted importance-dialog__intro">
        Документ «{doc.title}» не изменится сейчас: будет создано предложение изменения, в котором меняется только поле «Проверен»
        (reviewed_at). Оно пройдёт обычную проверку, ревью и merge в GitLab; до merge и синхронизации в каталоге остаётся
        прежняя дата. {STATUS_NOT_AUTOMATIC}
      </p>
      <dl className="importance-dialog__current">
        <div>
          <dt>Ревизия, которую вы подтверждаете</dt>
          <dd>
            <code className="doc-id">{doc.revision}</code>
          </dd>
        </div>
        <div>
          <dt>Последняя проверка</dt>
          <dd>{doc.reviewed_at ? formatDate(doc.reviewed_at) : "не указана"}</dd>
        </div>
        <div>
          <dt>Уровень важности</dt>
          <dd>{importanceLabel(doc.importance)}</dd>
        </div>
      </dl>
      <div className="field">
        <label htmlFor="freshness-dialog-date">
          Дата проверки <span aria-hidden="true">*</span>
        </label>
        <input
          id="freshness-dialog-date"
          ref={dateRef}
          type="date"
          value={day}
          max={today}
          required
          onChange={(event) => setDay(event.target.value)}
          aria-invalid={attempted && dateIssue !== null}
          aria-describedby={dateHintId}
        />
        <p id={dateHintId} className={attempted && dateIssue ? "field__issue field__issue--error" : "field__hint"}>
          {attempted && dateIssue ? dateIssue : "День, когда вы перечитали эту ревизию (календарь UTC). По умолчанию — сегодня."}
        </p>
      </div>
      <div className="field">
        <label htmlFor="freshness-dialog-reason">
          Что вы проверили <span aria-hidden="true">*</span>
        </label>
        <ExpandableTextarea
          id="freshness-dialog-reason"
          label="Что вы проверили"
          value={reason}
          onValueChange={setReason}
          maxLength={MAX_REASON}
          required
          minLength={MIN_REASON}
          aria-invalid={attempted && !reasonValid}
          aria-describedby={reasonHintId}
          placeholder="Например: перечитал разделы, сверил определения и ссылки — расхождений нет"
        />
        <p id={reasonHintId} className={attempted && !reasonValid ? "field__issue field__issue--error" : "field__hint"}>
          {attempted && !reasonValid
            ? "Укажите, что вы проверили — не короче 3 символов."
            : "Попадёт в описание предложения и Merge Request для ревьюеров."}
        </p>
      </div>

      <section className="importance-dialog__preview" aria-labelledby={`${noteId}-preview`} aria-live="polite">
        <h3 id={`${noteId}-preview`}>Изменение метаданных</h3>
        <dl className="importance-dialog__diff">
          <div>
            <dt>Было:</dt>
            <dd>{doc.reviewed_at ? formatDate(doc.reviewed_at) : "дата не указана"}</dd>
          </div>
          <div>
            <dt>Стало:</dt>
            <dd>{dayValid ? formatDate(day) : "—"}</dd>
          </div>
          <div>
            <dt>Причина:</dt>
            <dd>{reasonText || <span className="muted">не указана</span>}</dd>
          </div>
        </dl>
      </section>

      {error ? (
        <div className="stack importance-dialog__error">
          <ErrorState
            error={error}
            title={ERROR_TITLE[error.code] ?? PROPOSAL_ERROR_TITLE[error.code] ?? AUTHORING_ERROR_TITLE[error.code]}
            onRetry={conflict ? onReload : undefined}
            retryLabel="Обновить документ"
          />
          {conflict ? (
            <Notice tone="info">
              Документ или правила актуальности изменились после того, как вы его открыли. Ничего не записано: обновите
              документ, перечитайте текущую ревизию и подтвердите ещё раз.
            </Notice>
          ) : null}
        </div>
      ) : null}
    </Dialog>
  );
}
