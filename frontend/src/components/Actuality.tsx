import { useId, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { ActualityEvent, ActualityStatus, ActualityView, DocumentActuality } from "../api/types";
import {
  ACTUALITY_LABEL,
  ACTUALITY_MEANING,
  ACTUALITY_STATUSES,
  actualityTone,
  COMMENT_REQUIRED,
  commentProblem,
  EARLIER_REVISION_NOTE,
  MAX_COMMENT_CHARS,
  NOT_A_STATUS_NOTE,
} from "../lib/actuality";
import { formatDateTime, shortRevision } from "../lib/labels";
import { useAsync } from "../lib/useAsync";
import { ErrorState, Loading, Notice } from "./Feedback";
import { buttonClass } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { ExpandableTextarea } from "./ui/ExpandableTextarea";
import { When } from "./When";

/*
 * «Актуальность» (docs/DOCUMENT_ACTUALITY.md): the analyst's assessment of a document — a compact mark for lists, the
 * dialog that changes it right in the document window (no proposal, no MR, no new revision) and its history.
 */

/** A quiet coloured label. `hideUnreviewed`: lists show nothing for «Не оценён», so the catalog does not get louder. */
export function ActualityMark({
  actuality,
  hideUnreviewed = false,
}: {
  actuality: Pick<DocumentActuality, "status" | "previous_revision"> | null | undefined;
  hideUnreviewed?: boolean;
}) {
  const status = actuality?.status ?? "unreviewed";
  if (hideUnreviewed && status === "unreviewed") return null;
  const earlier = Boolean(actuality?.previous_revision) && status !== "unreviewed";
  return (
    <span
      className={`actuality-mark actuality-mark--${actualityTone(status)}`}
      title={earlier ? `${ACTUALITY_MEANING[status]} ${EARLIER_REVISION_NOTE}` : ACTUALITY_MEANING[status]}
    >
      {ACTUALITY_LABEL[status]}
      {earlier ? <span className="actuality-mark__earlier"> · прежняя ревизия</span> : null}
    </span>
  );
}

function who(event: { author: string | null; author_name: string | null }): string {
  return event.author_name || event.author || "—";
}

/** «Требует уточнения» / «Неактуален» under the document title: the reader sees the limitation before the text. */
export function ActualityNotice({ actuality, onOpen }: { actuality: DocumentActuality; onOpen?: () => void }) {
  if (!COMMENT_REQUIRED.has(actuality.status)) return null;
  return (
    <Notice tone={actuality.status === "outdated" ? "danger" : "warning"}>
      <p>
        <strong>Аналитик отметил документ как «{ACTUALITY_LABEL[actuality.status]}».</strong>{" "}
        {actuality.comment ? <span className="actuality-notice__comment">{actuality.comment}</span> : null}
      </p>
      <p className="muted actuality-notice__meta">
        {who(actuality)}
        {actuality.updated_at ? `, ${formatDateTime(actuality.updated_at)}` : ""}
        {actuality.previous_revision ? ` · ${EARLIER_REVISION_NOTE}` : ""}
        {onOpen ? (
          <>
            {" "}
            <button type="button" className="link-button" onClick={onOpen}>
              Подробнее и история
            </button>
          </>
        ) : null}
      </p>
    </Notice>
  );
}

export function ActualityHistoryList({ events }: { events: ActualityEvent[] }) {
  if (events.length === 0) return <p className="muted">Актуальность ещё не оценивали.</p>;
  return (
    <ol className="actuality-history">
      {events.map((event, index) => (
        <li key={`${event.at}-${index}`} className="actuality-history__item">
          <div className="actuality-history__head">
            <ActualityMark actuality={{ status: event.status, previous_revision: false }} />
            <span className="muted">
              было: {ACTUALITY_LABEL[event.previous_status]} · {who(event)} · <When value={event.at} /> · ревизия{" "}
              <code className="doc-id" title={event.assessed_revision}>
                {shortRevision(event.assessed_revision)}
              </code>
            </span>
          </div>
          {event.comment ? <p className="actuality-history__comment">{event.comment}</p> : null}
        </li>
      ))}
    </ol>
  );
}

/** «История актуальности» of the document's «История» tab (its own request; the dialog shows the same list). */
export function ActualityHistorySection({
  documentId,
  revision,
  version,
}: {
  documentId: string;
  revision: string;
  /** The assessment's version the page shows: a save in the dialog reloads the list. */
  version: number;
}) {
  const view = useAsync(() => api.documentActuality(documentId), `${documentId}@${revision}#${version}`);
  return (
    <section className="doc-history__group" aria-labelledby="actuality-history-title">
      <h3 id="actuality-history-title">История актуальности</h3>
      {view.loading && !view.data ? <Loading /> : null}
      {view.error ? <ErrorState error={view.error} onRetry={view.reload} /> : null}
      {view.data ? <ActualityHistoryList events={view.data.history} /> : null}
    </section>
  );
}

const ERROR_TITLE: Record<string, string> = {
  actuality_conflict: "Оценку уже изменил другой пользователь",
  revision_conflict: "Документ обновился",
  actuality_comment_required: "Нужен комментарий",
  forbidden: "Недостаточно прав",
};

function toApiError(err: unknown): ApiError {
  return err instanceof ApiError ? err : new ApiError(0, "client_error", String(err), null);
}

interface ActualityDialogProps {
  doc: { id: string; title: string; revision: string };
  onClose: () => void;
  /** Saved: the page shows the new assessment at once (no document reload, the revision did not change). */
  onSaved: (actuality: DocumentActuality) => void;
  /** The document moved: load it again (the dialog then assesses the new revision). */
  onReload: () => void;
}

/**
 * «Актуальность» of the document window: the current assessment (who, when, which revision), the four statuses with
 * their meaning, the comment (required for «Требует уточнения» and «Неактуален»), and the history. Saving writes the
 * assessment only — the document, its revision and its approval stay as they are.
 */
/** What the analyst chose before a conflict: kept in the form when the newer assessment is shown. */
interface KeptChoice {
  status: ActualityStatus;
  comment: string;
}

export function ActualityDialog({ doc, onClose, onSaved, onReload }: ActualityDialogProps) {
  const view = useAsync(() => api.documentActuality(doc.id), `${doc.id}@${doc.revision}`);
  const [kept, setKept] = useState<KeptChoice | null>(null);
  return (
    <Dialog title="Актуальность документа" onClose={onClose} className="actuality-dialog" size="wide">
      {view.loading && !view.data ? <Loading label="Загружаем оценку…" /> : null}
      {view.error ? <ErrorState error={view.error} onRetry={view.reload} /> : null}
      {view.data ? (
        <ActualityForm
          key={`${view.data.revision}:${view.data.actuality.version}`}
          view={view.data}
          title={doc.title}
          revision={doc.revision}
          kept={kept}
          onClose={onClose}
          onSaved={(saved) => {
            onSaved(saved);
            onClose();
          }}
          onReload={onReload}
          onRefresh={(choice) => {
            setKept(choice);
            view.reload();
          }}
        />
      ) : null}
    </Dialog>
  );
}

function ActualityForm({
  view,
  title,
  revision,
  kept,
  onClose,
  onSaved,
  onReload,
  onRefresh,
}: {
  view: ActualityView;
  title: string;
  /** The revision the reader has open: the one being assessed (a newer one on the server is a revision conflict). */
  revision: string;
  kept: KeptChoice | null;
  onClose: () => void;
  onSaved: (actuality: DocumentActuality) => void;
  onReload: () => void;
  onRefresh: (kept: KeptChoice) => void;
}) {
  const current = view.actuality;
  const [status, setStatus] = useState<ActualityStatus>(kept?.status ?? current.status);
  const [comment, setComment] = useState(kept?.comment ?? current.comment ?? "");
  const [attempted, setAttempted] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const inFlight = useRef(false);
  const commentId = useId();
  const hintId = useId();
  const problem = commentProblem(status, comment);
  const changed =
    status !== current.status || comment.trim() !== (current.comment ?? "") || current.previous_revision;
  const readOnly = !view.can_assess;

  async function save() {
    setAttempted(true);
    if (problem || !changed || readOnly || inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const saved = await api.setDocumentActuality(view.document_id, {
        status,
        comment: comment.trim() || null,
        revision,
        expected_version: current.version,
      });
      onSaved(saved);
    } catch (err) {
      setError(toApiError(err));
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  return (
    <div className="actuality-form">
      <p className="muted">
        «{title}». {NOT_A_STATUS_NOTE}
      </p>
      <dl className="actuality-form__current">
        <div>
          <dt>Сейчас</dt>
          <dd>
            <ActualityMark actuality={current} />
            {current.updated_at ? (
              <span className="muted">
                {" "}
                {who(current)}, {formatDateTime(current.updated_at)}
              </span>
            ) : null}
          </dd>
        </div>
        {current.comment ? (
          <div>
            <dt>Комментарий аналитика</dt>
            <dd className="actuality-form__comment">{current.comment}</dd>
          </div>
        ) : null}
        {current.assessed_revision ? (
          <div>
            <dt>Оценённая ревизия</dt>
            <dd>
              <code className="doc-id" title={current.assessed_revision}>
                {shortRevision(current.assessed_revision)}
              </code>
              {current.previous_revision ? <span className="actuality-form__earlier"> {EARLIER_REVISION_NOTE}</span> : null}
            </dd>
          </div>
        ) : null}
      </dl>

      {kept && !readOnly ? (
        <p className="muted" role="status">
          Ваш выбор и комментарий остались в форме: сравните их с новой оценкой и сохраните ещё раз.
        </p>
      ) : null}
      {readOnly ? (
        <Notice tone="info">Изменять актуальность может пользователь с правом оценки документов.</Notice>
      ) : (
        <>
          <fieldset className="actuality-form__choices">
            <legend>Оценка текущей ревизии</legend>
            {ACTUALITY_STATUSES.map((value) => (
              <label key={value} className={`actuality-choice${status === value ? " actuality-choice--on" : ""}`}>
                <input
                  type="radio"
                  name="actuality-status"
                  value={value}
                  checked={status === value}
                  onChange={() => setStatus(value)}
                />
                <span className="actuality-choice__text">
                  <ActualityMark actuality={{ status: value, previous_revision: false }} />
                  <span className="muted">{ACTUALITY_MEANING[value]}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <div className="field">
            <label htmlFor={commentId}>
              Комментарий аналитика{COMMENT_REQUIRED.has(status) ? <span aria-hidden="true"> *</span> : null}
            </label>
            <ExpandableTextarea
              id={commentId}
              label="Комментарий аналитика"
              value={comment}
              onValueChange={setComment}
              maxLength={MAX_COMMENT_CHARS}
              required={COMMENT_REQUIRED.has(status)}
              aria-invalid={attempted && problem !== null}
              aria-describedby={hintId}
              placeholder="Что именно неактуально или требует уточнения, у кого уточнить"
            />
            <p id={hintId} className={attempted && problem ? "field__issue field__issue--error" : "field__hint"}>
              {attempted && problem
                ? problem
                : "Видят все читатели документа; ассистент учитывает его как сведения об источнике."}
            </p>
          </div>
        </>
      )}

      {error ? (
        <div className="stack">
          <ErrorState
            error={error}
            title={ERROR_TITLE[error.code]}
            onRetry={
              error.code === "revision_conflict"
                ? onReload
                : error.code === "actuality_conflict"
                  ? () => onRefresh({ status, comment })
                  : undefined
            }
            retryLabel={error.code === "revision_conflict" ? "Обновить документ" : "Показать новую оценку"}
          />
        </div>
      ) : null}

      <details className="actuality-form__history" open={view.history.length > 0 && view.history.length <= 3}>
        <summary>История изменений ({view.history.length})</summary>
        <ActualityHistoryList events={view.history} />
      </details>

      <div className="actuality-form__actions">
        <button type="button" className={buttonClass("secondary")} disabled={pending} onClick={onClose}>
          {readOnly ? "Закрыть" : "Отмена"}
        </button>
        {readOnly ? null : (
          <button
            type="button"
            className={buttonClass("primary")}
            disabled={pending || !changed}
            onClick={() => void save()}
          >
            {pending ? "Сохраняем…" : "Сохранить оценку"}
          </button>
        )}
      </div>
    </div>
  );
}
