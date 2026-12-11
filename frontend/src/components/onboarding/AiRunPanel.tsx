import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { OnboardingAiRun } from "../../api/types";
import { Notice } from "../Feedback";
import { Button } from "../ui/Button";
import { RUN_ACTIVE, RUN_PHASE_LABEL, RUN_RESUMABLE, RUN_STATE_LABEL } from "./semanticLabels";

/*
 * Semantic import: the batch's background AI analysis — one model call per file, then a bounded batch review. The
 * panel shows the state, the progress and the separate counts of calls, failures and retries; it polls the run only
 * while it works (running, pausing) and tells the page when it stops, so the page reloads the batch and its view.
 * Busy buttons are aria-disabled (DEF-13): a disabled button would drop keyboard focus to <body>.
 */

export const POLL_MS = 1500;

interface Props {
  batchId: string;
  /** The run as the batch reported it (null: never started — the batch was uploaded in basic mode). */
  run: OnboardingAiRun | null;
  /** The model can make semantic profiles (from the run, or from the capabilities when it never ran). */
  available: boolean;
  /** A closed batch (cancelled, expired): nothing can start. */
  locked: boolean;
  /** The run left «running» / «pausing», or an action changed it: reload the batch and the semantic view. */
  onChanged: () => void;
  pollMs?: number;
}

export function AiRunPanel({ batchId, run: initial, available, locked, onChanged, pollMs = POLL_MS }: Props) {
  const [run, setRun] = useState<OnboardingAiRun | null>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const previous = useRef(initial?.state ?? "idle");
  const changed = useRef(onChanged);
  changed.current = onChanged;

  // A reloaded batch brings a newer run (another tab, the page's own reload).
  useEffect(() => {
    if (initial) setRun(initial);
  }, [initial]);

  const state = run?.state ?? "idle";
  useEffect(() => {
    const was = previous.current;
    previous.current = state;
    if (RUN_ACTIVE.has(was) && !RUN_ACTIVE.has(state)) changed.current();
  }, [state]);

  useEffect(() => {
    if (!RUN_ACTIVE.has(state)) return;
    let alive = true;
    const timer = window.setTimeout(() => {
      api
        .onboardingAiRun(batchId)
        .then((next) => {
          if (alive) setRun(next);
        })
        .catch(() => {
          // a lost poll is retried on the next tick: the run itself goes on on the server
          if (alive) setRun((r) => (r ? { ...r } : r));
        });
    }, pollMs);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [batchId, state, run, pollMs]);

  async function act(action: "start" | "pause" | "cancel") {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await api.onboardingAiRunAction(batchId, action);
      setRun(next);
      if (!RUN_ACTIVE.has(next.state)) changed.current();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Нет связи с сервером.");
    } finally {
      setBusy(false);
    }
  }

  const active = RUN_ACTIVE.has(state);
  const left = run ? run.pending + run.failed + run.stale : 0;
  const resumable = RUN_RESUMABLE.has(state) || state === "pausing" || (run !== null && run.done > 0 && left > 0);
  const canStart = available && !locked && (state === "pausing" || (!active && (resumable || state === "idle" || state === "cancelled" || left > 0 || !run)));
  const canPause = !locked && state === "running";
  const canCancel = !locked && (active || RUN_RESUMABLE.has(state));

  return (
    <section className="onb-airun" aria-labelledby="onb-airun-title">
      <div className="onb-airun__head">
        <h2 id="onb-airun-title" className="onb-section-title">
          AI-анализ
        </h2>
        <span className={`onb-airun__state onb-airun__state--${state}`} role="status">
          {RUN_STATE_LABEL[state]}
          {run && state !== "idle" ? ` · ${RUN_PHASE_LABEL[run.phase]}` : ""}
        </span>
      </div>
      {!run ? (
        <p className="muted">
          Пакет разобран базовым анализом — детерминированно, по правилам. Смысловой профиль (тип, теги, сущности, связи с цитатами) составит
          AI-анализ.
        </p>
      ) : (
        <>
          {run.documents > 0 ? (
            <progress className="onb-airun__progress" max={run.documents} value={run.done} aria-label={`Проанализировано ${run.done} из ${run.documents}`} />
          ) : null}
          <p className="onb-airun__counts">
            Документы: готово <strong>{run.done}</strong> из {run.documents} · с ошибкой {run.failed} · ожидают {run.pending} · устарели {run.stale} ·
            не отправляются {run.not_eligible}
          </p>
          <p className="muted onb-airun__counts">
            Вызовов модели {run.calls} (ошибок {run.failures}, повторов {run.retries}) · сверка пакета: {run.batch_review_calls} из{" "}
            {run.batch_review_limit} · лимит документов {run.documents_limit} · одновременно {run.concurrency}
            {!active && canStart ? ` · запуск сейчас — не больше ${run.estimate_calls} вызовов` : ""}
          </p>
        </>
      )}
      {run?.reason ? (
        <Notice tone="warning" className="onb-airun__reason">
          {run.reason}
          {resumable && available && !locked ? " Нажмите «Продолжить», когда модель снова будет доступна: готовые профили не пересчитываются." : ""}
        </Notice>
      ) : null}
      {run?.note ? <p className="muted">{run.note}</p> : null}
      {!available && !locked ? <p className="muted">Модель недоступна: доступен только базовый анализ (по правилам, без смыслового профиля).</p> : null}
      {error ? (
        <p className="onb-message" role="alert">
          {error}
        </p>
      ) : null}
      {canStart || canPause || canCancel ? (
        <div className="onb-airun__actions">
          {canStart ? (
            <Button variant={active ? "secondary" : "primary"} size="sm" aria-disabled={busy || undefined} onClick={() => void act("start")}>
              {resumable ? "Продолжить" : "Запустить AI-анализ"}
            </Button>
          ) : null}
          {canPause ? (
            <Button size="sm" aria-disabled={busy || undefined} onClick={() => void act("pause")}>
              Пауза
            </Button>
          ) : null}
          {canCancel ? (
            <Button size="sm" variant="quiet" aria-disabled={busy || undefined} onClick={() => void act("cancel")}>
              Остановить анализ
            </Button>
          ) : null}
        </div>
      ) : null}
      <p className="muted onb-airun__note">Предложения модели не применяются сами: вы принимаете их в карточке файла или списком после предпросмотра.</p>
    </section>
  );
}
