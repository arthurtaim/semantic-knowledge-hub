import type {
  ActualityChangeRequest,
  ActualityView,
  CandidatePage,
  CandidateReview,
  DecisionHistory,
  DiscoveryRun,
  DiscoveryStatus,
  EntityDetail,
  ExtensionsResponse,
  EntityDiagnostics,
  EntityOntology,
  EntityPage,
  EntityPath,
  EntitySubgraph,
  OnboardingBatch,
  PromotionPreview,
  PromotionResult,
  RelationCandidateDetail,
  OnboardingBatchListItem,
  OnboardingCapabilities,
  OnboardingConfirmResult,
  OnboardingItemDetail,
  OnboardingItemPatch,
  OnboardingPreview,
  OnboardingSuggestResult,
  OnboardingAcceptRequest,
  OnboardingAcceptResult,
  OnboardingAiMode,
  OnboardingAiRun,
  OnboardingPreviewGraph,
  OnboardingSemanticView,
  OnboardingImportanceRequest,
  OnboardingImportanceResult,
  BatchCheck,
  BatchMemberEditRequest,
  BatchMemberEditResult,
  ProposalBatch,
  ProposalBatchListItem,
  AiDraftRequest,
  AiDraftResponse,
  AiMode,
  AiProposal,
  AiProposalRequest,
  AskRequest,
  AskResponse,
  AskStreamEvent,
  AskStreamRetrievalStep,
  WorkflowStepState,
  WorkflowTask,
  AssistantAttachment,
  AssistantSkill,
  ConversationList,
  StoredConversation,
  AuthoringCheckRequest,
  AuthoringCheckResponse,
  BlankDocumentInfo,
  DocumentTemplateApply,
  FreshnessConfirmRequest,
  ImpactPreview,
  QualityDecision,
  QualityReview,
  QualityReviewRun,
  QualityReviewState,
  ImportanceChangeRequest,
  DraftTemplateApply,
  TemplateApplyPreview,
  ChangeDraftUpdate,
  CorporatePage,
  DocumentActuality,
  DocumentDetail,
  DocumentEditCheckRequest,
  DocumentEditStart,
  DocumentFacets,
  DocumentPage,
  DocumentPublicationStatus,
  DocumentSort,
  DocumentTemplateInfo,
  DocumentTree,
  DocumentLinks,
  DocumentTypeInfo,
  DiscoveryFeedbackResponse,
  DiscoveryPurgeResponse,
  DiscoveryStats,
  DiscoveryVerdict,
  DraftCreate,
  GraphDiagnostics,
  GraphLegend,
  GraphPath,
  ImportCreateRequest,
  ImportPreview,
  ImportPreviewRequest,
  IntegrationsResponse,
  LinkDiagnostic,
  LinkSuggestion,
  LoadIssue,
  NewDocumentDraftCreate,
  NewDocumentDraftUpdate,
  ProposalDetail,
  ProposalList,
  ProposalStatus,
  PublicationJobDetail,
  PublicationJobList,
  SearchResponse,
  SearchScope,
  SessionResponse,
  StagingItem,
  Subgraph,
  SuggestResponse,
  StudioActivation,
  StudioCheck,
  StudioOptions,
  StudioSaveResult,
  StudioState,
  SyncStatus,
  TemplateComparison,
  TemplateSpec,
  TemplateDetail,
  TemplateSummary,
  ToolStepInfo,
  AssigneeRef,
  DependencyCreate,
  ProjectCreate,
  ProjectMembers,
  ProjectStatus,
  ProjectUpdate,
  ScheduleApplyRequest,
  ScheduleApplyResult,
  SchedulePreview,
  SchedulePreviewRequest,
  TaskArchiveResult,
  TaskCreate,
  TaskDependencies,
  TaskUpdate,
  WorkActivityPage,
  WorkCapabilities,
  WorkDependency,
  WorkGantt,
  WorkProject,
  WorkProjectList,
  WorkTask,
  WorkTaskPage,
  WorkTaskQuery,
  TaskLink,
  TaskLinkCreate,
  TaskLinks,
  ProjectDocuments,
  DocumentTasks,
  WorkPlanCreate,
  WorkChangeApply,
  WorkChangeApplyResult,
  WorkChangeProposal,
  WorkProposal,
  WorkProposalApply,
  WorkProposalApplyResult,
  WorkProposalEdits,
} from "./types";
import { browserId } from "../lib/browserId";

const TIMEOUT_MS = 30_000;
/** An AI draft may take minutes with the Claude Code CLI provider (the backend bounds it as well). */
const AI_DRAFT_TIMEOUT_MS = 300_000;
/** Uploading up to 20 MB and extracting its text (the server bounds extraction at 20 s). */
const ATTACHMENT_TIMEOUT_MS = 120_000;
/** The answer stream has no total timeout: it is aborted only when no data arrives for this long. */
const STREAM_IDLE_TIMEOUT_MS = 330_000;
/** A single NDJSON line larger than this is treated as a broken stream (bounded memory). */
const STREAM_MAX_LINE_CHARS = 2_000_000;

/** Structured error from the API: `{code, message, request_id}` (docs/API_CONTRACTS.md §5). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: Record<string, unknown>;

  constructor(status: number, code: string, message: string, requestId: string | null, details = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

/** The user cancelled the request (an aborted caller signal). */
export function cancelledError(): ApiError {
  return new ApiError(0, "cancelled", "Запрос отменён.", null);
}

export function isCancelled(error: unknown): boolean {
  return error instanceof ApiError && error.code === "cancelled";
}

interface RequestOptions extends Omit<RequestInit, "signal" | "headers"> {
  headers?: Record<string, string>;
  /** Aborts the request when the whole response has not arrived in time (default 30 s). */
  timeoutMs?: number;
  /** Caller cancellation (e.g. an «Отменить» button): rejects with ApiError `cancelled`. */
  signal?: AbortSignal;
}

/**
 * An internal AbortController that fires on the caller's signal or on a timer.
 * `timedOut` tells a timeout apart from a user cancellation.
 */
function linkedAbort(signal: AbortSignal | undefined, timeoutMs: number) {
  const controller = new AbortController();
  const state = { timedOut: false };
  let timer: ReturnType<typeof setTimeout> | undefined;
  const arm = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      state.timedOut = true;
      controller.abort();
    }, timeoutMs);
  };
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort);
  arm();
  return {
    signal: controller.signal,
    state,
    /** Restarts the timer (idle timeout between stream chunks). */
    arm,
    dispose: () => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
    },
  };
}

function parseJson(text: string): unknown {
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function httpError(response: Response, body: unknown): ApiError {
  const err = (body ?? {}) as { code?: string; message?: string; request_id?: string; details?: object };
  return new ApiError(
    response.status,
    err.code ?? "http_error",
    err.message ?? `Ошибка сервера (HTTP ${response.status}).`,
    err.request_id ?? response.headers.get("X-Request-ID"),
    err.details ?? {},
  );
}

/** The core request helper (headers, timeout, cancellation, `ApiError`); optional extensions call their routes through it. */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { timeoutMs = TIMEOUT_MS, signal, headers: extraHeaders, ...init } = options;
  if (signal?.aborted) throw cancelledError();
  const abort = linkedAbort(signal, timeoutMs);
  const headers: Record<string, string> = { Accept: "application/json", "X-SKH-Client": "web" };
  // The assistant's chat history is kept per user AND browser (docs/API_CONTRACTS.md v0.7).
  if (path.startsWith("/assistant/")) headers["X-SKH-Browser"] = browserId();
  // FormData sets its own multipart Content-Type with the boundary.
  if (init.body !== undefined && !(init.body instanceof FormData)) headers["Content-Type"] = "application/json";
  let response: Response;
  let text: string;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      headers: { ...headers, ...extraHeaders },
      signal: abort.signal,
      credentials: "same-origin",
    });
    text = await response.text();
  } catch {
    if (signal?.aborted) throw cancelledError();
    throw new ApiError(
      0,
      abort.state.timedOut ? "timeout" : "network_error",
      abort.state.timedOut
        ? "Сервер не ответил вовремя. Повторите попытку."
        : "Нет связи с сервером приложения. Проверьте, что backend запущен.",
      null,
    );
  } finally {
    abort.dispose();
  }
  const body = parseJson(text);
  if (!response.ok) throw httpError(response, body);
  return body as T;
}

