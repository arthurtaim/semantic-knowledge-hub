import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type {
  CandidateConflict,
  CandidateEndpoint,
  CandidateReview,
  DiscoveryRun,
  DiscoveryStatus,
  PromotionPreview,
  PromotionResult,
  RelationCandidate,
} from "../api/types";
import { EmptyState, ErrorState, Loading, Notice } from "../components/Feedback";
import { GraphViewsNav } from "../components/GraphViewsNav";
import { Button } from "../components/ui/Button";
import { ENTITY_KIND_LABEL, ENTITY_KIND_ORDER, HIDDEN_ENTITY_LABEL, PREDICATE_LABEL, entityChoiceLabel, parseEntityId, shortRevision } from "../lib/entityGraph";
import { pluralRu } from "../lib/labels";
import { quoteHref } from "../lib/quoteLink";
import { newRequestId } from "../lib/requestId";

/**
 * `/graph/discovery` — «Связи на проверке» (M10, docs/RELATIONSHIP_DISCOVERY.md). Relationship candidates are
 * hypotheses found in approved documents (rules, optionally a model): each shows the exact quote, the document and
 * revision, how it was found and what contradicts it. A person accepts, rejects or corrects each one; accepted relations
 * become ordinary drafts of the source documents after a side-effect-free check — and graph facts only after review,
 * merge and synchronisation.
 */

const STATES: { value: string; label: string }[] = [
  { value: "open", label: "Открытые" },
  { value: "accepted_for_submission", label: "Принятые" },
  { value: "submitted", label: "Отправленные" },
  { value: "materialized_verified", label: "В графе" },
  { value: "rejected", label: "Отклонённые" },
  { value: "stale", label: "Устаревшие" },
  { value: "all", label: "Все" },
];

const STATE_LABEL: Record<string, string> = {
  pending_review: "Ждёт решения",
  accepted_for_submission: "Принята — не отправлена",
  rejected: "Отклонена",
  needs_more_evidence: "Нужно больше данных",
  stale: "Документ изменился",
  submitted: "Черновик создан",
  materialized_verified: "Подтверждена в графе",
  draft_rejected: "Черновик отклонён",
};

/**
 * DEF-31: what a run really did — how many documents the model read, how many only the rules, how many failed — and
 * the run's own note (e.g. «Модель проверила 3 из 12 документов: исчерпан лимит…»). Nothing is implied beyond it.
 */
function RunSummary({ run, title, live = false }: { run: DiscoveryRun; title: string; live?: boolean }) {
  const counted = run.documents_model !== undefined || run.documents_rules_only !== undefined;
  const failed = run.documents_failed ?? 0;
  const skipped = [
    run.unsupported ? `отброшено без опоры ${run.unsupported}` : null,
    run.suppressed ? `ранее отклонённых не показано ${run.suppressed}` : null,
    run.superseded ? `уже исправленных человеком не создано ${run.superseded}` : null,
  ].filter(Boolean);
  if (run.withheld) {
    // PRE-05: the counts were withheld by the server (zeros), never shown as if they were the run's result
    return (
      <div className="discovery__run" role={live ? "status" : undefined}>
        <p>
          {title}: {RUN_STATE[run.state]}.
        </p>
        {run.note ? <p className="muted">{run.note}</p> : null}
      </div>
    );
  }
  return (
    <div className="discovery__run" role={live ? "status" : undefined}>
      <p>
        {title}: {RUN_STATE[run.state]} — документов {run.documents_done} из {run.documents_total}, новых гипотез {run.candidates}
        {skipped.length ? `; ${skipped.join(", ")}` : ""}.
      </p>
      {counted ? (
        <p className={failed ? "discovery__run-counts discovery__run-failed" : "discovery__run-counts"}>
          Проверила модель: {run.documents_model ?? 0} из {run.documents_total} · только правила: {run.documents_rules_only ?? 0}
          {failed ? ` · с ошибкой: ${failed}` : ""}
        </p>
      ) : null}
      {run.note ? <p className="muted">{run.note}</p> : null}
    </div>
  );
}

