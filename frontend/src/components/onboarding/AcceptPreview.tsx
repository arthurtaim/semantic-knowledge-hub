import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { OnboardingAcceptItem, OnboardingAcceptResult } from "../../api/types";
import { ErrorState, Loading, Notice } from "../Feedback";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { ACCEPT_PART_LABEL, valueText } from "./semanticLabels";

/*
 * Semantic import: «Принять совместимое» — first a dry run (what WOULD change in each file, what is skipped and why:
 * disputed, planned, denied, stale, set by the file's author, rejected by the batch review), then «Применить» with
 * each file's revision. Nothing is applied without that second explicit step; a file changed elsewhere is refused.
 */

const CHUNK = 200;

/** Runs `/accept` in portions of 200 files and adds the answers up. */
export async function acceptInChunks(
  batchId: string,
  targets: { item_id: string; revision: number }[],
  dryRun: boolean,
): Promise<OnboardingAcceptResult> {
  const total: OnboardingAcceptResult = { dry_run: dryRun, items: [], changes: 0, skipped: 0, refused: 0 };
  for (let i = 0; i < targets.length; i += CHUNK) {
    const chunk = targets.slice(i, i + CHUNK);
    const res = await api.onboardingAccept(batchId, {
      item_ids: chunk.map((t) => t.item_id),
      dry_run: dryRun,
      ...(dryRun ? {} : { expected_revisions: Object.fromEntries(chunk.map((t) => [t.item_id, t.revision])) }),
    });
    total.items.push(...res.items);
    total.changes += res.changes;
    total.skipped += res.skipped;
    total.refused += res.refused;
  }
  return total;
}

export function AcceptItemView({ item, showPath = true }: { item: OnboardingAcceptItem; showPath?: boolean }) {
  return (
    <div className="onb-accept__item">
      {showPath ? (
        <p className="onb-accept__file" title={item.path}>
          <strong>{item.path}</strong>
        </p>
      ) : null}
      {item.refused ? <p className="onb-accept__refused">Не принимается: {item.refused}</p> : null}
      {item.changes.length ? (
        <ul className="onb-accept__changes" aria-label={`Изменится в ${item.path}`}>
          {item.changes.map((c) => (
            <li key={`${c.part}-${c.name}`}>
              {ACCEPT_PART_LABEL[c.part] ?? c.part}: <strong>{c.label}</strong>
              {c.part === "fields" || c.part === "tags" ? (
                <span className="muted">
                  {" "}
                  {valueText(c.previous)} → {valueText(c.value)}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : !item.refused ? (
        <p className="muted">Принимать нечего: совместимых предложений нет.</p>
      ) : null}
      {item.skipped.length ? (
        <ul className="onb-accept__skipped" aria-label={`Пропущено в ${item.path}`}>
          {item.skipped.map((s, n) => (
            <li key={`${s.part}-${s.name}-${n}`}>
              Пропущено — {ACCEPT_PART_LABEL[s.part] ?? s.part} «{s.name}»: {s.reason}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function acceptSummary(res: OnboardingAcceptResult, files: number): string {
  const verb = res.dry_run ? "Будет принято" : "Принято";
  return `${verb} предложений: ${res.changes} · пропущено: ${res.skipped} · файлов без изменений из-за запрета: ${res.refused} (выбрано файлов: ${files}).`;
}

interface DialogProps {
  batchId: string;
  targets: { item_id: string; revision: number }[];
  onClose: () => void;
  /** Applied: the page reloads the batch and says what happened. */
  onApplied: (result: OnboardingAcceptResult) => void;
}

export function AcceptDialog({ batchId, targets, onClose, onApplied }: DialogProps) {
  const [preview, setPreview] = useState<OnboardingAcceptResult | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [applying, setApplying] = useState(false);
  const [reload, setReload] = useState(0);
  const started = useRef("");

  useEffect(() => {
    const key = `${reload}`;
    if (started.current === key) return;
    started.current = key;
    setPreview(null);
    setError(null);
    acceptInChunks(batchId, targets, true)
      .then(setPreview)
      .catch((err: unknown) => setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null)));
  }, [batchId, targets, reload]);

  async function apply() {
    if (!preview || applying || preview.changes === 0) return;
    setApplying(true);
    setError(null);
    try {
      onApplied(await acceptInChunks(batchId, targets, false));
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null));
      setApplying(false);
    }
  }

  return (
    <Dialog
      title={`Принять совместимое для выбранных (${targets.length})`}
      onClose={onClose}
      size="large"
      footer={
        <div className="onb-plan__actions">
          <Button variant="primary" aria-disabled={!preview || applying || preview.changes === 0 || undefined} onClick={() => void apply()}>
            Применить{preview ? ` (${preview.changes})` : ""}
          </Button>
          <Button onClick={onClose}>Отмена</Button>
        </div>
      }
    >
      <p className="muted">
        Сначала — предпросмотр: ничего не изменено. Спорные, планируемые, отрицаемые, устаревшие предложения, значения из самого файла и
        связи, которые сверка пакета не подтвердила, пропускаются — их можно принять вручную в карточке файла.
      </p>
      {error ? <ErrorState error={error} title="Предпросмотр не получен" onRetry={() => setReload((n) => n + 1)} /> : null}
      {!preview && !error ? <Loading label="Готовлю предпросмотр…" /> : null}
      {preview ? (
        <>
          <Notice tone={preview.changes ? "info" : "warning"}>{acceptSummary(preview, targets.length)}</Notice>
          <div className="onb-accept" role="region" aria-label="Предпросмотр принятия">
            {preview.items.map((item) => (
              <AcceptItemView key={item.item_id} item={item} />
            ))}
          </div>
        </>
      ) : null}
    </Dialog>
  );
}