export interface AskStreamOptions {
  /** Aborting it cancels the generation on the server; the promise rejects with ApiError `cancelled`. */
  signal?: AbortSignal;
  /** Called for every event in order, including the terminal `final`/`error` event. */
  onEvent?: (event: AskStreamEvent) => void;
  /** Abort when no data arrives for this long (default 330 s). */
  idleTimeoutMs?: number;
}

function invalidStream(requestId: string | null): ApiError {
  return new ApiError(502, "invalid_stream", "Сервер прислал повреждённый ответ. Повторите запрос.", requestId);
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Parses one NDJSON line; unknown event types are skipped (null) for forward compatibility. */
function parseStreamEvent(line: string, requestId: string | null): AskStreamEvent | null {
  const value = parseJson(line);
  if (!isRecord(value) || typeof value.type !== "string") throw invalidStream(requestId);
  switch (value.type) {
    case "status":
      if (value.stage !== "retrieving" && value.stage !== "generating" && value.stage !== "validating") return null;
      return {
        type: "status",
        stage: value.stage,
        passages: typeof value.passages === "number" ? value.passages : undefined,
        provider: typeof value.provider === "string" ? (value.provider as AiMode) : undefined,
        // M5.7: the model round of a tool loop (each round starts a new preliminary text).
        round: typeof value.round === "number" ? value.round : undefined,
        // Adaptive RAG: an unknown step is ignored (forward compatibility), never an error.
        step: ["rewriting", "assessing", "external"].includes(value.step as string)
          ? (value.step as AskStreamRetrievalStep)
          : undefined,
      };
    // M5.7: the backend runs an allowlisted tool for the model / reports how it ended (no payloads). A malformed
    // tool event is skipped like an unknown one: it only feeds a progress line, never the answer.
    case "tool_call":
      if (typeof value.tool !== "string" || typeof value.call_id !== "string") return null;
      return {
        type: "tool_call",
        call_id: value.call_id,
        round: typeof value.round === "number" ? value.round : 1,
        tool: value.tool,
        operation: typeof value.operation === "string" ? value.operation : null,
      };
    case "tool_result":
      if (typeof value.call_id !== "string" || !isRecord(value.step)) return null;
      return { type: "tool_result", call_id: value.call_id, step: value.step as unknown as ToolStepInfo };
    case "delta":
      if (typeof value.text !== "string") throw invalidStream(requestId);
      return { type: "delta", text: value.text };
    case "final": {
      const response = value.response;
      if (!isRecord(response) || typeof response.answer !== "string" || !Array.isArray(response.citations)) {
        throw invalidStream(requestId);
      }
      return { type: "final", response: response as unknown as AskResponse };
    }
    case "error":
      return {
        type: "error",
        code: typeof value.code === "string" ? value.code : "ai_upstream_error",
        message: typeof value.message === "string" ? value.message : "Не удалось получить ответ ассистента.",
        status: typeof value.status === "number" ? value.status : 502,
      };
    // M13: the progress of a workflow skill (no payloads). A malformed event only feeds the progress track: skipped.
    case "workflow_started": {
      const workflow = value.workflow;
      if (!isRecord(workflow) || !Array.isArray(workflow.plan)) return null;
      const steps = workflow.plan
        .filter((step): step is Record<string, unknown> => isRecord(step) && typeof step.id === "string" && isTask(step.task))
        .map((step) => ({ id: step.id as string, task: step.task as WorkflowTask }));
      return { type: "workflow_started", skill_id: typeof workflow.skill_id === "string" ? workflow.skill_id : "", steps };
    }
    case "step_started":
    case "step_completed":
    case "step_failed": {
      const step = value.step;
      if (!isRecord(step) || typeof step.id !== "string" || !isTask(step.task)) return null;
      const state = typeof step.state === "string" ? (step.state as WorkflowStepState) : undefined;
      return { type: value.type, step: { id: step.id, task: step.task, state } };
    }
    case "evidence_checked":
      return {
        type: "evidence_checked",
        kept: typeof value.kept === "number" ? value.kept : 0,
        dropped: typeof value.dropped === "number" ? value.dropped : 0,
        stale: value.stale === true,
      };
    default:
      return null;
  }
}

const WORKFLOW_TASKS: readonly string[] = ["research", "graph_analysis", "knowledge_gaps", "coauthor_outline"];
const isTask = (value: unknown): value is WorkflowTask => typeof value === "string" && WORKFLOW_TASKS.includes(value);

/**
 * POST /api/assistant/ask/stream: reads NDJSON events (status → delta… → final | error) and resolves with the
 * validated AskResponse. Throws ApiError for an HTTP error before the stream, an `error` event, a broken or
 * incomplete stream, a network failure, an idle timeout, or a cancellation (`cancelled`).
 */
async function askStream(payload: AskRequest, options: AskStreamOptions = {}): Promise<AskResponse> {
  const { signal, onEvent, idleTimeoutMs = STREAM_IDLE_TIMEOUT_MS } = options;
  if (signal?.aborted) throw cancelledError();
  const abort = linkedAbort(signal, idleTimeoutMs);
  let requestId: string | null = null;
  const failure = (error: unknown, connecting: boolean): ApiError => {
    if (signal?.aborted) return cancelledError();
    if (error instanceof ApiError) return error;
    if (abort.state.timedOut) {
      return new ApiError(0, "timeout", "Сервер слишком долго не присылал данные — ответ прерван. Повторите запрос.", requestId);
    }
    return new ApiError(
      0,
      "network_error",
      connecting
        ? "Нет связи с сервером приложения. Проверьте, что backend запущен."
        : "Соединение с сервером прервалось до завершения ответа. Повторите запрос.",
      requestId,
    );
  };
  try {
    let response: Response;
    try {
      response = await fetch("/api/assistant/ask/stream", {
        method: "POST",
        headers: {
          Accept: "application/x-ndjson",
          "Content-Type": "application/json",
          "X-SKH-Client": "web",
          // The completed turn is stored in this browser's chat history (with `conversation_id`).
          "X-SKH-Browser": browserId(),
        },
        body: json(payload),
        signal: abort.signal,
        credentials: "same-origin",
      });
      requestId = response.headers.get("X-Request-ID");
      if (!response.ok) throw httpError(response, parseJson(await response.text()));
    } catch (error) {
      throw failure(error, true);
    }
    if (!response.body) throw invalidStream(requestId);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let final: AskResponse | null = null;
    /** Handles one line; returns the validated answer of the terminal `final` event, throws on `error`. */
    const handle = (line: string): AskResponse | null => {
      if (!line.trim()) return null;
      const event = parseStreamEvent(line, requestId);
      if (!event) return null;
      onEvent?.(event);
      if (event.type === "error") throw new ApiError(event.status, event.code, event.message, requestId);
      return event.type === "final" ? event.response : null;
    };
    try {
      while (final === null) {
        const { done, value } = await reader.read();
        if (done) {
          buffer += decoder.decode();
          final = handle(buffer);
          break;
        }
        abort.arm();
        buffer += decoder.decode(value, { stream: true });
        let newline = buffer.indexOf("\n");
        while (newline >= 0 && final === null) {
          const line = buffer.slice(0, newline);
          buffer = buffer.slice(newline + 1);
          final = handle(line);
          newline = buffer.indexOf("\n");
        }
        if (buffer.length > STREAM_MAX_LINE_CHARS) throw invalidStream(requestId);
      }
    } catch (error) {
      throw failure(error, false);
    } finally {
      // Releases the connection after a terminal event or a failure; a no-op on a finished stream.
      reader.cancel().catch(() => undefined);
    }
    if (final === null) {
      throw new ApiError(0, "stream_incomplete", "Ответ сервера оборвался до завершения. Повторите запрос.", requestId);
    }
    return final;
  } finally {
    abort.dispose();
  }
}

export function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

const json = (value: unknown): string => JSON.stringify(value);

/** M6 task list filters → query string (lists become comma-separated, booleans "true"/"false"). */
function workTaskQuery(params: WorkTaskQuery): string {
  const flat: Record<string, string | number | undefined> = {};
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) flat[key] = value.length ? value.join(",") : undefined;
    else if (typeof value === "boolean") flat[key] = value ? "true" : "false";
    else flat[key] = value as string | number;
  }
  return query(flat);
}

