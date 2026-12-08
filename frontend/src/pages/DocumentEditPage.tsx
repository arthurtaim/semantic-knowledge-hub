import { useState, type ReactNode } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { DocumentEditor } from "../components/DocumentEditor";
import { ErrorState, Loading, Notice } from "../components/Feedback";
import { PageToolbar } from "../components/shell/PageToolbar";
import { changeTargetOf, documentEditHref, fieldsFromView, rawEditorHref, type EditorFields } from "../lib/authoring";
import { importanceLabel } from "../lib/importance";
import { AUTHORING_ERROR_TITLE, PROPOSAL_STATUS_LABEL } from "../lib/labels";
import { useAsync } from "../lib/useAsync";

/**
 * `/documents/:id/edit` — the unified editor for an EXISTING document (docs/UNIFIED_DOCUMENT_EDITOR.md): the same
 * form and Markdown editor as «Новый документ», filled from the current revision. The first save creates a change draft
 * (`operation=update`) linked to that revision; `?draft=<id>` resumes it (drafts live on the backend). The document
 * itself changes only after review and merge in GitLab.
 */
export function DocumentEditPage() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const draftId = params.get("draft");
  // The draft created on this page keeps its editor mounted when the URL switches to `?draft=<id>`.
  const [adopted, setAdopted] = useState<string | null>(null);
  const [flowKey, setFlowKey] = useState(0);
  const [previousDraftId, setPreviousDraftId] = useState(draftId);
  // After a revision conflict the editor reopens on the current revision; what was typed before stays visible.
  const [stale, setStale] = useState<EditorFields | null>(null);
  if (draftId !== previousDraftId) {
    setPreviousDraftId(draftId);
    if (!draftId) {
      setFlowKey((key) => key + 1);
      setAdopted(null);
      setStale(null);
    }
  }

  return (
    <div className="authoring">
      {draftId && draftId !== adopted ? (
        <ResumeChange key={`${draftId}-${flowKey}`} documentId={id} draftId={draftId} />
      ) : (
        <StartChange
          key={`${id}-${flowKey}`}
          documentId={id}
          stale={stale}
          onCreated={setAdopted}
          onStale={(previous) => {
            setStale(previous);
            setFlowKey((key) => key + 1);
          }}
        />
      )}
    </div>
  );
}

function EditHead({ documentId, title }: { documentId: string; title: string }) {
  return (
    <>
      <PageToolbar
        crumbs={[
          { label: "Документы", to: "/documents" },
          { label: title || documentId, to: `/documents/${encodeURIComponent(documentId)}` },
          { label: "Редактирование" },
        ]}
      />
      <div className="page-head">
        <h1>Редактирование документа</h1>
        <p className="lead">
          Правка сохраняется как черновик изменения: она проходит проверку и ревью и попадёт в базу знаний только после
          merge в GitLab. ID, связи и служебные поля документа сохраняются.
        </p>
      </div>
    </>
  );
}

interface StartChangeProps {
  documentId: string;
  stale: EditorFields | null;
  onCreated: (id: string) => void;
  onStale: (previous: EditorFields) => void;
}

const STALE_FIELDS: { key: keyof EditorFields; label: string }[] = [
  { key: "title", label: "Название" },
  { key: "owner", label: "Владелец" },
  { key: "tags", label: "Теги" },
  { key: "relatedIds", label: "Связанные документы" },
  { key: "sourceRefs", label: "Источники" },
  { key: "summary", label: "Описание" },
  { key: "importance", label: "Уровень важности" },
  { key: "reason", label: "Причина изменения" },
];

function staleValue(fields: EditorFields, key: keyof EditorFields): string {
  if (key === "importance") return importanceLabel(fields.importance);
  return String(fields[key] ?? "");
}