/** DEF-30: what kind of statement of another document a candidate runs into. */
const CONFLICT_LABEL: Record<string, string> = {
  negation: "Отрицается",
  opposite_direction: "Обратное направление",
  competing_constraint: "Другое ограничение (предупреждение)",
};

/** Accepting needs a reason unless the server says this conflict is a warning only. */
const requiresReason = (x: CandidateConflict) => x.requires_reason !== false;

/** How a promotion draft ended without merge (journal event `draft_rejected`, `after.draft_outcome`, DEF-45). */
const DRAFT_OUTCOME: Record<string, string> = {
  rejected: "черновик отклонён на ревью",
  merge_request_closed: "MR закрыт в GitLab без merge",
  conflict: "конфликт при merge",
  deleted: "черновик удалён",
};

/** The last `draft_rejected` event of a candidate: how its draft ended and the reviewer's comment. */
function useDraftOutcome(c: RelationCandidate): { outcome: string | null; reason: string | null } | null {
  const [found, setFound] = useState<{ outcome: string | null; reason: string | null } | null>(null);
  const rejected = c.review_state === "draft_rejected";
  useEffect(() => {
    if (!rejected) return undefined;
    let active = true;
    api
      .discoveryCandidate(c.id)
      .then((d) => {
        const event = [...d.events].reverse().find((e) => e.action === "draft_rejected");
        const outcome = event?.after?.draft_outcome;
        if (active) setFound({ outcome: typeof outcome === "string" ? outcome : null, reason: event?.reason ?? null });
      })
      .catch(() => active && setFound(null));
    return () => {
      active = false;
    };
  }, [c.id, c.revision, rejected]);
  return rejected ? found : null;
}

const RUN_STATE: Record<DiscoveryRun["state"], string> = {
  queued: "в очереди",
  running: "идёт",
  completed: "готово",
  completed_rules_only: "готово (только правила)",
  failed: "ошибка",
  interrupted: "прерван",
};

function err(e: unknown): ApiError {
  return e instanceof ApiError ? e : new ApiError(0, "client_error", String(e), null);
}

/** What a preview depends on for one candidate: a reload that changes it makes the preview stale (DEF-33). */
function previewKey(c: RelationCandidate): string {
  return `${c.revision}|${c.source_revision}|${c.review_state}`;
}

/**
 * DEF-34: «STAGE» → the entity it resolved to — name (a link to its card), key, kind and scope, all from the candidate
 * (the reader's graph names it). An end the reader's graph does not name is «скрытая сущность»: no key, no link.
 */
function ResolvedEndpoint({ ep }: { ep: CandidateEndpoint }) {
  if (ep.resolution !== "resolved" || !ep.entity_id) return null;
  if (!ep.entity_name) {
    return (
      <p className="candidate__endpoint candidate__endpoint--resolved">
        «{ep.label}» → {HIDDEN_ENTITY_LABEL}
      </p>
    );
  }
  const { kind, key } = parseEntityId(ep.entity_id);
  const kindOf = ep.kind ?? kind;
  return (
    <p className="candidate__endpoint candidate__endpoint--resolved">
      «{ep.label}» → <Link to={`/graph/entities?entity=${encodeURIComponent(ep.entity_id)}`}>{ep.entity_name}</Link> · {key}
      {kindOf ? ` · ${ENTITY_KIND_LABEL[kindOf]}` : ""}
      {ep.entity_scope ? ` · область ${ep.entity_scope}` : ""}
    </p>
  );
}

function endpointNote(ep: CandidateEndpoint): string | null {
  if (ep.resolution === "resolved") return null;
  if (ep.resolution === "ambiguous") {
    const n = ep.candidates.length;
    return `«${ep.label}» неоднозначно: ${pluralRu(n, "подходит", "подходят", "подходят")} ${n} ${pluralRu(n, "сущность", "сущности", "сущностей")} — выберите одну`;
  }
  if (ep.proposed_key) return `новая сущность ${ep.proposed_key}`;
  return `«${ep.label}»: задайте ключ новой сущности`;
}