export const seg = (value: string): string => encodeURIComponent(value);

export interface DocumentListParams {
  query?: string;
  type?: string;
  status?: string;
  owner?: string;
  source?: string;
  tag?: string;
  sort?: DocumentSort;
  page?: number;
  size?: number;
  /** `t1`…`t4` and `none` («Не определён»), comma-separated. */
  importance?: string;
}

export interface TemplateCatalogueParams {
  q?: string;
  status?: string;
  type?: string;
  category?: string;
  label?: string;
}

export interface GraphOverviewParams {
  limit?: number;
  /** Comma-separated values (the backend accepts CSV); empty means "all". */
  kind?: string;
  relation?: string;
  status?: string;
  type?: string;
  q?: string;
  deprecated?: boolean;
}

export interface GraphNeighbourParams {
  depth?: 1 | 2;
  direction?: "both" | "out" | "in";
  relation?: string;
  limit?: number;
  cursor?: number;
}

export const api = {
  session: () => request<SessionResponse>("/session"),
  integrations: () => request<IntegrationsResponse>("/integrations/status"),
  /** Optional backend modules and the UI slots they serve; read once and cached by src/extensions/useExtensions.ts. */
  extensions: () => request<ExtensionsResponse>("/extensions"),
  documents: (params: DocumentListParams = {}) => request<DocumentPage>(`/documents${query({ ...params })}`),
  document: (id: string) => request<DocumentDetail>(`/documents/${encodeURIComponent(id)}`),
  /** «Документы» v2: sections → groups → documents of the whole visible base, with attention counts. */
  documentTree: () => request<DocumentTree>("/documents/tree"),
  facets: () => request<DocumentFacets>("/knowledge/facets"),
  indexStatus: () => request<SyncStatus>("/index/status"),
  syncIndex: () => request<SyncStatus>("/index/sync", { method: "POST" }),
  issues: () => request<LoadIssue[]>("/knowledge/issues"),
  /** GET /api/search: ranked passages (title, ID, section, status); the composer's «@» uses it. */
  search: (params: { q: string; source?: SearchScope[]; limit?: number }, options: { signal?: AbortSignal } = {}) =>
    request<SearchResponse>(
      `/search${query({ q: params.q, source: params.source?.join(","), limit: params.limit })}`,
      { signal: options.signal },
    ),
  ask: (payload: AskRequest) => request<AskResponse>("/assistant/ask", { method: "POST", body: json(payload) }),
  /** Streaming variant of `ask` (NDJSON); works with every provider — mock sends only status + final. */
  askStream,

  // --- UI v2: assistant skills and conversation attachments ---
  /** The skill registry with availability in the current AI mode (never hard-code the list). */
  assistantSkills: () => request<AssistantSkill[]>("/assistant/skills"),
  /**
   * Attaches a file to one conversation. Resolves with `status: "ready"` or `status: "error"` + `error_code`
   * (unsupported_type, too_large, limit_reached, unreadable); throws ApiError for 422/503.
   */
  uploadAttachment: (conversationId: string, file: Blob, name?: string, options: { signal?: AbortSignal } = {}) => {
    const form = new FormData();
    form.append("conversation_id", conversationId); // before the file: read even when the file is too large
    form.append("file", file, name ?? (file instanceof File ? file.name : "file"));
    return request<AssistantAttachment>("/assistant/attachments", {
      method: "POST",
      body: form,
      timeoutMs: ATTACHMENT_TIMEOUT_MS,
      signal: options.signal,
    });
  },
  /** Idempotent: also succeeds for an attachment that already expired or was never stored. */
  deleteAttachment: (id: string) =>
    request<null>(`/assistant/attachments/${encodeURIComponent(id)}`, { method: "DELETE" }),
  // --- chat history (v0.7): this user's conversations in THIS browser (X-SKH-Browser) ---
  /** Newest first. `origin`/`document_id`: the document panel looks up its document's latest conversation. */
  conversations: (params: { limit?: number; origin?: "dialog" | "document"; document_id?: string } = {}) =>
    request<ConversationList>(`/assistant/conversations${query({ ...params })}`),
  /** The stored turns, re-checked for the reader; 404 `conversation_not_found` (unknown, another browser). */
  conversation: (id: string) => request<StoredConversation>(`/assistant/conversations/${encodeURIComponent(id)}`),
  /** Idempotent; the conversation's files are deleted with it. */
  deleteConversation: (id: string) =>
    request<null>(`/assistant/conversations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** «Очистить историю»: every conversation of this browser. */
  clearConversations: () => request<{ deleted: number }>("/assistant/conversations", { method: "DELETE" }),
  corporatePage: (id: string) => request<CorporatePage>(`/corporate/pages/${encodeURIComponent(id)}`),
  /** `exclude_own`: not the caller's own proposals (the «Ревью» list); `open_only`: only open ones (API v0.4). */
  drafts: (params: { status?: ProposalStatus; document_id?: string; exclude_own?: boolean; open_only?: boolean } = {}) =>
    request<ProposalList>(
      `/drafts${query({
        status: params.status,
        document_id: params.document_id,
        exclude_own: params.exclude_own ? "true" : undefined,
        open_only: params.open_only ? "true" : undefined,
      })}`,
    ),
  draft: (id: string) => request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}`),
  createDraft: (payload: DraftCreate) => request<ProposalDetail>("/drafts", { method: "POST", body: json(payload) }),
  rejectDraft: (id: string, comment?: string) =>
    request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}/reject`, {
      method: "POST",
      body: json({ comment: comment || null }),
    }),
  markReady: (id: string) => request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}/mark-ready`, { method: "POST" }),
  /** Creates the GitLab branch, commit and MR. Idempotent and retry-safe on the server. */
  submitDraft: (id: string) => request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}/submit`, { method: "POST" }),
  /** Asks GitLab for the MR state; only GitLab can move a proposal to "merged". */
  refreshDraftStatus: (id: string) =>
    request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}/refresh-status`, { method: "POST" }),
  suggestDraft: (payload: { document_id: string; base_revision: string; instruction: string }) =>
    request<SuggestResponse>("/drafts/suggest", { method: "POST", body: json(payload) }),
  /** Saves an editable draft; `expected_version` guards against lost updates (409 `draft_modified`). */
  saveDraft: (id: string, payload: NewDocumentDraftUpdate | ChangeDraftUpdate) =>
    request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}`, { method: "PUT", body: json(payload) }),
  deleteDraft: (id: string) => request<null>(`/drafts/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // --- authoring of new documents ---
  /** Templates for new documents; `includeHidden` also returns unlisted ones (to reopen their drafts). */
  templates: (includeHidden = false) =>
    request<DocumentTemplateInfo[]>(`/authoring/templates${includeHidden ? "?include_hidden=true" : ""}`),
  /** The unified editor: the form of an existing document's current revision (docs/UNIFIED_DOCUMENT_EDITOR.md). */
  documentEditView: (id: string) => request<DocumentEditStart>(`/documents/${encodeURIComponent(id)}/edit-view`),
  /** The unified editor's live check of a change: the proposed file, validation and preview; stores nothing. */
  checkDocumentEdit: (payload: DocumentEditCheckRequest) =>
    request<AuthoringCheckResponse>("/drafts/check-edit", { method: "POST", body: json(payload) }),
  /** Stateless validation + safe preview of a new document; stores nothing. */
  checkNewDocument: (payload: AuthoringCheckRequest) =>
    request<AuthoringCheckResponse>("/authoring/check", { method: "POST", body: json(payload) }),
  /**
   * A text suggestion only (503 `ai_authoring_unavailable` when AI is off). Long timeout: a Claude Code CLI run
   * may take minutes; `signal` lets the user cancel (ApiError `cancelled`).
   */
  aiDraft: (payload: AiDraftRequest, options: { signal?: AbortSignal } = {}) =>
    request<AiDraftResponse>("/authoring/ai-draft", {
      method: "POST",
      body: json(payload),
      timeoutMs: AI_DRAFT_TIMEOUT_MS,
      signal: options.signal,
    }),
  /** Persists a draft of a NEW document (proposal with operation=create). 409 when the ID/path is taken. */
  createNewDocumentDraft: (payload: NewDocumentDraftCreate) =>
    request<ProposalDetail>("/authoring/drafts", { method: "POST", body: json(payload) }),
  /** «Пустой документ»: the ID prefix, a preview of the next ID / path and the default section. */
  blankDocument: () => request<BlankDocumentInfo>("/authoring/blank"),
  /** «Применить шаблон» to a draft: the result as a diff (nothing stored). */
  previewDraftTemplate: (id: string, templateId: string) =>
    request<TemplateApplyPreview>(`/drafts/${encodeURIComponent(id)}/apply-template/preview`, {
      method: "POST",
      body: json({ template_id: templateId }),
    }),
  /** Pins the template and updates the draft; 409 `draft_modified` / `template_version_changed` when stale. */
  applyDraftTemplate: (id: string, payload: DraftTemplateApply) =>
    request<ProposalDetail>(`/drafts/${encodeURIComponent(id)}/apply-template`, { method: "POST", body: json(payload) }),
  /** «Применить шаблон» to an indexed document: the result as a diff (nothing stored). */
  previewDocumentTemplate: (documentId: string, templateId: string) =>
    request<TemplateApplyPreview>(`/documents/${encodeURIComponent(documentId)}/apply-template/preview`, {
      method: "POST",
      body: json({ template_id: templateId }),
    }),
  /** A change PROPOSAL (the document itself never changes here); 409 `revision_conflict` when stale. */
  applyDocumentTemplate: (documentId: string, payload: DocumentTemplateApply) =>
    request<ProposalDetail>(`/documents/${encodeURIComponent(documentId)}/apply-template`, {
      method: "POST",
      body: json(payload),
    }),
  /**
   * «Подтвердить проверку» (M12-G1): a change proposal for ONLY the `reviewed_at` line of the revision the person
   * read; 409 `revision_conflict` / `freshness_policy_changed` when stale. The document itself never changes here.
   */
  confirmFreshness: (documentId: string, payload: FreshnessConfirmRequest) =>
    request<ProposalDetail>(`/documents/${encodeURIComponent(documentId)}/freshness/confirm`, {
      method: "POST",
      body: json(payload),
    }),
  /**
   * «Посмотреть влияние» (M12-G2): what a change proposal may affect — read-only, nothing is written. 409
   * `impact_stale_revision` once the document moved past the proposal's base.
   */
  draftImpact: (draftId: string, depth: 1 | 2 = 1) =>
    request<ImpactPreview>(`/drafts/${encodeURIComponent(draftId)}/impact${depth === 2 ? "?depth=2" : ""}`),
  /**
   * «Проверка качества» (M12-G3): the state (model availability, the reader's latest review) and a run — for a document
   * at its revision (409 `quality_review_stale_revision` once it moved) or for a change proposal's text. Nothing is
   * written to a document.
   */
  qualityReviewState: (target: "document" | "draft", id: string) =>
    request<QualityReviewState>(`/${target === "document" ? "documents" : "drafts"}/${encodeURIComponent(id)}/quality-review`),
  runQualityReview: (target: "document" | "draft", id: string, payload: QualityReviewRun) =>
    request<QualityReview>(`/${target === "document" ? "documents" : "drafts"}/${encodeURIComponent(id)}/quality-review`, {
      method: "POST",
      body: json(payload),
    }),
  /** A person's decision on one finding; 409 `quality_review_stale` once the subject moved. Nothing else is written. */
  decideQualityFinding: (reviewId: string, findingId: string, decision: QualityDecision) =>
    request<QualityReview>(
      `/quality-reviews/${encodeURIComponent(reviewId)}/findings/${encodeURIComponent(findingId)}/decision`,
      { method: "POST", body: json({ decision }) },
    ),
  /** «Актуальность»: the analyst's assessment of the reader's revision, its history and whether the reader may change it. */
  documentActuality: (documentId: string) => request<ActualityView>(`/documents/${encodeURIComponent(documentId)}/actuality`),
  /**
   * Change «Актуальность» directly — no proposal, no MR, no new revision. 409 `revision_conflict` (the document moved),
   * 409 `actuality_conflict` (someone changed it since `expected_version`), 422 `actuality_comment_required`.
   */
  setDocumentActuality: (documentId: string, payload: ActualityChangeRequest) =>
    request<DocumentActuality>(`/documents/${encodeURIComponent(documentId)}/actuality`, {
      method: "PUT",
      body: json(payload),
    }),
  /** «Изменить важность»: a change proposal for ONLY the `importance` line; the document itself never changes here. */
  proposeImportance: (documentId: string, payload: ImportanceChangeRequest) =>
    request<ProposalDetail>(`/documents/${encodeURIComponent(documentId)}/importance`, {
      method: "POST",
      body: json(payload),
    }),

  // --- publication to Confluence (M5) ---
  documentPublication: (id: string) =>
    request<DocumentPublicationStatus>(`/documents/${encodeURIComponent(id)}/publication`),
  /** Creates or reuses the job for the current GitLab revision and runs a dry-run (reads only). */
  preparePublication: (id: string) =>
    request<PublicationJobDetail>(`/documents/${encodeURIComponent(id)}/publication/prepare`, { method: "POST" }),
  publicationJobs: (documentId?: string) =>
    request<PublicationJobList>(`/publications/jobs${query({ document_id: documentId })}`),
  publicationJob: (id: string) => request<PublicationJobDetail>(`/publications/jobs/${encodeURIComponent(id)}`),
  /** Re-checks the preview; read requests only. */
  dryRunPublication: (id: string) =>
    request<PublicationJobDetail>(`/publications/jobs/${encodeURIComponent(id)}/dry-run`, { method: "POST" }),
  /** Writes exactly the previewed change (re-checked first; 409 `plan_changed` on a stale preview). */
  publishPublication: (id: string) =>
    request<PublicationJobDetail>(`/publications/jobs/${encodeURIComponent(id)}/publish`, { method: "POST" }),
  /** Inspects Confluence after an unconfirmed/failed write, then refreshes the preview. Never writes. */
  reconcilePublication: (id: string) =>
    request<PublicationJobDetail>(`/publications/jobs/${encodeURIComponent(id)}/reconcile`, { method: "POST" }),
  /** Human decision: take the manually edited Confluence page as the new baseline. Nothing is written. */
  acknowledgeManualEdit: (id: string) =>
    request<PublicationJobDetail>(`/publications/jobs/${encodeURIComponent(id)}/acknowledge-manual-edit`, {
      method: "POST",
    }),
  /** Recovery after the published page was deleted: forget the mapping (page verified absent), new dry-run. */
  releaseMissingPage: (id: string) =>
    request<PublicationJobDetail>(`/publications/jobs/${encodeURIComponent(id)}/release-missing-page`, {
      method: "POST",
    }),

  // --- knowledge graph (M5.6, read-only and bounded by the server) ---
  graphLegend: () => request<GraphLegend>("/graph/legend"),
  graphOverview: (params: GraphOverviewParams = {}) =>
    request<Subgraph>(
      `/graph/overview${query({ ...params, deprecated: params.deprecated === undefined ? undefined : String(params.deprecated) })}`,
    ),
  /** 404 `graph_node_not_found` for an unknown or not visible node. */
  graphNeighbours: (nodeId: string, params: GraphNeighbourParams = {}) =>
    request<Subgraph>(`/graph/nodes/${encodeURIComponent(nodeId)}/neighbors${query({ ...params })}`),
  graphPath: (source: string, target: string, maxDepth?: number) =>
    request<GraphPath>(`/graph/path${query({ source, target, max_depth: maxDepth })}`),
  /** Evidence graph of one answer; 404 `trace_not_found` once the trace expired or was erased. */
  graphQuery: (traceId: string) => request<Subgraph>(`/graph/query/${encodeURIComponent(traceId)}`),
  graphDiagnostics: () => request<GraphDiagnostics>("/graph/diagnostics"),

  // --- M9 entity graph (read-only; computed from the reader's snapshot) ---
  entityOntology: () => request<EntityOntology>("/entity-graph/ontology"),
  entities: (params: { kind?: string; q?: string; status?: string; cursor?: string; limit?: number; ids?: string; predicate?: string } = {}) =>
    request<EntityPage>(`/entity-graph/entities${query({ ...params })}`),
  entity: (id: string, status?: string) =>
    request<EntityDetail>(`/entity-graph/entities/${encodeURIComponent(id)}${query({ status })}`),
  entityNeighbours: (id: string, params: { depth?: number; predicate?: string; status?: string; limit?: number; cursor?: number } = {}) =>
    request<EntitySubgraph>(`/entity-graph/entities/${encodeURIComponent(id)}/neighbors${query({ ...params })}`),
  entityPath: (source: string, target: string, status?: string, predicate?: string) =>
    request<EntityPath>(`/entity-graph/path${query({ source, target, status, predicate })}`),
  entityDiagnostics: () => request<EntityDiagnostics>("/entity-graph/diagnostics"),

  // --- M10 relationship discovery: candidates are hypotheses; nothing here changes the graph ---
  discoveryStatus: () => request<DiscoveryStatus>("/relationship-discovery/status"),
  discoveryRuns: () => request<DiscoveryRun[]>("/relationship-discovery/runs"),
  discoveryRun: (id: string) => request<DiscoveryRun>(`/relationship-discovery/runs/${seg(id)}`),
  discoveryStart: (payload: { mode: "auto" | "rules" | "model"; document_ids?: string[] }) =>
    request<DiscoveryRun>("/relationship-discovery/runs", { method: "POST", body: json(payload) }),
  discoveryCandidates: (params: { state?: string; document_id?: string } = {}) =>
    request<CandidatePage>(`/relationship-discovery/candidates${query({ ...params })}`),
  discoveryCandidate: (id: string) => request<RelationCandidateDetail>(`/relationship-discovery/candidates/${seg(id)}`),
  discoveryReview: (id: string, payload: CandidateReview) =>
    request<RelationCandidateDetail>(`/relationship-discovery/candidates/${seg(id)}/review`, { method: "POST", body: json(payload) }),
  discoveryPreview: (candidateIds: string[]) =>
    request<PromotionPreview>("/relationship-discovery/candidates/preview-promotion", { method: "POST", body: json({ candidate_ids: candidateIds }) }),
  discoverySubmit: (candidateIds: string[], clientRequestId: string, previewFingerprint: string) =>
    request<PromotionResult>("/relationship-discovery/candidates/submit", {
      method: "POST",
      body: json({ candidate_ids: candidateIds, client_request_id: clientRequestId, preview_fingerprint: previewFingerprint }),
    }),

  // --- discovery memory: optional relevance feedback, erase, operator stats ---
  discoveryFeedback: (payload: { trace_id: string; source_id: string; verdict: DiscoveryVerdict }) =>
    request<DiscoveryFeedbackResponse>("/discovery/feedback", { method: "POST", body: json(payload) }),
  /** A DRAFT of a new curated document quoting the external page (never an import, never approved). */
  discoveryPropose: (payload: { trace_id: string; source_id: string }) =>
    request<ProposalDetail>("/discovery/propose", { method: "POST", body: json(payload) }),
  discoveryPurge: () => request<DiscoveryPurgeResponse>("/discovery", { method: "DELETE" }),
  discoveryStats: () => request<DiscoveryStats>("/discovery/stats"),

  // --- M5.6.3: Template Hub (the same versioned registry the AI reads) ---
  templateCatalogue: (params: TemplateCatalogueParams = {}) =>
    request<TemplateSummary[]>(`/templates${query({ ...params })}`),
  /** The current version; 404 `template_not_found`. */
  templateDetail: (id: string) => request<TemplateDetail>(`/templates/${encodeURIComponent(id)}`),
  /** An exact version (also older ones that drafts are pinned to); 404 `template_version_not_found`. */
  templateVersion: (id: string, version: number) =>
    request<TemplateDetail>(`/templates/${encodeURIComponent(id)}/versions/${version}`),
  templateCompare: (id: string, from: number, to: number) =>
    request<TemplateComparison>(`/templates/${encodeURIComponent(id)}/compare${query({ from, to })}`),

  // --- Template Studio: create / edit / check / activate (separate rights; every write names its revision) ---
  studioOptions: () => request<StudioOptions>("/templates/studio/options"),
  /** «Проверить»: field-bound issues, what «Активировать» would do, the source and a new document's preview. */
  studioValidate: (spec: TemplateSpec, templateId?: string | null, options: { signal?: AbortSignal } = {}) =>
    request<StudioCheck>("/templates/studio/validate", {
      method: "POST",
      body: json({ spec, ...(templateId ? { template_id: templateId } : {}) }),
      signal: options.signal,
    }),
  /** A new template as a DRAFT; with `aiProposalId` it is the Accept of a `draft_template` AI proposal. */
  studioCreate: (spec: TemplateSpec, aiProposalId?: string | null) =>
    request<StudioSaveResult>("/templates/studio", {
      method: "POST",
      body: json({ spec, ...(aiProposalId ? { ai_proposal_id: aiProposalId } : {}) }),
    }),
  studioState: (id: string) => request<StudioState>(`/templates/${encodeURIComponent(id)}/studio`),
  /** 409 `template_conflict` (someone saved first: `details.current_revision`). */
  studioSaveDraft: (id: string, spec: TemplateSpec, expectedRevision: number) =>
    request<StudioSaveResult>(`/templates/${encodeURIComponent(id)}/studio/draft`, {
      method: "PUT",
      body: json({ spec, expected_revision: expectedRevision }),
    }),
  /** null: a never-activated template disappeared with its draft. */
  studioDiscardDraft: (id: string, expectedRevision: number) =>
    request<StudioState | null>(
      `/templates/${encodeURIComponent(id)}/studio/draft${query({ expected_revision: expectedRevision })}`,
      { method: "DELETE" },
    ),
  /** The open draft (no `version`) or an existing version; 422 `template_invalid` with `details.issues`. */
  studioActivate: (id: string, expectedRevision: number, version?: number) =>
    request<StudioActivation>(`/templates/${encodeURIComponent(id)}/studio/activate`, {
      method: "POST",
      body: json({ expected_revision: expectedRevision, ...(version ? { version } : {}) }),
    }),
  studioAcknowledgeShipped: (id: string, expectedRevision: number) =>
    request<StudioState>(`/templates/${encodeURIComponent(id)}/studio/acknowledge-shipped`, {
      method: "POST",
      body: json({ expected_revision: expectedRevision }),
    }),
  studioCompare: (id: string, from: number, to: number | "draft") =>
    request<TemplateComparison>(`/templates/${encodeURIComponent(id)}/studio/compare${query({ from, to })}`),

  // --- M5.6.3: links (WikiLinks, backlinks, `[[` autocomplete) ---
  documentLinks: (id: string) => request<DocumentLinks>(`/documents/${encodeURIComponent(id)}/links`),
  /** M12-G5 «История решений»: read-only, from the reader's snapshot and the strict MR match. */
  documentDecisions: (id: string) => request<DecisionHistory>(`/documents/${encodeURIComponent(id)}/decisions`),
  /** `[[` autocomplete over visible IDs, titles and aliases; never picks a target by itself. */
  linkSuggest: (q: string, limit = 8, options: { signal?: AbortSignal } = {}) =>
    request<LinkSuggestion[]>(`/links/suggest${query({ q, limit })}`, { signal: options.signal }),
  linkDiagnostics: () => request<LinkDiagnostic[]>("/links/diagnostics"),

  // --- M5.6.3: metadata without YAML and import ---
  documentTypes: () => request<DocumentTypeInfo[]>("/document-types"),
  /** Files of the knowledge root without valid YAML: not indexed, not cited. */
  importStaging: () => request<StagingItem[]>("/documents/import/staging"),
  /** What an import would create; writes nothing. */
  importPreview: (payload: ImportPreviewRequest) =>
    request<ImportPreview>("/documents/import/preview", { method: "POST", body: json(payload) }),
  /** Creates a DRAFT (origin `import`); approved only through the usual review and merge. */
  importDocument: (payload: ImportCreateRequest) =>
    request<ProposalDetail>("/documents/import", { method: "POST", body: json(payload) }),

  // --- M8 knowledge onboarding: a staged batch; drafts only on an explicit confirm -------------------------------
  onboardingCapabilities: () => request<OnboardingCapabilities>("/onboarding/capabilities"),
  onboardingBatches: () => request<OnboardingBatchListItem[]>("/onboarding/batches"),
  /**
   * One ZIP or several files; a file name may carry its folder path (`webkitRelativePath`). Analysed at once
   * (deterministic rules); `aiMode: "ai"` also starts the semantic AI analysis in the background.
   */
  onboardingUpload: (
    files: { file: Blob; path: string }[],
    sourceKind: "zip" | "files" | "folder",
    options: { signal?: AbortSignal; aiMode?: OnboardingAiMode; sourceReady?: boolean } = {},
  ) => {
    const form = new FormData();
    form.append("source_kind", sourceKind);
    if (options.aiMode) form.append("ai_mode", options.aiMode);
    if (options.sourceReady) form.append("source_ready", "true");
    for (const entry of files) form.append("files", entry.file, entry.path);
    return request<OnboardingBatch>("/onboarding/batches", { method: "POST", body: form, signal: options.signal, timeoutMs: 180_000 });
  },
  onboardingBatch: (batchId: string) => request<OnboardingBatch>(`/onboarding/batches/${seg(batchId)}`),
  onboardingItem: (batchId: string, itemId: string) =>
    request<OnboardingItemDetail>(`/onboarding/batches/${seg(batchId)}/items/${seg(itemId)}`),
  onboardingPatchItem: (batchId: string, itemId: string, payload: OnboardingItemPatch) =>
    request<OnboardingItemDetail>(`/onboarding/batches/${seg(batchId)}/items/${seg(itemId)}`, { method: "PATCH", body: json(payload) }),
  /** DEF-15: parse failed `retryable` files again from the bytes staging kept (≤ 200, each with its revision); never a draft. */
  onboardingReparse: (batchId: string, payload: { item_ids: string[]; expected_revisions: Record<string, number> }) =>
    request<OnboardingBatch>(`/onboarding/batches/${seg(batchId)}/reparse`, { method: "POST", body: json(payload) }),
  onboardingSuggest: (batchId: string, itemIds: string[]) =>
    request<OnboardingSuggestResult>(`/onboarding/batches/${seg(batchId)}/suggest`, {
      method: "POST",
      body: json({ item_ids: itemIds }),
      timeoutMs: 300_000,
    }),
  onboardingPreview: (batchId: string, itemIds: string[]) =>
    request<OnboardingPreview>(`/onboarding/batches/${seg(batchId)}/preview`, { method: "POST", body: json({ item_ids: itemIds }) }),
  onboardingConfirm: (batchId: string, payload: { expected_revision: number; fingerprint: string; item_ids: string[]; idempotency_key: string }) =>
    request<OnboardingConfirmResult>(`/onboarding/batches/${seg(batchId)}/confirm`, { method: "POST", body: json(payload) }),
  onboardingCancel: (batchId: string) => request<OnboardingBatch>(`/onboarding/batches/${seg(batchId)}/cancel`, { method: "POST" }),
  // Semantic import: the background AI analysis, the batch's semantic view, bulk acceptance (dry run first).
  onboardingAiRun: (batchId: string) => request<OnboardingAiRun>(`/onboarding/batches/${seg(batchId)}/ai-run`),
  /** start (also «continue»), pause, cancel; `itemIds` — only these files (≤ 200), else every eligible one. */
  onboardingAiRunAction: (batchId: string, action: "start" | "pause" | "cancel", itemIds?: string[]) =>
    request<OnboardingAiRun>(`/onboarding/batches/${seg(batchId)}/ai-run`, {
      method: "POST",
      body: json(itemIds && itemIds.length ? { action, item_ids: itemIds } : { action }),
    }),
  onboardingSemantic: (batchId: string) => request<OnboardingSemanticView>(`/onboarding/batches/${seg(batchId)}/semantic`),
  /** The PRELIMINARY graph of the batch (never stored): entity candidates or the batch's documents. */
  onboardingGraph: (batchId: string, layer: "entities" | "documents") =>
    request<OnboardingPreviewGraph>(`/onboarding/batches/${seg(batchId)}/graph?layer=${layer}`),
  /** «Это одна сущность» / «Разные» (or back to pending) under the batch revision the view was shown at. */
  onboardingMerge: (batchId: string, mergeId: string, decision: "pending" | "accepted" | "rejected", expectedRevision: number) =>
    request<OnboardingSemanticView>(`/onboarding/batches/${seg(batchId)}/merges/${seg(mergeId)}`, {
      method: "POST",
      body: json({ decision, expected_revision: expectedRevision }),
    }),
  /** Accept the compatible model suggestions of these files: `dry_run` shows the changes and the skips first. */
  onboardingAccept: (batchId: string, payload: OnboardingAcceptRequest) =>
    request<OnboardingAcceptResult>(`/onboarding/batches/${seg(batchId)}/accept`, { method: "POST", body: json(payload) }),
  /** «Готовая документация» on / off for a loaded batch (no re-analysis). */
  onboardingSetMode: (batchId: string, sourceReady: boolean, expectedRevision: number) =>
    request<OnboardingBatch>(`/onboarding/batches/${seg(batchId)}`, {
      method: "PATCH",
      body: json({ source_ready: sourceReady, expected_revision: expectedRevision }),
    }),
  /** The person's level for many files: `dry_run` previews, the apply needs the preview's fingerprint. */
  onboardingImportance: (batchId: string, payload: OnboardingImportanceRequest) =>
    request<OnboardingImportanceResult>(`/onboarding/batches/${seg(batchId)}/importance`, { method: "POST", body: json(payload) }),
  /** The drafts of this import join ONE proposal batch (batch approval, ONE GitLab MR). */
  onboardingProposalBatch: (batchId: string) =>
    request<{ proposal_batch_id: string }>(`/onboarding/batches/${seg(batchId)}/proposal-batch`, { method: "POST" }),

  // --- Batch approval: one check, one approval, ONE commit and ONE MR (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b) ---
  proposalBatches: () => request<ProposalBatchListItem[]>("/proposal-batches"),
  proposalBatch: (id: string) => request<ProposalBatch>(`/proposal-batches/${seg(id)}`),
  createProposalBatch: (proposalIds: string[], title?: string) =>
    request<ProposalBatch>("/proposal-batches", { method: "POST", body: json({ proposal_ids: proposalIds, title: title ?? null }) }),
  checkProposalBatch: (id: string) => request<BatchCheck>(`/proposal-batches/${seg(id)}/check`, { timeoutMs: 120_000 }),
  updateProposalBatchMembers: (id: string, payload: { expected_version: number; exclude?: string[]; add?: string[] }) =>
    request<ProposalBatch>(`/proposal-batches/${seg(id)}/members`, { method: "PATCH", body: json(payload) }),
  proposalBatchImportance: (id: string, payload: BatchMemberEditRequest) =>
    request<BatchMemberEditResult>(`/proposal-batches/${seg(id)}/importance`, { method: "POST", body: json(payload), timeoutMs: 120_000 }),
  proposalBatchSourceReady: (id: string, payload: BatchMemberEditRequest) =>
    request<BatchMemberEditResult>(`/proposal-batches/${seg(id)}/source-ready`, { method: "POST", body: json(payload), timeoutMs: 120_000 }),
  approveProposalBatch: (id: string, payload: { expected_version: number; fingerprint: string }) =>
    request<ProposalBatch>(`/proposal-batches/${seg(id)}/approve`, { method: "POST", body: json(payload), timeoutMs: 120_000 }),
  submitProposalBatch: (id: string) =>
    request<ProposalBatch>(`/proposal-batches/${seg(id)}/submit`, { method: "POST", timeoutMs: 180_000 }),
  refreshProposalBatch: (id: string) =>
    request<ProposalBatch>(`/proposal-batches/${seg(id)}/refresh-status`, { method: "POST", timeoutMs: 180_000 }),

  // --- M5.6.3: AI proposals (evidence + explicit Accept/Reject; nothing is applied without Accept) ---
  /** Long timeout: a Claude Code CLI provider may take minutes; `signal` cancels. */
  aiPropose: (payload: AiProposalRequest, options: { signal?: AbortSignal } = {}) =>
    request<AiProposal>("/ai/proposals", {
      method: "POST",
      body: json(payload),
      timeoutMs: AI_DRAFT_TIMEOUT_MS,
      signal: options.signal,
    }),
  aiProposal: (id: string) => request<AiProposal>(`/ai/proposals/${encodeURIComponent(id)}`),
  aiProposals: (params: { draft_id?: string; document_id?: string } = {}) =>
    request<AiProposal[]>(`/ai/proposals${query({ ...params })}`),
  /** Applies the chosen items to a draft; 409 `ai_proposal_stale` (base changed → invalidated) or `ai_proposal_closed`. */
  aiAccept: (id: string, itemIds: string[], reason?: string) =>
    request<AiProposal>(`/ai/proposals/${encodeURIComponent(id)}/accept`, {
      method: "POST",
      body: json({ item_ids: itemIds, ...(reason ? { reason } : {}) }),
    }),
  aiReject: (id: string) => request<AiProposal>(`/ai/proposals/${encodeURIComponent(id)}/reject`, { method: "POST" }),
  // --- M6: native Work Management (docs/WORK_MANAGEMENT.md). Path ids accept the id or the key (ARIS, ARIS-12). ---
  // Errors: 409 stale_task|stale_project (details.current_version), 409 stale_schedule (details.reason), 422
  // invalid_date_range|invalid_dependency|dependency_cycle|invalid_hierarchy|invalid_assignee|schedule_conflict,
  // 403 forbidden (details.mode = read_only on a shared link), 404 not_found (also for hidden objects),
  // 503 feature_unavailable (TASK_SYSTEM=disabled).
  workCapabilities: () => request<WorkCapabilities>("/work/capabilities"),
  workAssignees: (projectId?: string) => request<AssigneeRef[]>(`/work/assignees${query({ project_id: projectId })}`),
  workProjects: (params: { status?: ProjectStatus[]; include_archived?: boolean } = {}) =>
    request<WorkProjectList>(
      `/projects${query({ status: params.status?.join(","), include_archived: params.include_archived ? "true" : undefined })}`,
    ),
  workProject: (projectId: string) => request<WorkProject>(`/projects/${seg(projectId)}`),
  workCreateProject: (payload: ProjectCreate) =>
    request<WorkProject>("/projects", { method: "POST", body: json(payload) }),
  workUpdateProject: (projectId: string, payload: ProjectUpdate) =>
    request<WorkProject>(`/projects/${seg(projectId)}`, { method: "PATCH", body: json(payload) }),
  workProjectMembers: (projectId: string) => request<ProjectMembers>(`/projects/${seg(projectId)}/members`),
  workProjectActivity: (projectId: string, params: { limit?: number; before_seq?: number } = {}) =>
    request<WorkActivityPage>(`/projects/${seg(projectId)}/activity${query({ ...params })}`),
  workTasks: (projectId: string, params: WorkTaskQuery = {}, options: { signal?: AbortSignal } = {}) =>
    request<WorkTaskPage>(`/projects/${seg(projectId)}/tasks${workTaskQuery(params)}`, { signal: options.signal }),
  workCreateTask: (projectId: string, payload: TaskCreate) =>
    request<WorkTask>(`/projects/${seg(projectId)}/tasks`, { method: "POST", body: json(payload) }),
  workTask: (taskId: string) => request<WorkTask>(`/tasks/${seg(taskId)}`),
  /** Status (Kanban), fields, dates (only if no FS breaks — otherwise use the schedule preview). */
  workUpdateTask: (taskId: string, payload: TaskUpdate) =>
    request<WorkTask>(`/tasks/${seg(taskId)}`, { method: "PATCH", body: json(payload) }),
  /** Archive (soft delete); active subtasks need `cascade: true`. */
  workArchiveTask: (taskId: string, expectedVersion: number, cascade = false) =>
    request<TaskArchiveResult>(
      `/tasks/${seg(taskId)}${query({ expected_version: expectedVersion, cascade: cascade ? "true" : undefined })}`,
      { method: "DELETE" },
    ),
  workRestoreTask: (taskId: string, expectedVersion: number) =>
    request<WorkTask>(`/tasks/${seg(taskId)}/restore${query({ expected_version: expectedVersion })}`, { method: "POST" }),
  workTaskActivity: (taskId: string, params: { limit?: number; before_seq?: number } = {}) =>
    request<WorkActivityPage>(`/tasks/${seg(taskId)}/activity${query({ ...params })}`),
  workTaskDependencies: (taskId: string) => request<TaskDependencies>(`/tasks/${seg(taskId)}/dependencies`),
  /** 422 schedule_conflict (reason dependency_violated) → add it through workSchedulePreview({add_dependencies}). */
  workAddDependency: (taskId: string, payload: DependencyCreate) =>
    request<{ dependency: WorkDependency; plan_revision: number }>(`/tasks/${seg(taskId)}/dependencies`, {
      method: "POST",
      body: json(payload),
    }),
  workRemoveDependency: (taskId: string, dependencyId: string, expectedPlanRevision?: number) =>
    request<{ dependency_id: string; plan_revision: number }>(
      `/tasks/${seg(taskId)}/dependencies/${seg(dependencyId)}${query({ expected_plan_revision: expectedPlanRevision })}`,
      { method: "DELETE" },
    ),
  /** One consistent snapshot (tasks in tree order, dependencies, violations) with its plan_revision. */
  workGantt: (projectId: string, options: { signal?: AbortSignal } = {}) =>
    request<WorkGantt>(`/projects/${seg(projectId)}/gantt`, { signal: options.signal }),
  /** Consequences of a drag/resize/new dependency BEFORE anything changes; writes nothing. */
  workSchedulePreview: (projectId: string, payload: SchedulePreviewRequest) =>
    request<SchedulePreview>(`/projects/${seg(projectId)}/schedule/preview`, { method: "POST", body: json(payload) }),
  /** Atomic apply of a confirmed preview; 409 stale_schedule → refresh and preview again. Reuse the same
   *  client_request_id when retrying the same confirmation (the server replays the first result). */
  workScheduleApply: (projectId: string, payload: ScheduleApplyRequest) =>
    request<ScheduleApplyResult>(`/projects/${seg(projectId)}/schedule/apply`, { method: "POST", body: json(payload) }),
  // --- M6 Step 4: task ↔ document links — read from the reader's CURRENT knowledge snapshot on every request. ---
  // Errors: 404 not_found (a document the reader cannot see — the same answer as a missing one), 409 conflict
  // (link_exists, task_archived), 503 knowledge_unavailable (the knowledge source cannot be read; tasks still work).
  workTaskLinks: (taskId: string) => request<TaskLinks>(`/tasks/${seg(taskId)}/links`),
  workLinkDocument: (taskId: string, payload: TaskLinkCreate) =>
    request<TaskLink>(`/tasks/${seg(taskId)}/links`, { method: "POST", body: json(payload) }),
  workUnlinkDocument: (taskId: string, linkId: string) =>
    request<{ link_id: string; task_id: string }>(`/tasks/${seg(taskId)}/links/${seg(linkId)}`, { method: "DELETE" }),
  /** A person checked the changed document: the link records its current revision (never automatic). */
  workAcknowledgeLink: (taskId: string, linkId: string) =>
    request<TaskLink>(`/tasks/${seg(taskId)}/links/${seg(linkId)}/acknowledge`, { method: "POST" }),
  workProjectDocuments: (projectId: string) => request<ProjectDocuments>(`/projects/${seg(projectId)}/documents`),
  /** Back-links of a document (tasks from projects the reader may view); 404 when the document is not visible. */
  workDocumentTasks: (documentId: string) => request<DocumentTasks>(`/documents/${seg(documentId)}/tasks`),
  // --- M6 Step 5: «AI план» — a typed task-plan PROPOSAL; nothing is created until «Создать задачи». ---
  // Errors: 503 feature_unavailable (no planning-capable AI provider), 422 proposal_invalid (the model's plan has
  // unknown ids or a cycle, or no evidence was found), 409 proposal_stale (details.reason: plan_changed,
  // source_changed, source_unavailable, expired, already_applied, already_rejected), 403 forbidden (read-only).
  // The model call can take a while (a long timeout, like other AI drafts).
  workCreateProposal: (payload: WorkPlanCreate) =>
    request<WorkProposal>("/work-ai/proposals", { method: "POST", body: json(payload), timeoutMs: 600_000 }),
  workProposal: (id: string) => request<WorkProposal>(`/work-ai/proposals/${seg(id)}`),
  workPreviewProposal: (id: string, edits: WorkProposalEdits) =>
    request<WorkProposal>(`/work-ai/proposals/${seg(id)}/preview`, { method: "POST", body: json(edits) }),
  workApplyProposal: (id: string, payload: WorkProposalApply) =>
    request<WorkProposalApplyResult>(`/work-ai/proposals/${seg(id)}/apply`, { method: "POST", body: json(payload) }),
  workRejectProposal: (id: string) => request<WorkProposal>(`/work-ai/proposals/${seg(id)}/reject`, { method: "POST" }),
  /** M7: a NEW proposal from this one + the instruction (this one is unchanged). */
  workReviseProposal: (id: string, instruction: string, clientRequestId?: string) =>
    request<WorkProposal>(`/work-ai/proposals/${seg(id)}/revise`, {
      method: "POST",
      body: json({ instruction, ...(clientRequestId ? { client_request_id: clientRequestId } : {}) }),
      timeoutMs: 600_000,
    }),
  // M7: change-sets of existing tasks (WCP). Values are never sent: only the chosen operation ids.
  workChangeProposal: (id: string) => request<WorkChangeProposal>(`/work-ai/change-proposals/${seg(id)}`),
  workPreviewChanges: (id: string, operationIds: string[]) =>
    request<WorkChangeProposal>(`/work-ai/change-proposals/${seg(id)}/preview`, {
      method: "POST",
      body: json({ operation_ids: operationIds }),
    }),
  workApplyChanges: (id: string, payload: WorkChangeApply) =>
    request<WorkChangeApplyResult>(`/work-ai/change-proposals/${seg(id)}/apply`, { method: "POST", body: json(payload) }),
  workRejectChanges: (id: string) =>
    request<WorkChangeProposal>(`/work-ai/change-proposals/${seg(id)}/reject`, { method: "POST" }),
};
