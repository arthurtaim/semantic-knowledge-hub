import { useCallback, useEffect, useId, useMemo, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type {
  OnboardingAcceptResult,
  OnboardingAiMode,
  OnboardingBatch,
  OnboardingBatchListItem,
  OnboardingCapabilities,
  OnboardingConfirmResult,
  OnboardingItem,
  OnboardingAiUsage,
  OnboardingOutcome,
  OnboardingPreview,
  OnboardingSemanticView,
} from "../api/types";
import { ErrorState, Loading, Notice } from "../components/Feedback";
import { ImportanceMark } from "../components/ImportanceMark";
import { AcceptDialog, acceptSummary } from "../components/onboarding/AcceptPreview";
import { ProposalBatchPanel } from "../components/batches/ProposalBatchPanel";
import { AiRunPanel } from "../components/onboarding/AiRunPanel";
import { ImportancePanel } from "../components/onboarding/ImportancePanel";
import { ItemInspector } from "../components/onboarding/ItemInspector";
import { PreviewGraphView, SemanticEntitiesView, SemanticSummaryView } from "../components/onboarding/SemanticPanel";
import { PageToolbar } from "../components/shell/PageToolbar";
import { Button } from "../components/ui/Button";
import { SegmentedControl } from "../components/ui/SegmentedControl";
import { pluralRu } from "../lib/labels";
import { newRequestId } from "../lib/requestId";

/*
 * M8 «Массовый импорт» (docs/KNOWLEDGE_ONBOARDING.md): 1 Загрузка → 2 Анализ → 3 Проверка → 4 Создание черновиков.
 * A ZIP, a folder or several files become a STAGED batch (nothing in the knowledge base, the index or the graph).
 * The person reviews each file, selects files explicitly (nothing is preselected) and creates DRAFTS with a separate
 * action; drafts then go through the ordinary review → GitLab merge request → merge → sync. The batch is in the URL
 * (`?batch=`), so a reload resumes it; a repeated confirm returns the same drafts, and the links to created drafts come
 * from the outcomes the server stores per file (DEF-12), not only from the last confirm of this tab.
 * Bulk template / exclude (DEF-15) are the ordinary per-file PATCH with each file's revision, one file after another —
 * they never create a draft; «Повторить разбор» sends failed `retryable` files to POST …/reparse with their revisions
 * (a failed file can be selected only for that, never for drafts); focus follows the inspector and every action (DEF-13).
 * Semantic import (AI Knowledge Onboarding 2.0): the upload chooses «AI-анализ» (a background semantic profile of each
 * file plus a bounded batch review) or «Только базовый анализ» (deterministic rules); the batch shows the run, the
 * semantic view («Сущности и связи») and the PRELIMINARY graph; «Принять совместимое» previews before it applies.
 */

const STATUS_LABEL: Record<string, string> = {
  pending: "Ожидает",
  parsed: "Разобран",
  invalid: "Ошибка",
  unsupported: "Не поддерживается",
  duplicate: "Дубликат",
  conflict: "Конфликт",
  reviewed: "Проверен",
  skipped: "Исключён",
  draft_created: "Черновик создан",
  draft_failed: "Черновик не создан",
};
const OPERATION_LABEL: Record<string, string> = { create: "Новый документ", update: "Изменение существующего", skip: "—" };
/** The state as a short label of the «Недавние пакеты» list. */
const STATE_LABEL: Record<string, string> = {
  uploaded: "загружен",
  parsed: "разобран",
  review: "на проверке",
  confirmed: "черновики созданы",
  partially_confirmed: "черновики созданы частично",
  rejected: "отменён",
  expired: "срок хранения истёк",
};
/** The state as a sentence of the batch summary (DEF-51: never «Пакет черновики созданы»). */
const STATE_SENTENCE: Record<string, string> = {
  uploaded: "Пакет загружен",
  parsed: "Пакет разобран",
  review: "Пакет на проверке",
  confirmed: "Черновики по пакету созданы",
  partially_confirmed: "Черновики по пакету созданы частично",
};
/** Why a closed batch cannot change. */
const CLOSED_SENTENCE: Record<string, string> = { rejected: "Пакет отменён", expired: "Пакет закрыт — срок хранения истёк" };
const STEPS = ["Загрузка", "Анализ", "Проверка", "Создание черновиков", "Согласование и MR"];
/** Readiness filter of the files table. */
const READINESS: Record<string, string> = {
  "": "любая",
  ready: "готовы к черновикам",
  review: "нужна проверка",
  errors: "с ошибками",
  unset: "без уровня важности",
  done: "черновик создан",
};
const NO_TEMPLATE = "__none__";

const files = (n: number) => `${n} ${pluralRu(n, "файл", "файла", "файлов")}`;
/** «до 21 файла», «до 200 файлов» (genitive after «до»). */
const upToFiles = (n: number) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? "файла" : "файлов"}`;

function remarks(item: OnboardingItem): string {
  const parts = [
    item.errors ? `${item.errors} ${pluralRu(item.errors, "ошибка", "ошибки", "ошибок")}` : "",
    item.warnings ? `${item.warnings} ${pluralRu(item.warnings, "предупреждение", "предупреждения", "предупреждений")}` : "",
  ];
  return parts.filter(Boolean).join(", ");
}

function lifecycle(batch: OnboardingBatch): string {
  if (batch.state === "expired") return `Срок хранения пакета истёк ${fmtDate(batch.expires_at)}.`;
  if (batch.state === "rejected") return "Пакет отменён.";
  return `${STATE_SENTENCE[batch.state] ?? batch.state}. Пакет хранится до ${fmtDate(batch.expires_at)}.`;
}

/** A confirm interrupted half-way (500 confirm_interrupted / 503 storage_busy): exactly what exists and what to do. */
function interruptedText(err: ApiError): string {
  const { created, pending } = err.details;
  if (typeof created === "number" && typeof pending === "number") {
    return (
      `Подтверждение прервано: создано черновиков ${created} из ${created + pending}, остальные ${pending} не созданы. ` +
      "Повторите «Создать черновики» — уже созданные черновики не продублируются."
    );
  }
  return `${err.message} Повторите «Создать черновики» — повтор не создаст дублей.`;
}

function draftLabel(outcome: OnboardingOutcome): string {
  return `черновик ${outcome.document_id ?? ""}`.trim();
}

/** A failed file the server can parse again from the bytes it kept (DEF-15). */
function retryable(item: OnboardingItem): boolean {
  return item.retryable === true && (item.parse_status === "invalid" || item.parse_status === "unsupported");
}

const isFailed = (item: OnboardingItem) => item.parse_status === "invalid" || item.parse_status === "unsupported";

interface SuggestTally {
  done: number;
  already: number;
  failed: number;
  notSent: number;
}

/** What «Подсказки ИИ для выбранных» really did, over all its portions — never «готовы» when files failed or waited. */
function suggestSummary(selected: number, t: SuggestTally, reason: string | null, notes: string[], usage: OnboardingAiUsage | null): string {
  const parts = [`готово ${t.done}`];
  if (t.already) parts.push(`уже были готовы ${t.already} (повторно не отправлялись)`);
  if (t.failed) parts.push(`ошибка ${t.failed}`);
  if (t.notSent) parts.push(`не отправлено ${t.notSent}`);
  const out = [`Подсказки ИИ, выбрано ${selected}: ${parts.join(", ")}.`];
  if (reason) out.push(reason);
  else if (t.failed) out.push("Для файлов с ошибкой остаются подсказки по правилам; их можно отправить модели ещё раз.");
  out.push(...notes);
  if (t.done) out.push("Откройте файл, чтобы принять нужные.");
  if (usage)
    out.push(
      `Лимит пакета: ${usage.documents_done} из ${usage.documents_limit}; вызовов модели ${usage.calls}, с ошибкой ${usage.failures}, повторных ${usage.retries}.`,
    );
  return out.join(" ");
}

function eligible(item: OnboardingItem): boolean {
  return (
    (item.parse_status === "parsed" || item.parse_status === "conflict") &&
    !item.excluded &&
    item.outcome?.state !== "draft_created" &&
    item.proposed_operation !== "skip"
  );
}

function fmtDate(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
}

function Stepper({ step }: { step: number }) {
  return (
    <ol className="onb-steps" aria-label="Шаги импорта">
      {STEPS.map((label, index) => (
        <li key={label} className={`onb-step${index === step ? " onb-step--current" : index < step ? " onb-step--done" : ""}`} aria-current={index === step ? "step" : undefined}>
          <span className="onb-step__no">{index + 1}</span> {label}
        </li>
      ))}
    </ol>
  );
}

/** Stage-2 staging errors get their own title; the server's message already says what is used and what to do. */
const UPLOAD_ERROR_TITLE: Record<string, string> = {
  staging_quota_exceeded: "Лимит ваших пакетов во временном хранилище исчерпан",
  staging_full: "Временное хранилище импорта заполнено",
  onboarding_busy: "Сервер занят разбором других пакетов",
  storage_busy: "Хранилище занято",
};

/** The analysis chosen on upload: the model's semantic profile, or deterministic rules only. */
function ModeChoice({ caps, mode, onChange }: { caps: OnboardingCapabilities; mode: OnboardingAiMode; onChange: (mode: OnboardingAiMode) => void }) {
  const hintId = useId();
  const available = caps.ai_semantic_available === true;
  return (
    <div className="onb-mode">
      <SegmentedControl<OnboardingAiMode>
        label="Анализ пакета"
        showLabel
        options={[
          {
            value: "ai",
            label: "AI-анализ — рекомендуемый",
            disabled: !available,
            hint: "Модель не подключена: доступен только базовый анализ.",
          },
          { value: "basic", label: "Только базовый анализ" },
        ]}
        value={mode}
        onChange={onChange}
        describedBy={hintId}
      />
      <div id={hintId} className="onb-mode__hint">
        {mode === "ai" ? (
          <p>
            Модель прочитает каждый файл в фоне и составит смысловой профиль — тип, теги, сущности, связи с документами, каждое с цитатой
            из текста; затем сверит пакет целиком. Предложения не применяются сами: вы принимаете их в карточке файла или списком после
            предпросмотра. Анализ можно поставить на паузу и продолжить.
          </p>
        ) : (
          <p>
            Базовый анализ — детерминированный, только по правилам: YAML, заголовки, ID и ссылки в тексте. Смыслового анализа нет: сущности,
            теги и связи между документами модель не предлагает. AI-анализ можно запустить позже на странице пакета.
          </p>
        )}
        {available ? (
          <p className="muted">
            Лимиты AI-анализа: до {caps.ai_items_per_batch} {pluralRu(caps.ai_items_per_batch, "документа", "документов", "документов")} в
            пакете, сверка пакета — до {caps.ai_batch_review_calls ?? 0}{" "}
            {pluralRu(caps.ai_batch_review_calls ?? 0, "вызова", "вызовов", "вызовов")} модели, одновременно {caps.ai_concurrency ?? 1}
            {caps.ai_model ? `; модель ${caps.ai_model}` : ""}.
          </p>
        ) : (
          <p className="muted">AI-анализ недоступен: модель не подключена. Пакет будет разобран только по правилам.</p>
        )}
      </div>
    </div>
  );
}

function UploadStep({ onBatch }: { onBatch: (batch: OnboardingBatch) => void }) {
  const [caps, setCaps] = useState<OnboardingCapabilities | null>(null);
  const [modeChoice, setModeChoice] = useState<OnboardingAiMode | null>(null);
  const [recent, setRecent] = useState<OnboardingBatchListItem[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [dragging, setDragging] = useState(false);
  const [sourceReady, setSourceReady] = useState(false);
  const folderRef = useRef<HTMLInputElement>(null);
  const lastUpload = useRef<{ files: File[]; kind: "zip" | "files" | "folder" } | null>(null);

  useEffect(() => {
    api.onboardingCapabilities().then(setCaps).catch(() => setCaps(null));
    api.onboardingBatches().then(setRecent).catch(() => setRecent([]));
  }, []);
  useEffect(() => {
    folderRef.current?.setAttribute("webkitdirectory", "");  // folder selection (Chromium, Safari, Firefox)
  }, []);

  // «AI-анализ» is the default when the model can make semantic profiles; never sent when it cannot
  const semantic = caps?.ai_semantic_available === true;
  const mode: OnboardingAiMode = semantic ? (modeChoice ?? "ai") : "basic";

  async function send(files: File[], kind: "zip" | "files" | "folder") {
    if (files.length === 0 || pending) return;
    lastUpload.current = { files, kind };
    setPending(true);
    setError(null);
    const sourceKind = kind === "files" && files.length === 1 && files[0]?.name.toLowerCase().endsWith(".zip") ? "zip" : kind;
    try {
      const batch = await api.onboardingUpload(
        files.map((file) => ({ file, path: (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name })),
        sourceKind,
        { aiMode: caps ? mode : undefined, sourceReady },
      );
      onBatch(batch);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null));
    } finally {
      setPending(false);
    }
  }

  function pick(event: ChangeEvent<HTMLInputElement>, kind: "files" | "folder") {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    void send(files, kind);
  }

  function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    void send(Array.from(event.dataTransfer.files), "files");
  }

  return (
    <section className="onb-upload" aria-labelledby="onb-upload-title">
      <h2 id="onb-upload-title" className="onb-section-title">
        Загрузка
      </h2>
      {/* chosen before the files: the upload starts as soon as they are picked */}
      {caps && caps.ai_semantic_available !== undefined ? <ModeChoice caps={caps} mode={mode} onChange={setModeChoice} /> : null}
      <label className="checkbox onb-ready">
        <input type="checkbox" checked={sourceReady} disabled={pending} onChange={(e) => setSourceReady(e.target.checked)} /> Готовая
        документация — тексты уже согласованы командой
        <span className="muted onb-ready__hint">
          {" "}
          Новые документы получат статус approved: он вступит в силу только после ревью, merge в GitLab и синхронизации. Предложения
          ИИ (метаданные, сущности, связи) всё равно принимаете вы.
        </span>
      </label>
      <div
        className={`onb-drop${dragging ? " onb-drop--over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={drop}
      >
        <p>Перетащите сюда ZIP-архив или файлы — или выберите их:</p>
        <div className="onb-drop__actions">
          {/* DEF-11: each hidden input precedes its visible label, which shows the input's keyboard focus */}
          <input
            id="onb-files"
            className="visually-hidden onb-pick"
            type="file"
            multiple
            accept=".zip,.md,.markdown,.txt,.pdf,.docx"
            disabled={pending}
            onChange={(e) => pick(e, "files")}
          />
          <label className="button button--primary" htmlFor="onb-files">
            Выбрать файлы или ZIP
          </label>
          <input id="onb-folder" ref={folderRef} className="visually-hidden onb-pick" type="file" multiple disabled={pending} onChange={(e) => pick(e, "folder")} />
          <label className="button" htmlFor="onb-folder">
            Выбрать папку
          </label>
        </div>
        {caps ? (
          <p className="muted onb-drop__limits">
            Форматы: {caps.formats.join(", ")}. До {upToFiles(caps.max_files)} и {caps.upload_mb} МБ за загрузку, файл до {caps.file_mb} МБ. Пакет
            хранится {caps.ttl_hours} ч. {caps.ai_available ? "Подсказки ИИ доступны." : "Языковая модель не подключена: подсказки только по правилам."}
          </p>
        ) : null}
        <p className="muted">Ничего не попадёт в базу знаний на этом шаге: файлы только разбираются и ждут вашей проверки.</p>
      </div>
      {pending ? <Loading label="Загружаю и разбираю файлы…" /> : null}
      {error ? (
        <ErrorState
          error={error}
          title={UPLOAD_ERROR_TITLE[error.code] ?? "Пакет не загружен"}
          // a busy or full staging passes: the same files can be sent again (a quota needs space freed first)
          onRetry={error.details.retryable === true && lastUpload.current ? () => void send(lastUpload.current?.files ?? [], lastUpload.current?.kind ?? "files") : undefined}
          retryLabel="Повторить загрузку"
        />
      ) : null}
      {recent.length > 0 ? (
        <div className="onb-recent">
          <h3 className="onb-section-title">Недавние пакеты</h3>
          <ul>
            {recent.map((b) => (
              <li key={b.batch_id}>
                <Link to={`?batch=${b.batch_id}`}>
                  {fmtDate(b.created_at)} — {files(b.file_count)}, {STATE_LABEL[b.state] ?? b.state}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

export function KnowledgeOnboardingPage() {
  const [params, setParams] = useSearchParams();
  const batchId = params.get("batch");
  const [batch, setBatch] = useState<OnboardingBatch | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [templates, setTemplates] = useState<{ id: string; title: string }[]>([]);
  const [plan, setPlan] = useState<OnboardingPreview | null>(null);
  const [planKey, setPlanKey] = useState<string>(newRequestId);
  const [result, setResult] = useState<OnboardingConfirmResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [interrupted, setInterrupted] = useState(false);
  const [bulkTemplate, setBulkTemplate] = useState("");
  const [inspectorVersion, setInspectorVersion] = useState(0);
  // semantic import: the batch's semantic view, the tab shown, the «Только спорные» filter, the bulk-accept dialog
  const [semantic, setSemantic] = useState<OnboardingSemanticView | null>(null);
  const [semanticVersion, setSemanticVersion] = useState(0);
  const [semanticAvailable, setSemanticAvailable] = useState(false);
  const [tab, setTab] = useState<"files" | "semantic" | "graph">("files");
  const [onlyDisputed, setOnlyDisputed] = useState(false);
  const [wide, setWide] = useState(false);
  const [acceptTargets, setAcceptTargets] = useState<{ item_id: string; revision: number }[] | null>(null);
  const [typeFilter, setTypeFilter] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [readiness, setReadiness] = useState("");
  const bulkTemplateId = useId();
  const cancelQuestionId = useId();

  // DEF-13: where focus goes after the next render (an action replaced or disabled the control that had it).
  const focusNext = useRef<(() => HTMLElement | null | undefined) | null>(null);
  const tableRef = useRef<HTMLTableElement>(null);
  const selectReadyRef = useRef<HTMLButtonElement>(null);
  const checkRef = useRef<HTMLButtonElement>(null);
  const planRef = useRef<HTMLDivElement>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const closedRef = useRef<HTMLDivElement>(null);
  const createRef = useRef<HTMLButtonElement>(null);
  const retryRef = useRef<HTMLButtonElement>(null);
  const statusRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    const next = focusNext.current;
    if (!next) return;
    focusNext.current = null;
    next()?.focus();
  });
  const focusAfter = (target: () => HTMLElement | null | undefined) => {
    focusNext.current = target;
  };

  const load = useCallback(async () => {
    if (!batchId) return;
    try {
      setBatch(await api.onboardingBatch(batchId));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null));
    }
  }, [batchId]);

  const loadSemantic = useCallback(async () => {
    if (!batchId) return;
    try {
      setSemantic(await api.onboardingSemantic(batchId));
      setSemanticVersion((v) => v + 1);
    } catch {
      // the semantic view is an addition: the files table works without it
    }
  }, [batchId]);

  useEffect(() => {
    setBatch(null);
    setPlan(null);
    setResult(null);
    setSelected(new Set());
    setOpen(null);
    setSemantic(null);
    setTab("files");
    setOnlyDisputed(false);
    void load();
  }, [load]);
  useEffect(() => {
    if (!batchId) return;
    api
      .onboardingCapabilities()
      .then((caps) => setSemanticAvailable(caps.ai_semantic_available === true))
      .catch(() => setSemanticAvailable(false));
  }, [batchId]);
  // the semantic view follows the run (a new profile, a finished batch review) and the batch's revision
  const run = batch?.ai_run ?? null;
  const runKey = run ? `${run.state}|${run.phase}|${run.done}|${run.failed}|${batch?.revision ?? 0}` : null;
  useEffect(() => {
    if (runKey) void loadSemantic();
  }, [runKey, loadSemantic]);
  useEffect(() => {
    api
      .templates()
      .then((list) => setTemplates(list.map((t) => ({ id: t.id, title: t.title }))))
      .catch(() => setTemplates([]));
  }, []);
  // A file that stopped being eligible (excluded, draft created) or retryable leaves the selection.
  useEffect(() => {
    if (!batch) return;
    const ok = new Set(batch.items.filter((i) => eligible(i) || retryable(i)).map((i) => i.item_id));
    setSelected((prev) => ([...prev].every((id) => ok.has(id)) ? prev : new Set([...prev].filter((id) => ok.has(id)))));
  }, [batch]);

  const closed = batch ? batch.state === "rejected" || batch.state === "expired" : false;
  const items = batch?.items ?? [];
  const hasSemantic = run !== null;
  const disputed = useMemo(() => new Set((semantic?.conflicts ?? []).flatMap((c) => c.item_ids)), [semantic]);
  const shown = (onlyDisputed ? items.filter((i) => disputed.has(i.item_id)) : items).filter(
    (i) =>
      (!typeFilter || i.doc_type === typeFilter) &&
      (!tagFilter || (i.tags ?? []).includes(tagFilter)) &&
      (!readiness ||
        (readiness === "ready" && eligible(i) && !i.needs_review && !i.errors) ||
        (readiness === "review" && i.needs_review) ||
        (readiness === "errors" && i.errors > 0) ||
        (readiness === "unset" && eligible(i) && i.proposed_operation === "create" && !i.importance) ||
        (readiness === "done" && i.outcome?.state === "draft_created")),
  );
  const docTypes = [...new Set(items.map((i) => i.doc_type).filter((t): t is string => Boolean(t)))].sort();
  const docTags = [...new Set(items.flatMap((i) => i.tags ?? []))].sort((a, b) => a.localeCompare(b, "ru"));
  const ready = items.filter(eligible);
  const failedRetryable = items.filter(retryable);
  // the selection may hold failed files ticked for «Повторить разбор»; drafts, hints and bulk edits use only ready ones
  const selectedReady = ready.filter((i) => selected.has(i.item_id));
  const selectedRetry = failedRetryable.filter((i) => selected.has(i.item_id));
  const step = !batchId
    ? 0
    : !batch
      ? 1
      : batch.proposal_batch_id
        ? 4
        : result || batch.state === "confirmed" || batch.state === "partially_confirmed"
          ? 3
          : 2;

  function toggle(itemId: string, on: boolean) {
    const next = new Set(selected);
    if (on) next.add(itemId);
    else next.delete(itemId);
    setSelected(next);
    setPlan(null);
  }

  function rowButton(itemId: string): HTMLButtonElement | null | undefined {
    return Array.from(tableRef.current?.querySelectorAll<HTMLTableRowElement>("tr[data-item]") ?? [])
      .find((row) => row.dataset.item === itemId)
      ?.querySelector<HTMLButtonElement>(".onb-file");
  }

  function closeInspector() {
    const itemId = open;
    setOpen(null);
    if (itemId) focusAfter(() => rowButton(itemId));
  }

  async function suggest() {
    if (!batch || closed || selectedReady.length === 0 || busy !== null || !batch.ai_available) return;
    const ids = selectedReady.map((i) => i.item_id);
    setBusy("suggest");
    setStatus(null);
    const tally: SuggestTally = { done: 0, already: 0, failed: 0, notSent: 0 };
    const notes: string[] = [];
    let usage: OnboardingAiUsage | null = null;
    let reason: string | null = null;
    try {
      for (let i = 0; i < ids.length; i += 10) {
        setStatus(`Подсказки ИИ: ${Math.min(i + 10, ids.length)} из ${ids.length}…`);
        const { outcome, note, usage: batchUsage } = await api.onboardingSuggest(batch.batch_id, ids.slice(i, i + 10));
        tally.done += outcome.done;
        tally.already += outcome.already_done;
        tally.failed += outcome.failed;
        tally.notSent += outcome.not_sent;
        if (note && !notes.includes(note)) notes.push(note);
        usage = batchUsage;
        if (outcome.stop_code) {
          // the provider cannot serve now: the next portions are not sent (no automatic retry); the person continues later
          reason = outcome.reason;
          tally.notSent += Math.max(0, ids.length - (i + 10));
          break;
        }
      }
      setStatus(suggestSummary(ids.length, tally, reason, notes, usage));
      await load();
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Подсказки ИИ не получены.";
      // portions answered before the error keep their suggestions: say so and show them
      setStatus(usage ? `${message} ${suggestSummary(ids.length, tally, null, notes, usage)}` : message);
      if (usage) await load();
    } finally {
      setBusy(null);
    }
  }

  /*
   * DEF-15: a template for the group / exclude the group — the same PATCH the inspector sends, file by file with each
   * file's revision (a stale file is refused by the server and reported, never overwritten). Nothing is marked
   * reviewed and no draft is created; an UPDATE keeps its fields (the server locks them), so a template skips it.
   */
  async function applyToSelected(kind: "template" | "exclude") {
    if (!batch || closed || selectedReady.length === 0 || busy !== null) return;
    if (kind === "template" && !bulkTemplate) {
      setStatus("Выберите шаблон для выбранных файлов.");
      return;
    }
    const templateId = bulkTemplate === NO_TEMPLATE ? null : bulkTemplate;
    const templateTitle = templates.find((t) => t.id === templateId)?.title ?? templateId;
    const chosen = selectedReady;
    const targets = kind === "template" ? chosen.filter((i) => i.proposed_operation !== "update") : chosen;
    const skipped = chosen.length - targets.length;
    const verb = kind === "template" ? "Шаблон" : "Исключение";
    setBusy(kind);
    setPlan(null);
    const failures: string[] = [];
    let done = 0;
    for (const [n, target] of targets.entries()) {
      if (n % 10 === 0) setStatus(`${verb}: ${Math.min(n + 10, targets.length)} из ${targets.length}…`);
      try {
        await api.onboardingPatchItem(
          batch.batch_id,
          target.item_id,
          kind === "template" ? { expected_revision: target.revision, fields: { template_id: templateId } } : { expected_revision: target.revision, excluded: true },
        );
        done += 1;
      } catch (err) {
        failures.push(`${target.display_name}: ${err instanceof ApiError ? err.message : "нет связи с сервером."}`);
        if (!(err instanceof ApiError) || err.status === 0) break; // the server is unreachable: stop, report the rest as not changed
      }
    }
    if (open && targets.some((t) => t.item_id === open)) setInspectorVersion((v) => v + 1); // its revision changed
    const notChanged = targets.length - done;
    const head =
      kind === "exclude"
        ? `Исключено из импорта: ${files(done)}`
        : templateId
          ? `Шаблон «${templateTitle}» назначен: ${done} ${pluralRu(done, "файлу", "файлам", "файлам")}`
          : `Шаблон снят у ${done} ${pluralRu(done, "файла", "файлов", "файлов")}`;
    const parts = [head];
    if (skipped) parts.push(`пропущено (изменение существующего документа): ${skipped}`);
    if (notChanged) parts.push(`не изменено: ${notChanged} — ${failures.slice(0, 3).join(" ")}${failures.length > 3 ? " …" : ""}`.trim());
    const text = parts.join("; ");
    const tail = kind === "exclude" ? " Вернуть файл можно в его карточке." : " Проверку каждого файла это не заменяет.";
    setStatus(`${/[.…]$/.test(text) ? text : `${text}.`}${tail}`);
    await load();
    setBusy(null);
  }

  /*
   * DEF-15: «Повторить разбор» — the failed files go to POST …/reparse (≤ 200 per request) with the revision each was
   * shown at. The server refuses the whole request for a stale or not-retryable file (named here); a file failing the
   * same way again is left as it was. A re-parsed file leaves the selection: nothing is preselected for drafts.
   */
  function reparseError(err: unknown, name: (id: string) => string): string {
    if (!(err instanceof ApiError)) return "Разбор не повторён: нет связи с сервером.";
    const details = err.details;
    const ids = typeof details.item_id === "string" ? [details.item_id] : Array.isArray(details.item_ids) ? details.item_ids.map(String) : [];
    const who = ids.map(name).join(", ");
    switch (err.code) {
      case "stale_revision":
        return `Разбор не повторён: ${who || "файл"} уже изменили (в другой вкладке или другим действием). Список обновлён — повторите.`;
      case "item_not_retryable":
        return `Повторить разбор ${who || "файла"} нельзя: ошибка не исправится повтором или копия файла не сохранена. Исправьте файл и загрузите его заново.`;
      case "batch_closed":
        return "Разбор не повторён: пакет отменён или срок его хранения истёк.";
      case "onboarding_busy":
        return "Сервер сейчас разбирает другие пакеты: повторите разбор через минуту. Ничего не изменено.";
      case "storage_busy":
        return "Хранилище занято другой операцией: повторите разбор через несколько секунд.";
      default:
        return `Разбор не повторён: ${err.message}`;
    }
  }

  async function reparse(targets: Pick<OnboardingItem, "item_id" | "revision">[]): Promise<string> {
    if (!batch || closed || busy !== null || targets.length === 0) return "";
    setBusy("reparse");
    setPlan(null);
    const ids = new Set(targets.map((t) => t.item_id));
    const name = (id: string) => `«${items.find((i) => i.item_id === id)?.display_name ?? id}»`;
    let latest: OnboardingBatch | null = null;
    let failure: string | null = null;
    try {
      for (let i = 0; i < targets.length; i += 200) {
        const chunk = targets.slice(i, i + 200);
        latest = await api.onboardingReparse(batch.batch_id, {
          item_ids: chunk.map((t) => t.item_id),
          expected_revisions: Object.fromEntries(chunk.map((t) => [t.item_id, t.revision])),
        });
      }
    } catch (err) {
      failure = reparseError(err, name);
      latest = await api.onboardingBatch(batch.batch_id).catch(() => null); // show what is there now
    }
    if (latest) setBatch(latest);
    setSelected((prev) => new Set([...prev].filter((id) => !ids.has(id))));
    if (open && ids.has(open)) setInspectorVersion((v) => v + 1);
    setBusy(null);
    const after = (latest?.items ?? []).filter((i) => ids.has(i.item_id));
    const parsed = after.filter((i) => !isFailed(i));
    if (failure) return parsed.length ? `${failure} Разобрано заново: ${parsed.length} из ${targets.length}.` : failure;
    const still = after.filter(isFailed);
    const list = still.slice(0, 5).map((i) => `«${i.display_name}»`).join(", ") + (still.length > 5 ? " …" : "");
    return (
      `Разбор повторён: разобрано ${parsed.length} из ${targets.length}` +
      (still.length ? `; снова с ошибкой: ${list} — см. диагностику файла` : "") +
      ". Черновики не созданы: отметьте разобранные файлы и проверьте выбор."
    );
  }

  async function retrySelected() {
    if (!batch || closed || busy !== null || selectedRetry.length === 0) return;
    setStatus(`Повтор разбора: ${files(selectedRetry.length)}…`);
    const text = await reparse(selectedRetry);
    setStatus(text);
    focusAfter(() => (retryRef.current?.isConnected ? retryRef.current : statusRef.current));
  }

  async function review() {
    if (!batch) return;
    setBusy("preview");
    setStatus(null);
    try {
      setPlan(await api.onboardingPreview(batch.batch_id, selectedReady.map((i) => i.item_id)));
      setPlanKey(newRequestId());
      setInterrupted(false);
      focusAfter(() => planRef.current);
    } catch (err) {
      setStatus(err instanceof ApiError ? err.message : "Проверка выбора не удалась.");
      focusAfter(() => checkRef.current);
    } finally {
      setBusy(null);
    }
  }

  async function confirm() {
    if (!batch || !plan || busy) return;
    setBusy("confirm");
    setStatus(null);
    try {
      const res = await api.onboardingConfirm(batch.batch_id, {
        expected_revision: plan.revision,
        fingerprint: plan.fingerprint,
        item_ids: [...plan.planned.map((p) => p.item_id)],
        idempotency_key: planKey,
      });
      setResult(res);
      setSelected(new Set());
      setPlan(null);
      setInterrupted(false);
      focusAfter(() => resultRef.current);
      await load();
    } catch (err) {
      if (err instanceof ApiError && (err.code === "confirm_interrupted" || err.code === "storage_busy")) {
        // DEF-39: drafts created so far stay; the SAME request (key, fingerprint, files) resumes without doubles
        setStatus(interruptedText(err));
        setInterrupted(true);
        focusAfter(() => createRef.current);
        await load(); // the drafts that exist get their links (stored per file)
        return;
      }
      setStatus(
        err instanceof ApiError && err.status === 409 ? "План устарел: проверьте выбор заново." : err instanceof ApiError ? err.message : "Черновики не созданы.",
      );
      setPlan(null);
      focusAfter(() => checkRef.current);
    } finally {
      setBusy(null);
    }
  }

  /** «Готовая документация» on / off for the loaded batch: no re-analysis, only drafts created after it. */
  async function setReadyMode(on: boolean) {
    if (!batch || busy) return;
    setBusy("mode");
    setStatus(null);
    try {
      setBatch(await api.onboardingSetMode(batch.batch_id, on, batch.revision));
      setPlan(null);
      setStatus(
        on
          ? "Режим «Готовая документация» включён: новые документы получат статус approved (в силе после merge и синхронизации)."
          : "Режим «Готовая документация» выключен: новые документы останутся со статусом из файла.",
      );
    } catch (err) {
      setStatus(err instanceof ApiError ? err.message : "Режим не изменён.");
      void load();
    } finally {
      setBusy(null);
    }
  }

  /** The drafts of this import join ONE proposal batch: one check, one approval, one GitLab MR. */
  async function makeProposalBatch() {
    if (!batch || busy) return;
    setBusy("proposal-batch");
    setStatus(null);
    try {
      await api.onboardingProposalBatch(batch.batch_id);
      await load();
    } catch (err) {
      setStatus(err instanceof ApiError ? err.message : "Пакет на согласование не собран.");
    } finally {
      setBusy(null);
    }
  }

  async function cancel() {
    if (!batch) return;
    setBusy("cancel");
    try {
      setBatch(await api.onboardingCancel(batch.batch_id));
      setConfirmCancel(false);
      focusAfter(() => closedRef.current);
    } catch (err) {
      setStatus(err instanceof ApiError ? err.message : "Пакет не отменён.");
      focusAfter(() => keepRef.current);
    } finally {
      setBusy(null);
    }
  }

  function openItem(itemId: string) {
    setTab("files");
    setOnlyDisputed(false);
    setOpen(itemId);
  }

  function acceptCompatible() {
    if (!batch || closed || selectedReady.length === 0 || busy !== null) return;
    setStatus(null);
    setAcceptTargets(selectedReady.map((i) => ({ item_id: i.item_id, revision: i.revision })));
  }

  function accepted(res: OnboardingAcceptResult) {
    const targets = acceptTargets ?? [];
    setAcceptTargets(null);
    setPlan(null);
    setStatus(`${acceptSummary(res, targets.length)} Файлы не отмечены проверенными: откройте каждый и проверьте решения.`);
    if (open && targets.some((t) => t.item_id === open)) setInspectorVersion((v) => v + 1);
    focusAfter(() => statusRef.current);
    void load();
  }

  // DEF-12: the stored per-file outcomes (they survive a reload) plus this tab's last confirm, one entry per file
  const outcomes: [string, OnboardingOutcome][] = items.filter((i) => i.outcome).map((i) => [i.item_id, i.outcome as OnboardingOutcome]);
  for (const [itemId, outcome] of Object.entries(result?.outcomes ?? {})) if (!outcomes.some(([id]) => id === itemId)) outcomes.push([itemId, outcome]);
  const createdCount = outcomes.filter(([, o]) => o.state === "draft_created").length;
  const failedCount = outcomes.length - createdCount;
  const bulkOff = closed || selectedReady.length === 0 || busy !== null;
  return (
    <div className="onboarding">
      <PageToolbar
        crumbs={[{ label: "Документы", to: "/documents" }, { label: "Массовый импорт" }]}
        actions={
          batchId ? (
            <Button size="sm" onClick={() => setParams({})}>
              Новый пакет
            </Button>
          ) : null
        }
      />
      <h1 className="onb-title">Массовый импорт</h1>
      <Stepper step={step} />
      {!batchId ? <UploadStep onBatch={(b) => setParams({ batch: b.batch_id })} /> : null}
      {batchId && error ? <ErrorState error={error} title="Пакет не открывается" onRetry={() => void load()} /> : null}
      {batchId && !batch && !error ? <Loading label="Открываю пакет…" /> : null}
      {batch ? (
        <>
          <section className="onb-summary" aria-label="Сводка пакета">
            <p>
              Файлов: <strong>{batch.counts.total}</strong> · разобрано {batch.counts.parsed} · ошибок {batch.counts.invalid} · не поддерживается{" "}
              {batch.counts.unsupported} · дубликатов {batch.counts.duplicate} · конфликтов {batch.counts.conflict} · изменений существующих{" "}
              {batch.counts.updates} · черновиков создано {batch.counts.draft_created}
            </p>
            <p className="muted">
              {lifecycle(batch)} База знаний, поиск и граф не меняются: черновики пройдут обычное ревью и merge в GitLab.
            </p>
            {batch.source_ready !== undefined ? (
              <label className="checkbox onb-ready">
                <input
                  type="checkbox"
                  checked={batch.source_ready}
                  disabled={closed || busy !== null}
                  onChange={(e) => void setReadyMode(e.target.checked)}
                />{" "}
                Готовая документация — тексты уже согласованы командой
                <span className="muted onb-ready__hint">
                  {" "}
                  {batch.source_ready
                    ? "Новые документы получат статус approved — в силе только после merge и синхронизации. Созданные ранее черновики не меняются."
                    : "Включите, если исходные документы уже утверждены: повторный AI-анализ не нужен."}{" "}
                  Предложения ИИ это не одобряет: их принимаете вы.
                </span>
              </label>
            ) : null}
          </section>
          {closed ? (
            <div ref={closedRef} tabIndex={-1} className="onb-closed">
              <Notice tone="warning">{CLOSED_SENTENCE[batch.state] ?? batch.state}: изменить его нельзя.</Notice>
            </div>
          ) : null}
          {hasSemantic || (semanticAvailable && !closed) ? (
            <AiRunPanel batchId={batch.batch_id} run={run} available={run?.available ?? semanticAvailable} locked={closed} onChanged={() => void load()} />
          ) : null}
          {hasSemantic && semantic ? <SemanticSummaryView view={semantic} /> : null}
          {hasSemantic ? (
            <SegmentedControl<"files" | "semantic" | "graph">
              label="Вид пакета"
              className="onb-tabs"
              options={[
                { value: "files", label: "Файлы" },
                { value: "semantic", label: "Сущности и связи" },
                { value: "graph", label: "Предварительный граф" },
              ]}
              value={tab}
              onChange={setTab}
            />
          ) : null}
          {tab === "semantic" && hasSemantic ? (
            semantic ? (
              <SemanticEntitiesView
                batchId={batch.batch_id}
                view={semantic}
                locked={closed}
                onChanged={(next) => {
                  if (next) {
                    setSemantic(next);
                    setSemanticVersion((v) => v + 1);
                  } else void loadSemantic();
                  void load();
                }}
                onOpenItem={openItem}
                nameOf={(itemId) => items.find((i) => i.item_id === itemId)?.path ?? itemId}
              />
            ) : (
              <Loading label="Загружаю смысловой вид пакета…" />
            )
          ) : null}
          {tab === "graph" && hasSemantic ? <PreviewGraphView batchId={batch.batch_id} version={semanticVersion} /> : null}
          {tab === "files" ? (
            <>
              {batch.importance_counts ? (
                <ImportancePanel
                  batch={batch}
                  selectedIds={selectedReady.map((i) => i.item_id)}
                  locked={closed}
                  onApplied={(message) => {
                    setStatus(message);
                    setPlan(null);
                    if (open) setInspectorVersion((v) => v + 1);
                    void load();
                  }}
                />
              ) : null}
              <div className="onb-filters" role="group" aria-label="Фильтры файлов">
                <label>
                  Тип{" "}
                  <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
                    <option value="">любой</option>
                    {docTypes.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Тег{" "}
                  <select value={tagFilter} onChange={(e) => setTagFilter(e.target.value)}>
                    <option value="">любой</option>
                    {docTags.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Готовность{" "}
                  <select value={readiness} onChange={(e) => setReadiness(e.target.value)}>
                    {Object.entries(READINESS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                {typeFilter || tagFilter || readiness ? (
                  <span className="muted">
                    Показано: {shown.length} из {items.length}
                  </span>
                ) : null}
              </div>
              <div className="onb-bulk" role="group" aria-label="Действия с выбранными файлами">
                <Button
                  ref={selectReadyRef}
                  size="sm"
                  disabled={closed || ready.length === 0}
                  onClick={() => setSelected(new Set([...selected, ...ready.map((i) => i.item_id)]))}
                >
                  Выбрать готовые ({ready.length})
                </Button>
                {typeFilter || tagFilter || readiness ? (
                  <Button
                    size="sm"
                    disabled={closed || !shown.some(eligible)}
                    onClick={() => setSelected(new Set([...selected, ...shown.filter(eligible).map((i) => i.item_id)]))}
                  >
                    Выбрать показанные ({shown.filter(eligible).length})
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  disabled={selected.size === 0}
                  onClick={() => {
                    setSelected(new Set());
                    setPlan(null);
                    focusAfter(() => selectReadyRef.current);
                  }}
                >
                  Снять выбор
                </Button>
                <Button
                  size="sm"
                  aria-disabled={bulkOff || !batch.ai_available || undefined}
                  title={batch.ai_available ? undefined : "Языковая модель не подключена"}
                  onClick={() => void suggest()}
                >
                  Подсказки ИИ для выбранных
                </Button>
                <span className="onb-bulk__template">
                  <label htmlFor={bulkTemplateId}>Шаблон для выбранных</label>
                  <select id={bulkTemplateId} value={bulkTemplate} disabled={closed} onChange={(e) => setBulkTemplate(e.target.value)}>
                    <option value="">— выберите —</option>
                    {templates.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.title}
                      </option>
                    ))}
                    <option value={NO_TEMPLATE}>Без шаблона</option>
                  </select>
                  <Button size="sm" aria-disabled={bulkOff || !bulkTemplate || undefined} onClick={() => void applyToSelected("template")}>
                    Назначить шаблон ({selectedReady.length})
                  </Button>
                </span>
                <Button size="sm" aria-disabled={bulkOff || undefined} onClick={() => void applyToSelected("exclude")}>
                  Исключить выбранные ({selectedReady.length})
                </Button>
                {hasSemantic ? (
                  <Button size="sm" aria-disabled={bulkOff || undefined} onClick={acceptCompatible}>
                    Принять совместимое для выбранных ({selectedReady.length})
                  </Button>
                ) : null}
                {disputed.size > 0 ? (
                  <label className="checkbox onb-bulk__filter">
                    <input type="checkbox" checked={onlyDisputed} onChange={(e) => setOnlyDisputed(e.target.checked)} /> Только спорные ({disputed.size})
                  </label>
                ) : null}
                {failedRetryable.length > 0 ? (
                  <span className="onb-bulk__retry">
                    <Button
                      size="sm"
                      disabled={closed}
                      onClick={() => setSelected(new Set([...selected, ...failedRetryable.map((i) => i.item_id)]))}
                    >
                      Выбрать для повтора разбора ({failedRetryable.length})
                    </Button>
                    <Button ref={retryRef} size="sm" aria-disabled={closed || selectedRetry.length === 0 || busy !== null || undefined} onClick={() => void retrySelected()}>
                      Повторить разбор ({selectedRetry.length})
                    </Button>
                  </span>
                ) : null}
                <span className="muted">
                  Выбрано: {selected.size}
                  {selectedRetry.length ? ` (к повтору разбора: ${selectedRetry.length})` : ""}
                </span>
              </div>
              {status ? (
                <p ref={statusRef} tabIndex={-1} className="onb-message" role="status">
                  {status}
                </p>
              ) : null}
              <div className={`onb-layout${open ? " onb-layout--open" : ""}${open && wide ? " onb-layout--wide" : ""}`}>
                <div className="onb-table-wrap">
                  <table className="onb-table" ref={tableRef}>
                    <caption className="visually-hidden">Файлы пакета</caption>
                    <thead>
                      <tr>
                        <th scope="col">
                          <span className="visually-hidden">Выбор</span>
                        </th>
                        <th scope="col" className="onb-col-file">
                          Файл
                        </th>
                        <th scope="col">Состояние</th>
                        <th scope="col">Операция</th>
                        <th scope="col" className="onb-col-id">
                          Тип / шаблон
                        </th>
                        <th scope="col" className="onb-col-id">
                          ID
                        </th>
                        <th scope="col">Связи</th>
                        <th scope="col">Замечания</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shown.map((item) => (
                        <tr key={item.item_id} data-item={item.item_id} className={open === item.item_id ? "onb-row--open" : undefined}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Выбрать «${item.display_name}»`}
                              checked={selected.has(item.item_id)}
                              disabled={closed || !(eligible(item) || retryable(item))}
                              onChange={(e) => toggle(item.item_id, e.target.checked)}
                            />
                          </td>
                          <td className="onb-col-file">
                            <button type="button" className="link-button onb-file" title={item.display_name} onClick={() => setOpen(item.item_id)}>
                              {item.display_name}
                            </button>
                            {item.path !== item.display_name ? (
                              <span className="muted onb-file__path" title={item.path}>
                                {item.path}
                              </span>
                            ) : null}
                          </td>
                          <td>
                            <span className={`onb-status onb-status--${item.status}`}>{STATUS_LABEL[item.status] ?? item.status}</span>
                            {item.outcome?.state === "draft_created" && item.outcome.proposal_id ? (
                              <Link className="onb-draft-link" to={`/proposals/${item.outcome.proposal_id}`}>
                                {draftLabel(item.outcome)}
                              </Link>
                            ) : null}
                            {item.needs_review ? <span className="onb-needs">нужна проверка</span> : null}
                          </td>
                          <td>{OPERATION_LABEL[item.proposed_operation]}</td>
                          <td className="onb-col-id">
                            <span className="onb-id" title={[item.doc_type, item.template_id].filter(Boolean).join(" / ") || undefined}>
                              {[item.doc_type, item.template_id].filter(Boolean).join(" / ") || "—"}
                            </span>{" "}
                            <ImportanceMark value={item.importance} compact />
                          </td>
                          <td className="onb-col-id">
                            <span className="onb-id" title={item.existing_doc?.document_id ?? item.document_id ?? undefined}>
                              {item.existing_doc?.document_id ?? item.document_id ?? "выделит сервер"}
                            </span>
                          </td>
                          <td>{item.links}</td>
                          <td>
                            {remarks(item)}
                            {item.risky_markup ? <span className="onb-risky">опасная разметка</span> : null}
                            {item.duplicates.length ? <span className="onb-dup"> {item.duplicates[0]?.message}</span> : null}
                            {!item.errors && !item.warnings && !item.duplicates.length && !item.risky_markup ? "—" : ""}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {open ? (
                  <ItemInspector
                    batchId={batch.batch_id}
                    itemId={open}
                    path={items.find((i) => i.item_id === open)?.path}
                    version={inspectorVersion}
                    onRetry={(target) => reparse([target])}
                    templates={templates}
                    locked={closed}
                    onChanged={() => void load()}
                    onClose={closeInspector}
                    wide={wide}
                    onToggleWide={() => setWide((w) => !w)}
                  />
                ) : null}
              </div>
            </>
          ) : null}
          {acceptTargets ? (
            <AcceptDialog batchId={batch.batch_id} targets={acceptTargets} onClose={() => setAcceptTargets(null)} onApplied={accepted} />
          ) : null}

          <section className="onb-confirm" aria-labelledby="onb-confirm-title">
            <h2 id="onb-confirm-title" className="onb-section-title">
              Создание черновиков
            </h2>
            {!plan ? (
              <Button ref={checkRef} variant="secondary" disabled={closed || selectedReady.length === 0 || busy !== null} onClick={() => void review()}>
                Проверить выбор ({selectedReady.length})
              </Button>
            ) : (
              <div ref={planRef} tabIndex={-1} className="onb-plan" role="region" aria-label="План создания черновиков">
                <p>
                  Будет создано черновиков: <strong>{plan.planned.length}</strong> (новых документов {plan.creates}, изменений существующих {plan.updates}).
                  Не выбрано: {plan.skipped.length}.
                </p>
                {plan.blocked.length > 0 ? (
                  <Notice tone="danger">
                    Нельзя создать как есть:
                    <ul>
                      {plan.blocked.map((b) => (
                        <li key={b.item_id}>
                          {b.path}: {b.errors.map((e) => e.message).join(" ")}
                        </li>
                      ))}
                    </ul>
                  </Notice>
                ) : null}
                {plan.planned.some((x) => (x.warnings ?? []).length > 0) ? (
                  <details className="onb-plan__warnings">
                    <summary>
                      Предупреждения (не блокируют):{" "}
                      {plan.planned.reduce((n, x) => n + (x.warnings ?? []).length, 0)} у{" "}
                      {files(plan.planned.filter((x) => (x.warnings ?? []).length > 0).length)}
                    </summary>
                    <ul>
                      {plan.planned
                        .filter((x) => (x.warnings ?? []).length > 0)
                        .map((x) => (
                          <li key={x.item_id}>
                            {x.path}: {(x.warnings ?? []).map((w) => w.message).join(" ")}
                          </li>
                        ))}
                    </ul>
                  </details>
                ) : null}
                {batch.source_ready ? (
                  <p className="muted">
                    Готовая документация: новых документов со статусом approved — {plan.planned.filter((x) => x.doc_status === "approved").length}. Статус
                    вступит в силу только после merge и синхронизации.
                  </p>
                ) : null}
                <p className="muted">Черновики не утверждаются и не попадают в поиск: дальше — обычное ревью, merge request в GitLab и синхронизация.</p>
                <div className="onb-plan__actions">
                  <Button
                    ref={createRef}
                    variant="primary"
                    disabled={plan.blocked.length > 0 || plan.planned.length === 0 || busy !== null}
                    onClick={() => void confirm()}
                  >
                    {interrupted ? "Повторить создание черновиков" : "Создать черновики"} ({plan.planned.length})
                  </Button>
                  <Button
                    onClick={() => {
                      setPlan(null);
                      focusAfter(() => checkRef.current);
                    }}
                  >
                    Изменить выбор
                  </Button>
                </div>
              </div>
            )}
            {outcomes.length > 0 ? (
              <div ref={resultRef} tabIndex={-1} className="onb-result" role="region" aria-label="Результат создания черновиков">
                {result ? (
                  <p role="status">
                    Создано черновиков: <strong>{result.created}</strong>
                    {result.failed ? `, не создано: ${result.failed}` : ""}.
                  </p>
                ) : (
                  <p>
                    Черновики по этому пакету: создано <strong>{createdCount}</strong>
                    {failedCount ? `, не создано: ${failedCount}` : ""}.
                  </p>
                )}
                <ul>
                  {outcomes.map(([itemId, outcome]) => {
                    const item = items.find((i) => i.item_id === itemId);
                    return (
                      <li key={itemId}>
                        <span className="onb-result__file">{item?.display_name ?? itemId}</span>:{" "}
                        {outcome.state === "draft_created" && outcome.proposal_id ? (
                          <Link to={`/proposals/${outcome.proposal_id}`}>{draftLabel(outcome)}</Link>
                        ) : outcome.state === "draft_created" ? (
                          draftLabel(outcome)
                        ) : (
                          <span className="onb-fail">не создан — {outcome.message}</span>
                        )}
                      </li>
                    );
                  })}
                </ul>
                <p className="muted">
                  Черновики — в разделе <Link to="/proposals">Предложения</Link>: отправьте их на ревью по одному или согласуйте пакетом ниже; в базе
                  знаний они появятся после merge и синхронизации.
                </p>
              </div>
            ) : null}
            {createdCount > 0 && batch.proposal_batch_id === null ? (
              <div className="onb-to-batch">
                <Button variant="primary" disabled={busy !== null} onClick={() => void makeProposalBatch()}>
                  Собрать пакет на согласование ({createdCount})
                </Button>
                <span className="muted">
                  {" "}
                  Одна проверка, одно согласование и один Merge Request в GitLab на все черновики — без согласования каждого по отдельности.
                </span>
              </div>
            ) : null}
            {!closed ? (
              confirmCancel ? (
                <div className="onb-cancel" role="group" aria-labelledby={cancelQuestionId}>
                  <span id={cancelQuestionId}>Отменить пакет? Загруженный текст будет удалён; созданные черновики останутся.</span>
                  <Button size="sm" variant="danger" disabled={busy !== null} onClick={() => void cancel()}>
                    Отменить пакет
                  </Button>
                  <Button
                    ref={keepRef}
                    size="sm"
                    onClick={() => {
                      setConfirmCancel(false);
                      focusAfter(() => cancelRef.current);
                    }}
                  >
                    Не отменять
                  </Button>
                </div>
              ) : (
                <Button
                  ref={cancelRef}
                  size="sm"
                  variant="quiet"
                  onClick={() => {
                    setConfirmCancel(true);
                    focusAfter(() => keepRef.current);
                  }}
                >
                  Отменить пакет…
                </Button>
              )
            ) : null}
          </section>
          {batch.proposal_batch_id ? <ProposalBatchPanel batchId={batch.proposal_batch_id} /> : null}
        </>
      ) : null}
    </div>
  );
}