export function RelationshipDiscoveryPage() {
  const [params, setParams] = useSearchParams();
  const state = params.get("state") ?? "open";
  const [status, setStatus] = useState<DiscoveryStatus | null>(null);
  const [items, setItems] = useState<RelationCandidate[] | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [runs, setRuns] = useState<DiscoveryRun[]>([]);
  const [mode, setMode] = useState<"auto" | "rules" | "model">("auto");
  const [running, setRunning] = useState<DiscoveryRun | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // the preview and the exact selection it was made for (with each candidate as it was then): a changed selection, a
  // review, or a reload that shows one of them changed drops it; an answer to an older selection is ignored (DEF-33)
  const [preview, setPreview] = useState<{ ids: string[]; plan: PromotionPreview; seen: Record<string, string> } | null>(null);
  const selectionVersion = useRef(0);
  const [result, setResult] = useState<PromotionResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const submitting = useRef(false);

  const load = useCallback(async () => {
    try {
      const page = await api.discoveryCandidates({ state: state === "open" ? undefined : state });
      setItems(page.items);
      setCounts(page.counts);
      setLoadError(null);
    } catch (e) {
      setLoadError(err(e));
    }
  }, [state]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    api.discoveryStatus().then(setStatus).catch(() => setStatus(null));
    api.discoveryRuns().then(setRuns).catch(() => setRuns([]));
  }, []);

  useEffect(() => {
    if (!running || !["queued", "running"].includes(running.state)) return;
    const timer = window.setTimeout(() => {
      api
        .discoveryRun(running.id)
        .then((next) => {
          setRunning(next);
          if (!["queued", "running"].includes(next.state)) {
            setRuns((prev) => [next, ...prev.filter((r) => r.id !== next.id)]);
            void load();
          }
        })
        .catch((e: unknown) => setActionError(err(e)));
    }, 800);
    return () => window.clearTimeout(timer);
  }, [running, load]);

  async function startRun() {
    setActionError(null);
    try {
      setRunning(await api.discoveryStart({ mode }));
    } catch (e) {
      setActionError(err(e));
    }
  }

  /** Anything that changes what a submit would send: the shown preview no longer applies. */
  function dropPreview() {
    selectionVersion.current += 1;
    setPreview(null);
  }

  // a reload may show a previewed candidate changed (another reviewer, a new run) or a selected one no longer accepted
  useEffect(() => {
    if (!items) return;
    const byId = new Map(items.map((c) => [c.id, c]));
    const leaving = [...selected].filter((id) => {
      const c = byId.get(id);
      return c !== undefined && c.review_state !== "accepted_for_submission";
    });
    const changed = preview?.ids.some((id) => {
      const c = byId.get(id);
      return c !== undefined && previewKey(c) !== preview.seen[id];
    });
    if (leaving.length) setSelected((prev) => new Set([...prev].filter((id) => !leaving.includes(id))));
    if (preview && (leaving.length || changed)) dropPreview();
  }, [items, selected, preview]);

  // a refused decision is shown on its own card (e.g. `422 rejection_reason_required`, DEF-44), not at the page top
  const [reviewError, setReviewError] = useState<{ id: string; error: ApiError } | null>(null);

  async function reviewOne(candidate: RelationCandidate, payload: Omit<CandidateReview, "expected_source_revision" | "expected_revision">) {
    setActionError(null);
    setReviewError(null);
    dropPreview(); // a reviewed candidate changes what a submit would send: check it again
    try {
      await api.discoveryReview(candidate.id, {
        expected_source_revision: candidate.source_revision,
        expected_revision: candidate.revision,
        ...payload,
      });
      await load();
    } catch (e) {
      setReviewError({ id: candidate.id, error: err(e) });
      await load();
    }
  }

  async function check() {
    setActionError(null);
    setResult(null);
    const version = selectionVersion.current;
    const ids = [...selected];
    const byId = new Map((items ?? []).map((c) => [c.id, c]));
    const seen = Object.fromEntries(ids.map((id) => [id, byId.has(id) ? previewKey(byId.get(id)!) : ""]));
    try {
      const plan = await api.discoveryPreview(ids);
      // the selection changed while the check ran: this preview is for a set nobody has selected any more
      if (version === selectionVersion.current) setPreview({ ids, plan, seen });
    } catch (e) {
      setActionError(err(e));
    }
  }

  async function submit() {
    if (submitting.current || !preview) return;
    submitting.current = true;
    setBusy(true);
    try {
      // exactly the previewed candidates, bound by the preview's fingerprint: never a diff nobody saw
      setResult(await api.discoverySubmit(preview.ids, newRequestId(), preview.plan.fingerprint));
      setPreview(null);
      setSelected(new Set());
      await load();
    } catch (e) {
      setActionError(err(e));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  const groups = useMemo(() => {
    const map = new Map<string, RelationCandidate[]>();
    for (const item of items ?? []) map.set(item.source_doc_id, [...(map.get(item.source_doc_id) ?? []), item]);
    return [...map.entries()];
  }, [items]);

  return (
    <div className="discovery">
      <GraphViewsNav current="/graph/discovery" />
      <header className="entity-graph__head">
        <h1>Связи на проверке</h1>
        <p className="muted">
          Гипотезы о связях систем, интеграций, датасетов и ограничений, найденные в утверждённых документах. Они не становятся
          фактами графа сами: принятая связь превращается в черновик изменения документа и попадает в граф только после ревью,
          merge и синхронизации.
        </p>
      </header>
      {status?.note ? <Notice tone="info"><p>{status.note}</p></Notice> : null}
      <section className="discovery__runs" aria-labelledby="discovery-runs-title">
        <h2 id="discovery-runs-title">Поиск связей</h2>
        <div className="discovery__run-bar">
          <label htmlFor="discovery-mode">Способ</label>
          <select id="discovery-mode" value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}>
            <option value="auto">Авто (модель, если подключена)</option>
            <option value="rules">Только правила</option>
            <option value="model" disabled={!status?.model_available}>
              С языковой моделью
            </option>
          </select>
          <Button size="sm" onClick={() => void startRun()} disabled={running !== null && ["queued", "running"].includes(running.state)}>
            Найти связи
          </Button>
        </div>
        {running ? <RunSummary run={running} title="Прогон" live /> : null}
        {runs.length && !running ? <RunSummary run={runs[0]!} title="Последний прогон" /> : null}
      </section>
      <nav className="discovery__states" aria-label="Состояние кандидатов">
        {STATES.map((s) => (
          <button
            key={s.value}
            type="button"
            className={s.value === state ? "graph-views__link graph-views__link--current" : "graph-views__link"}
            aria-pressed={s.value === state}
            onClick={() => setParams(s.value === "open" ? {} : { state: s.value })}
          >
            {s.label}
            {s.value !== "open" && s.value !== "all" && counts[s.value] ? ` (${counts[s.value]})` : ""}
          </button>
        ))}
      </nav>
      {actionError ? <ErrorState error={actionError} title="Действие не выполнено" /> : null}
      {loadError ? <ErrorState error={loadError} title="Кандидаты не загружены" /> : null}
      {items === null && !loadError ? <Loading label="Загрузка кандидатов…" /> : null}
      {items !== null && items.length === 0 ? (
        <EmptyState title="Кандидатов нет">
          <p>Запустите поиск связей или выберите другое состояние.</p>
        </EmptyState>
      ) : null}
      {groups.map(([docId, list]) => (
        <section key={docId} className="discovery__group" aria-label={`${list[0]!.source_title} (${docId})`}>
          {/* the document only: each card carries the revision it was found in (DEF-35) */}
          <h2>
            <Link to={`/documents/${docId}`}>{list[0]!.source_title}</Link> <code className="doc-id">{docId}</code>
          </h2>
          {list.map((c) => (
            <CandidateCard
              key={c.id}
              candidate={c}
              selected={selected.has(c.id)}
              onSelect={(on) => {
                dropPreview(); // another selection needs its own «Проверить отправку»
                setSelected((prev) => {
                  const next = new Set(prev);
                  if (on) next.add(c.id);
                  else next.delete(c.id);
                  return next;
                });
              }}
              onReview={(payload) => void reviewOne(c, payload)}
              error={reviewError?.id === c.id ? reviewError.error : null}
            />
          ))}
        </section>
      ))}
      {selected.size > 0 || preview || result ? (
        <section className="discovery__submit" aria-labelledby="discovery-submit-title">
          <h2 id="discovery-submit-title">Отправка принятых связей</h2>
          <Button size="sm" onClick={() => void check()} disabled={selected.size === 0}>
            Проверить отправку ({selected.size})
          </Button>
          {preview ? (
            <div className="discovery__preview">
              <p>{preview.plan.note}</p>
              {preview.plan.documents.map((d) => (
                <div key={d.document_id} className="discovery__plan">
                  <h3>
                    {d.document_title} <code className="doc-id">{d.document_id}</code>
                  </h3>
                  {d.valid ? null : (
                    <Notice tone="danger">
                      <ul>
                        {d.issues.map((i, n) => (
                          <li key={n}>{i.message}</li>
                        ))}
                      </ul>
                    </Notice>
                  )}
                  {d.impact.new_entities.length ? <p>Новые сущности: {d.impact.new_entities.map((e) => e.name).join(", ")}</p> : null}
                  <pre className="discovery__diff" aria-label={`Изменение ${d.document_id}`}>
                    {d.diff
                      .filter((l) => l.kind === "add" || l.kind === "remove")
                      .map((l) => `${l.kind === "add" ? "+" : "−"} ${l.text}`)
                      .join("\n")}
                  </pre>
                </div>
              ))}
              <Button onClick={() => void submit()} disabled={busy || preview.plan.documents.some((d) => !d.valid)}>
                Создать черновики ({preview.ids.length})
              </Button>
            </div>
          ) : null}
          {result ? (
            <div role="status">
              <p>{result.note}</p>
              <ul>
                {result.proposals.map((p) => (
                  <li key={p.id}>
                    <Link to={`/proposals/${p.id}`}>черновик {p.document_id}</Link>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

function CandidateCard({
  candidate: c,
  selected,
  onSelect,
  onReview,
  error,
}: {
  candidate: RelationCandidate;
  selected: boolean;
  onSelect: (on: boolean) => void;
  onReview: (payload: Omit<CandidateReview, "expected_source_revision" | "expected_revision">) => void;
  error: ApiError | null;
}) {
  const [reason, setReason] = useState("");
  const [choice, setChoice] = useState<Record<"subject" | "object", string>>({ subject: "", object: "" });
  const [newKey, setNewKey] = useState<Record<"subject" | "object", { key: string; kind: string }>>({
    subject: { key: "", kind: c.subject.kind ?? "" },
    object: { key: "", kind: c.object.kind ?? "" },
  });
  const unresolved = (["subject", "object"] as const).filter(
    (side) => c[side].resolution === "ambiguous" || (c[side].resolution !== "resolved" && !c[side].proposed_key),
  );
  // DEF-35: found in an older revision than the document's current one — the server would refuse a decision
  const stale = c.review_state === "stale" || (c.current_source_revision !== null && c.current_source_revision !== c.source_revision);
  // DEF-45: a draft that ended without merge puts the decision back in the person's hands — never a silent «принят»
  const open = !stale && ["pending_review", "needs_more_evidence", "draft_rejected"].includes(c.review_state);
  const draftRejected = c.review_state === "draft_rejected";
  const draft = useDraftOutcome(c);
  // DEF-30: only a conflict that requires it makes the reason mandatory for «Принять»
  const reasonForAccept = c.conflicts.some(requiresReason);
  const reasonId = `reason-${c.id}`;
  const title = `${c.subject.label} ${PREDICATE_LABEL[c.predicate] ?? c.predicate} ${c.object.label}`;
  return (
    <article className="candidate" aria-label={title}>
      <header className="candidate__head">
        {c.review_state === "accepted_for_submission" ? (
          <label className="candidate__pick">
            <input type="checkbox" checked={selected} onChange={(e) => onSelect(e.target.checked)} aria-label={`Отправить: ${title}`} />
          </label>
        ) : null}
        <p className="candidate__triple">
          <strong>{c.subject.label}</strong> <span className="candidate__predicate">{c.predicate_label}</span> <strong>{c.object.label}</strong>
        </p>
        <span className="entity-status">{STATE_LABEL[c.review_state] ?? c.review_state}</span>
      </header>
      <blockquote className="entity-evidence__quote">{c.excerpt}</blockquote>
      <p className="entity-evidence__source">
        Найдено в ревизии {shortRevision(c.source_revision)} ·{" "}
        <Link to={quoteHref(`/documents/${c.source_doc_id}`, c.excerpt, c.section, c.start_offset)}>Открыть цитату в документе</Link>
      </p>
      {stale ? (
        <p className="candidate__stale" role="note">
          Устарела: документ изменился после поиска
          {c.current_source_revision ? ` (сейчас ревизия ${shortRevision(c.current_source_revision)})` : ""}. Решение по этой
          гипотезе не примется — запустите «Найти связи» заново, чтобы проверить текущий текст.
        </p>
      ) : null}
      <p className="entity-evidence__source">
        {c.section ? `Раздел «${c.section}» · ` : ""}
        {c.method === "model" ? `предложено моделью${c.confidence !== null ? `, уверенность ${Math.round(c.confidence * 100)} %` : ""}` : "найдено по правилам"}
        {c.certainty === "uncertain" ? " · неуверенная формулировка" : ""}
        {c.supporting_documents > 1
          ? ` · подтверждается в ${c.supporting_documents} ${pluralRu(c.supporting_documents, "документе", "документах", "документах")}`
          : ""}
      </p>
      <p className="muted">{c.explanation}</p>
      {[c.subject, c.object].map((ep, i) => {
        const note = endpointNote(ep);
        return note ? (
          <p key={i} className="candidate__endpoint">
            {note}
          </p>
        ) : (
          <ResolvedEndpoint key={i} ep={ep} />
        );
      })}
      {c.conflicts.length ? (
        <ul className="candidate__conflicts" aria-label="Противоречия">
          {c.conflicts.map((x, n) => (
            <li key={`${x.kind ?? "conflict"}-${x.source_doc_id}-${x.start_offset ?? n}`} className={requiresReason(x) ? "candidate__conflict" : "candidate__conflict candidate__conflict--warning"}>
              {`${CONFLICT_LABEL[x.kind ?? ""] ?? "Противоречит"}: ${x.message ?? x.source_doc_id} `}
              {x.excerpt ? (
                <>
                  (<Link to={quoteHref(`/documents/${x.source_doc_id}`, x.excerpt, null, x.start_offset)}>{`${x.source_doc_id}: «${x.excerpt}»`}</Link>)
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {c.rejection_reason ? <p className="muted">Причина отклонения: {c.rejection_reason}</p> : null}
      {draftRejected ? (
        <p className="candidate__draft-rejected" role="note">
          Черновик изменения закрыт без merge{draft?.outcome ? ` — ${DRAFT_OUTCOME[draft.outcome] ?? draft.outcome}` : ""}
          {draft?.reason ? ` («${draft.reason}»)` : ""}. Связь не в графе и не принята: примите её заново, чтобы отправить
          новый черновик, или отклоните с причиной.
          {c.proposal_id ? (
            <>
              {" "}
              <Link to={`/proposals/${c.proposal_id}`}>Закрытый черновик</Link>
            </>
          ) : null}
        </p>
      ) : c.proposal_id ? (
        <p>
          <Link to={`/proposals/${c.proposal_id}`}>Черновик изменения документа</Link>
        </p>
      ) : null}
      {open ? (
        <div className="candidate__actions">
          {unresolved.map((side) =>
            c[side].resolution === "ambiguous" ? (
              <div key={side} className="candidate__fix">
                <label htmlFor={`${c.id}-${side}`}>Какая сущность «{c[side].label}»</label>
                <select id={`${c.id}-${side}`} value={choice[side]} onChange={(e) => setChoice({ ...choice, [side]: e.target.value })}>
                  <option value="">Выберите</option>
                  {c[side].candidates.map((id) => (
                    <option key={id} value={id}>
                      {entityChoiceLabel(id, c[side].candidate_entities)}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div key={side} className="candidate__fix">
                <label htmlFor={`${c.id}-${side}-key`}>Ключ новой сущности «{c[side].label}»</label>
                <input
                  id={`${c.id}-${side}-key`}
                  value={newKey[side].key}
                  placeholder="Например, SYS-ARIS"
                  onChange={(e) => setNewKey({ ...newKey, [side]: { ...newKey[side], key: e.target.value.toUpperCase() } })}
                />
                <select
                  aria-label={`Вид сущности «${c[side].label}»`}
                  value={newKey[side].kind}
                  onChange={(e) => setNewKey({ ...newKey, [side]: { ...newKey[side], kind: e.target.value } })}
                >
                  <option value="">Вид</option>
                  {ENTITY_KIND_ORDER.map((k) => (
                    <option key={k} value={k}>
                      {ENTITY_KIND_LABEL[k]}
                    </option>
                  ))}
                </select>
              </div>
            ),
          )}
          {unresolved.length ? (
            <Button
              size="sm"
              onClick={() =>
                onReview({
                  action: "edit",
                  edit: Object.fromEntries(
                    unresolved.map((side) => [
                      side,
                      c[side].resolution === "ambiguous"
                        ? { entity_id: choice[side] }
                        : { key: newKey[side].key, kind: newKey[side].kind as never, name: c[side].label },
                    ]),
                  ),
                })
              }
              disabled={unresolved.some((side) => (c[side].resolution === "ambiguous" ? !choice[side] : !newKey[side].key || !newKey[side].kind))}
            >
              Уточнить
            </Button>
          ) : null}
          <label htmlFor={reasonId} className="visually-hidden">
            Комментарий к решению
          </label>
          <input id={reasonId} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Комментарий (обязателен для отклонения и при противоречии)" />
          <Button
            size="sm"
            onClick={() => onReview({ action: "accept", ...(reason.trim() ? { reason: reason.trim() } : {}) })}
            disabled={unresolved.length > 0 || (reasonForAccept && !reason.trim())}
          >
            {draftRejected ? "Принять заново" : "Принять"}
          </Button>
          <Button
            size="sm"
            variant="quiet"
            onClick={() => onReview({ action: "reject", reason: reason.trim() })}
            disabled={!reason.trim()}
            aria-describedby={`${reasonId}-reject`}
          >
            Отклонить
          </Button>
          <span id={`${reasonId}-reject`} className="visually-hidden">
            Отклонить можно только с комментарием: он попадёт в журнал.
          </span>
          <Button size="sm" variant="quiet" onClick={() => onReview({ action: "needs_more_evidence", ...(reason.trim() ? { reason: reason.trim() } : {}) })}>
            Нужно больше данных
          </Button>
          {reasonForAccept && !reason.trim() ? <p className="candidate__hint">Чтобы принять, нужен комментарий: связи противоречит другой документ.</p> : null}
        </div>
      ) : null}
      {error ? <ErrorState error={error} title="Решение не принято" /> : null}
    </article>
  );
}
