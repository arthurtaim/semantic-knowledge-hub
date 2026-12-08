import type {
  AiDraftResponse,
  DocType,
  DocumentEditFields,
  DocumentImportance,
  DocumentTemplateInfo,
  NewDocumentView,
  NewDocumentMetadata,
  NewDocumentStatus,
  ProposalDetail,
  ProposalOrigin,
} from "../api/types";
import { isImportance } from "./importance";
import { NEW_DOCUMENT_STATUSES, TYPE_ORDER } from "./labels";

/** Heading text used in the body until the author enters a title. */
export const TITLE_PLACEHOLDER = "Название документа";
/** How the server stores an unknown owner (never invented). */
export const UNASSIGNED_OWNER = "unassigned";

/** Form state of the new-document editor. Lists are kept as typed (comma-separated) until they are sent. */
export interface EditorFields {
  /** Empty until the server allocates the ID at the first save (unless `manualId`). */
  id: string;
  /** The author chose to set the ID by hand (e.g. migrating a document with a known ID); default: the server. */
  manualId: boolean;
  title: string;
  status: NewDocumentStatus;
  owner: string;
  tags: string;
  relatedIds: string;
  sourceRefs: string;
  summary: string;
  path: string;
  /** false: the path follows the ID (`<dir>/<ID>.md`); true: the author edited it. */
  pathEdited: boolean;
  reason: string;
  body: string;
  origin: ProposalOrigin;
  /** Section of a BLANK document (no template), chosen by the author; null when a template decides it. */
  type: DocType | null;
  /**
   * The importance level the PERSON chose (lib/importance.ts); null — «Не определён». A new document starts without
   * one; a draft saves without one; «Отправить на ревью» asks for one. Never filled by a template or the AI.
   */
  importance: DocumentImportance | null;
}

/** Splits a comma/newline separated list, trims items and drops empty and duplicate ones. */
export function splitList(text: string): string[] {
  const items = text
    .split(/[,\n]/)
    .map((item) => item.trim())
    .filter(Boolean);
  return [...new Set(items)];
}

export function joinList(items: readonly string[]): string {
  return items.join(", ");
}

export function directoryOf(path: string): string {
  const index = path.lastIndexOf("/");
  return index >= 0 ? path.slice(0, index) : "";
}

/** Repository path that follows the document ID: `<dir>/<ID>.md`. */
export function autoPath(dir: string, id: string): string {
  return `${dir ? `${dir}/` : ""}${id.trim()}.md`;
}

export function headingFor(title: string): string {
  return `# ${title.trim() || TITLE_PLACEHOLDER}`;
}

/** Keeps the `# Title` heading in sync with the title field while the author has not changed the heading. */
export function retitleBody(body: string, previousTitle: string, nextTitle: string): string {
  const newline = body.indexOf("\n");
  const first = newline === -1 ? body : body.slice(0, newline);
  if (first.trimEnd() !== headingFor(previousTitle)) return body;
  return headingFor(nextTitle) + (newline === -1 ? "" : body.slice(newline));
}

function withTrailingNewline(text: string): string {
  return text.endsWith("\n") ? text : `${text}\n`;
}

/** The path that follows the ID; empty while the server has not allocated the ID yet. */
export function followingPath(dir: string, id: string): string {
  return id.trim() ? autoPath(dir, id) : "";
}

/**
 * Initial form of a manually written document: template tags and the section skeleton. The ID (and the path that
 * follows it) is allocated by the server at the first save; `owner` defaults to the current user and is optional
 * (empty → stored as `unassigned`).
 */
export function fieldsFromTemplate(template: DocumentTemplateInfo, owner = ""): EditorFields {
  return {
    id: "",
    manualId: false,
    title: "",
    status: "draft",
    owner,
    tags: joinList(template.default_tags),
    relatedIds: "",
    sourceRefs: "",
    summary: "",
    path: "",
    pathEdited: false,
    reason: "",
    body: `${headingFor("")}\n\n${withTrailingNewline(template.skeleton.trim())}`,
    origin: "manual",
    type: null,
    importance: null,
  };
}

/**
 * «Пустой документ»: no template, no required sections — only the `# Title` heading to start writing under. The
 * server allocates the `SEM-DOC-NNN` ID at the first save; the author chose the section (`type`).
 */
export function fieldsFromBlank(title: string, type: DocType, owner = ""): EditorFields {
  return {
    id: "",
    manualId: false,
    title: title.trim(),
    status: "draft",
    owner,
    tags: "",
    relatedIds: "",
    sourceRefs: "",
    summary: "",
    path: "",
    pathEdited: false,
    reason: "",
    body: `${headingFor(title)}\n\n`,
    origin: "manual",
    type,
    importance: null,
  };
}

export interface AiInput {
  title: string;
  request: string;
  relatedIds: string[];
}

/** Initial form after an AI suggestion: the suggested body, related documents it relied on, origin `ai_suggestion`. */
export function fieldsFromAi(
  template: DocumentTemplateInfo,
  result: AiDraftResponse,
  input: AiInput,
  owner = "",
): EditorFields {
  return {
    ...fieldsFromTemplate(template, owner),
    title: input.title.trim(),
    body: withTrailingNewline(result.body),
    relatedIds: joinList([...new Set([...input.relatedIds, ...result.suggested_related_ids])]),
    reason: input.request.trim().slice(0, 2000),
    origin: "ai_suggestion",
  };
}

function text(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  return "";
}

function list(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item) => typeof item === "string" || typeof item === "number").map(String)
    : [];
}

