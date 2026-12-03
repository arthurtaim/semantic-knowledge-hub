import { useId, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { DocumentImportance, ProposalDetail } from "../api/types";
import {
  IMPORTANCE_LEVELS,
  IMPORTANCE_NOTE,
  IMPORTANCE_VALUES,
  importanceLabel,
  isImportance,
  UNDEFINED_MEANING,
  UNDEFINED_NAME,
} from "../lib/importance";
import { AUTHORING_ERROR_TITLE, PROPOSAL_ERROR_TITLE } from "../lib/labels";
import { ErrorState, Notice } from "./Feedback";
import { buttonClass } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { ExpandableTextarea } from "./ui/ExpandableTextarea";

/** The base revision changed after the dialog opened: the way out is to reload the document and choose again. */
const CONFLICT_CODES = new Set(["revision_conflict"]);
const MIN_REASON = 3;
const MAX_REASON = 1500;

function toApiError(err: unknown): ApiError {
  return err instanceof ApiError ? err : new ApiError(0, "client_error", String(err), null);
}

export interface ImportanceDialogDocument {
  id: string;
  title: string;
  revision: string;
  importance?: DocumentImportance | null;
}

interface ImportanceDialogProps {
  doc: ImportanceDialogDocument;
  onClose: () => void;
  /** The change proposal was created (the page opens it). */
  onCreated: (proposal: ProposalDetail) => void;
  /** A version conflict: load the document again (the dialog then works on the new revision). */
  onReload: () => void;
}

/**
 * «Изменить важность» of an existing document: the current level → a new level → the reason → a preview of the
 * metadata change («Было / Стало / Причина») → a CHANGE PROPOSAL. Nothing is written to the document here: the
 * proposal changes only the `importance` line and goes through the normal review, GitLab MR, merge and sync. A version
 * conflict is shown like every other proposal conflict, with «Обновить документ».
 */
export function ImportanceDialog({ doc, onClose, onCreated, onReload }: ImportanceDialogProps) {
  const current = doc.importance ?? null;
  const [value, setValue] = useState<DocumentImportance | null>(current);
  const [reason, setReason] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const selectRef = useRef<HTMLSelectElement>(null);
  const noteId = useId();
  const hintId = useId();
  const reasonHintId = useId();
  const inFlight = useRef(false);

  // After «Обновить документ» the dialog works on the new revision: the conflict is resolved, the choice is kept.
  const [seenRevision, setSeenRevision] = useState(doc.revision);
  if (doc.revision !== seenRevision) {
    setSeenRevision(doc.revision);
    setError(null);
  }

  const changed = value !== current;
  const reasonText = reason.trim();
  const reasonValid = reasonText.length >= MIN_REASON;
  const conflict = error !== null && CONFLICT_CODES.has(error.code);

  async function confirm() {
    setAttempted(true);
    if (!changed || !reasonValid || inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const proposal = await api.proposeImportance(doc.id, { importance: value, reason: reasonText, base_revision: doc.revision });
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
      title="Изменить важность"
      onClose={onClose}
      initialFocus={selectRef}
      describedBy={noteId}
      className="importance-dialog"
      footer={
        <>
          <button type="button" className={buttonClass("secondary")} disabled={pending} onClick={onClose}>
            Отмена
          </button>
          <button
            type="button"
            className={buttonClass("primary")}
            disabled={pending || !changed || conflict}
            onClick={() => void confirm()}
          >
            {pending ? "Создаём предложение…" : "Создать предложение изменения"}
          </button>
        </>
      }
    >
      <p id={noteId} className="muted importance-dialog__intro">
        Документ «{doc.title}» не изменится сейчас: будет создано предложение изменения, в котором меняется только поле
        «Уровень важности». Оно пройдёт обычную проверку, ревью и merge в GitLab. {IMPORTANCE_NOTE}
      </p>
      <dl className="importance-dialog__current">
        <div>
          <dt>Текущий уровень</dt>
          <dd>{importanceLabel(current)}</dd>
        </div>
      </dl>
      <div className="field">
        <label htmlFor="importance-dialog-select">Новый уровень</label>
        <select
          id="importance-dialog-select"
          ref={selectRef}
          className="importance-select"
          value={value ?? ""}
          onChange={(event) => {
            const next = event.target.value;
            setValue(isImportance(next) ? next : null);
          }}
          aria-describedby={hintId}
        >
          <option value="">{UNDEFINED_NAME}</option>
          {IMPORTANCE_VALUES.map((level) => (
            <option key={level} value={level}>
              {importanceLabel(level)}
            </option>
          ))}
        </select>
        <p id={hintId} className="field__hint">
          {value ? IMPORTANCE_LEVELS[value].meaning : UNDEFINED_MEANING}
        </p>
      </div>
      <div className="field">
        <label htmlFor="importance-dialog-reason">
          Причина <span aria-hidden="true">*</span>
        </label>
        <ExpandableTextarea
          id="importance-dialog-reason"
          label="Причина изменения важности"
          value={reason}
          onValueChange={setReason}
          maxLength={MAX_REASON}
          required
          minLength={MIN_REASON}
          aria-invalid={attempted && !reasonValid}
          aria-describedby={reasonHintId}
          placeholder="Почему документ стал важнее или менее важен"
        />
        <p id={reasonHintId} className={attempted && !reasonValid ? "field__issue field__issue--error" : "field__hint"}>
          {attempted && !reasonValid
            ? "Укажите причину — не короче 3 символов."
            : "Попадёт в описание предложения и Merge Request для ревьюеров."}
        </p>
      </div>

      <section className="importance-dialog__preview" aria-labelledby={`${noteId}-preview`} aria-live="polite">
        <h3 id={`${noteId}-preview`}>Изменение метаданных</h3>
        {changed ? (
          <dl className="importance-dialog__diff">
            <div>
              <dt>Было:</dt>
              <dd>{importanceLabel(current)}</dd>
            </div>
            <div>
              <dt>Стало:</dt>
              <dd>{importanceLabel(value)}</dd>
            </div>
            <div>
              <dt>Причина:</dt>
              <dd>{reasonText || <span className="muted">не указана</span>}</dd>
            </div>
          </dl>
        ) : (
          <p className="muted">Выберите другой уровень — здесь появится, что изменится.</p>
        )}
      </section>

      {error ? (
        <div className="stack importance-dialog__error">
          <ErrorState
            error={error}
            title={PROPOSAL_ERROR_TITLE[error.code] ?? AUTHORING_ERROR_TITLE[error.code]}
            onRetry={conflict ? onReload : undefined}
            retryLabel="Обновить документ"
          />
          {conflict ? (
            <Notice tone="info">
              Документ изменился после того, как вы его открыли. Ничего не записано: обновите документ и выберите уровень
              ещё раз.
            </Notice>
          ) : null}
        </div>
      ) : null}
    </Dialog>
  );
}