/** What the person typed before a revision conflict: the fields that differ from the current revision, and the text. */
function StaleNotice({ previous, current }: { previous: EditorFields; current: EditorFields }) {
  const fields = STALE_FIELDS.filter(({ key }) => staleValue(previous, key) !== staleValue(current, key));
  if (fields.length === 0 && previous.body === current.body) return null;
  return (
    <Notice tone="warning">
      <p>
        Документ изменился, пока вы его редактировали. Редактор открыт с актуальной версией — перенесите нужные правки из
        прежнего варианта.
      </p>
      {fields.length > 0 ? (
        <dl className="inline-meta">
          {fields.map(({ key, label }) => (
            <div key={key}>
              <dt>{label}</dt>
              <dd>{staleValue(previous, key)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {previous.body !== current.body ? (
        <details>
          <summary>Показать прежний текст</summary>
          <pre className="raw-source">
            <code>{previous.body}</code>
          </pre>
        </details>
      ) : null}
    </Notice>
  );
}

/** A new change of the reader's current revision of the document. */
function StartChange({ documentId, stale, onCreated, onStale }: StartChangeProps) {
  const { data, error, loading, reload } = useAsync(() => api.documentEditView(documentId), `edit-view-${documentId}`);

  if (loading && !data) return <Loading label="Загрузка документа…" />;
  if (error) {
    const frontmatter = error.code.startsWith("frontmatter_");
    return (
      <>
        <EditHead documentId={documentId} title="" />
        <ErrorState
          error={error}
          onRetry={frontmatter ? undefined : reload}
          title={error.status === 404 ? "Документ не найден" : AUTHORING_ERROR_TITLE[error.code]}
        />
        {frontmatter ? (
          <p>
            Метаданные этого файла форма прочитать не может.{" "}
            <Link to={rawEditorHref(documentId)} className="text-link">
              Открыть исходный текст (YAML и Markdown)
            </Link>
          </p>
        ) : null}
      </>
    );
  }
  if (!data) return null;
  // A hand-typed ID in another case: the document's own address first, so the first save does not remount the editor.
  if (data.document_id !== documentId) return <Navigate to={documentEditHref(data.document_id)} replace />;
  const change = changeTargetOf(data, data.document_id, data.revision, data.path);
  const initial = fieldsFromView(data, data.document_id, data.path);
  const notice: ReactNode = stale ? <StaleNotice previous={stale} current={initial} /> : null;
  return (
    <>
      <EditHead documentId={data.document_id} title={initial.title} />
      <DocumentEditor
        template={null}
        initial={initial}
        draft={null}
        change={change}
        notice={notice}
        onCreated={onCreated}
        onStale={onStale}
      />
    </>
  );
}

/** `?draft=<id>`: a stored change draft of this document, opened in the same form. */
function ResumeChange({ documentId, draftId }: { documentId: string; draftId: string }) {
  const { data: p, error, loading, reload } = useAsync(() => api.draft(draftId), `edit-draft-${draftId}`);

  if (loading && !p) return <Loading label="Загрузка черновика…" />;
  if (error) {
    return (
      <>
        <EditHead documentId={documentId} title="" />
        <ErrorState error={error} onRetry={reload} title={error.status === 404 ? "Черновик не найден" : undefined} />
      </>
    );
  }
  if (!p) return null;
  // A new document is edited on «Новый документ»; a draft of another document opens on its own page.
  if (p.operation === "create") return <Navigate to={`/documents/new?draft=${encodeURIComponent(p.id)}`} replace />;
  if (p.document_id !== documentId) return <Navigate to={documentEditHref(p.document_id, p.id)} replace />;
  const proposalLink = (
    <Link to={`/proposals/${encodeURIComponent(p.id)}`} className="text-link">
      Открыть предложение
    </Link>
  );
  const head = <EditHead documentId={p.document_id} title={p.document_title} />;
  if (!p.can_edit) {
    return (
      <>
        {head}
        <Notice tone="warning">
          <p>
            <strong>Черновик больше нельзя редактировать</strong>: статус предложения — «{PROPOSAL_STATUS_LABEL[p.status]}».
            Дальнейшие шаги выполняются на странице предложения.
          </p>
          {proposalLink}
        </Notice>
      </>
    );
  }
  if (!p.document_fields) {
    return (
      <>
        {head}
        <Notice tone="warning">
          <p>
            Метаданные этого черновика форма прочитать не может. Его можно продолжить в исходном тексте (YAML и Markdown).
          </p>
          <p>
            <Link to={rawEditorHref(p.document_id, p.id)} className="text-link">
              Открыть исходный текст черновика
            </Link>
          </p>
          {proposalLink}
        </Notice>
      </>
    );
  }
  const change = changeTargetOf(p.document_fields, p.document_id, p.base_revision, p.document_path);
  const initial = fieldsFromView(p.document_fields, p.document_id, p.document_path, p.reason, p.origin);
  return (
    <>
      {head}
      <DocumentEditor template={null} initial={initial} draft={p} change={change} />
    </>
  );
}