/** Form state of a stored `create` proposal (`new_document` view); null when the server could not parse it. */
export function fieldsFromProposal(p: ProposalDetail): EditorFields | null {
  if (!p.new_document) return null;
  const meta = p.new_document.metadata;
  const status = (NEW_DOCUMENT_STATUSES as string[]).includes(text(meta.status))
    ? (text(meta.status) as NewDocumentStatus)
    : "draft";
  const id = text(meta.id) || p.document_id;
  const path = p.document_path;
  const owner = text(meta.owner);
  const type = text(meta.type);
  return {
    id,
    manualId: false,
    title: text(meta.title) || p.document_title,
    status,
    owner: owner === UNASSIGNED_OWNER ? "" : owner,
    tags: joinList(list(meta.tags)),
    relatedIds: joinList(list(meta.related_ids)),
    sourceRefs: joinList(list(meta.source_refs)),
    summary: text(meta.summary),
    path,
    pathEdited: path !== autoPath(directoryOf(path), id),
    reason: p.reason,
    body: p.new_document.body,
    origin: p.origin,
    // A template draft takes the template's type; a draft without one keeps (and may change) its own section.
    type: !p.template_id && (TYPE_ORDER as string[]).includes(type) ? (type as DocType) : null,
    // Only the four exact values; anything else is «Не определён» (the server reports an invalid one).
    importance: isImportance(meta.importance) ? meta.importance : null,
  };
}

export function toMetadata(fields: EditorFields): NewDocumentMetadata {
  return {
    id: fields.id.trim(),
    title: fields.title.trim(),
    status: fields.status,
    owner: fields.owner.trim(),
    tags: splitList(fields.tags),
    related_ids: splitList(fields.relatedIds),
    source_refs: splitList(fields.sourceRefs),
    summary: fields.summary.trim() || null,
    ...(fields.type ? { type: fields.type } : {}),
    // Sent only when chosen: without it the server writes no `importance:` line (and drops a previous one).
    ...(fields.importance ? { importance: fields.importance } : {}),
  };
}

// --- the unified editor for an EXISTING document (docs/UNIFIED_DOCUMENT_EDITOR.md) ----------------------------------

/** The raw editor (YAML + Markdown) of a document or of a stored change draft: the escape hatch for what the form
 * does not show. */
export function rawEditorHref(documentId: string, draftId?: string | null): string {
  return draftId
    ? `/proposals/new?edit=${encodeURIComponent(draftId)}&raw=1`
    : `/proposals/new?document=${encodeURIComponent(documentId)}&raw=1`;
}

/** Where an existing document is edited (the unified editor); `draftId` resumes a stored change draft. */
export function documentEditHref(documentId: string, draftId?: string | null): string {
  const base = `/documents/${encodeURIComponent(documentId)}/edit`;
  return draftId ? `${base}?draft=${encodeURIComponent(draftId)}` : base;
}

/** What the editor shows about an existing document but does not edit (a rename or a status change is its own step). */
export interface ChangeTarget {
  documentId: string;
  /** The revision the change is based on (the draft's base revision once it is saved). */
  baseRevision: string;
  path: string;
  /** The document's status, type and template as written in the file (shown, never changed by the form). */
  status: string;
  type: string;
  template: string | null;
  templateVersion: string | null;
}

/** The target of an existing document's form (the start view or a stored change draft's form). */
export function changeTargetOf(view: NewDocumentView, documentId: string, baseRevision: string, path: string): ChangeTarget {
  const meta = view.metadata;
  return {
    documentId,
    baseRevision,
    path,
    status: text(meta.status),
    type: text(meta.type),
    template: text(meta.template) || null,
    templateVersion: text(meta.template_version) || null,
  };
}

/** Form state of an existing document (or of a stored change draft) from its parsed file. */
export function fieldsFromView(view: NewDocumentView, documentId: string, path: string, reason = "", origin: ProposalOrigin = "manual"): EditorFields {
  const meta = view.metadata;
  const owner = text(meta.owner);
  const type = text(meta.type);
  return {
    id: documentId,
    manualId: false,
    title: text(meta.title),
    // shown from the ChangeTarget; the form never sends a status for an existing document
    status: "draft",
    owner: owner === UNASSIGNED_OWNER ? "" : owner,
    tags: joinList(list(meta.tags)),
    relatedIds: joinList(list(meta.related_ids)),
    sourceRefs: joinList(list(meta.source_refs)),
    summary: text(meta.summary),
    path,
    pathEdited: false,
    reason,
    body: view.body,
    origin,
    type: (TYPE_ORDER as string[]).includes(type) ? (type as DocType) : null,
    importance: isImportance(meta.importance) ? meta.importance : null,
  };
}

function editValues(fields: EditorFields): Required<DocumentEditFields> {
  return {
    title: fields.title.trim(),
    owner: fields.owner.trim(),
    tags: splitList(fields.tags),
    related_ids: splitList(fields.relatedIds),
    source_refs: splitList(fields.sourceRefs),
    summary: fields.summary.trim() || null,
    importance: fields.importance,
  };
}

/**
 * The unified editor's fields to send for an existing document: ONLY those that differ from `base` — the form as it
 * was read from the file the server applies the change to (the document, or the saved draft). The form shows some YAML
 * values only approximately (a comma inside a source, duplicate tags, an invalid level), so an untouched field is never
 * sent and never rewritten (docs/UNIFIED_DOCUMENT_EDITOR.md).
 */
export function toEditFields(fields: EditorFields, base: EditorFields): DocumentEditFields {
  const now = editValues(fields);
  const was = editValues(base);
  const changed: DocumentEditFields = {};
  for (const key of Object.keys(now) as (keyof DocumentEditFields)[]) {
    if (JSON.stringify(now[key]) !== JSON.stringify(was[key])) Object.assign(changed, { [key]: now[key] });
  }
  return changed;
}

