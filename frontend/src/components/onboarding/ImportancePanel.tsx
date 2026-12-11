import { useId, useMemo, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { DocumentImportance, OnboardingBatch, OnboardingImportanceRequest, OnboardingImportanceResult } from "../../api/types";
import { IMPORTANCE_LEVELS, IMPORTANCE_VALUES } from "../../lib/importance";
import { pluralRu } from "../../lib/labels";
import { Notice } from "../Feedback";
import { ImportanceDistribution } from "../ImportanceDistribution";
import { Button } from "../ui/Button";

/*
 * Bulk importance T1–T4 of a staged batch (docs/KNOWLEDGE_ONBOARDING.md «Пакетное согласование»). The level is the
 * PERSON's choice: the type and the tags only narrow which files it is for — no model and no rule assigns a level.
 * A compact preview (dry run) comes first; the apply changes exactly the files of the preview (its fingerprint) in one
 * transaction. A level already chosen — by the person or in the file — is replaced only with the explicit overwrite.
 */

const ACTION_LABEL: Record<string, string> = {
  set: "будет назначен",
  overwrite: "будет перезаписан",
  unchanged: "уже такой",
  kept: "оставлен как есть",
  skipped: "пропущен",
  excluded: "исключён вами",
};
const files = (n: number) => `${n} ${pluralRu(n, "файл", "файла", "файлов")}`;
const code = (level: DocumentImportance | null) => (level ? IMPORTANCE_LEVELS[level].code : "без уровня");

export function ImportancePanel({
  batch,
  selectedIds,
  locked,
  onApplied,
}: {
  batch: OnboardingBatch;
  selectedIds: string[];
  locked: boolean;
  onApplied: (message: string) => void;
}) {
  const ids = useId();
  const [level, setLevel] = useState<DocumentImportance | "none">("t3");
  const [scope, setScope] = useState<"all" | "selected">("all");
  const [type, setType] = useState("");
  const [tag, setTag] = useState("");
  const [onlyUnset, setOnlyUnset] = useState(true);
  const [overwrite, setOverwrite] = useState(false);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<OnboardingImportanceResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const types = useMemo(() => [...new Set(batch.items.map((i) => i.doc_type).filter((t): t is string => Boolean(t)))].sort(), [batch.items]);
  const tags = useMemo(() => [...new Set(batch.items.flatMap((i) => i.tags ?? []))].sort((a, b) => a.localeCompare(b, "ru")), [batch.items]);
  const counts = batch.importance_counts;

  function request(dryRun: boolean, exclude: Set<string>, fingerprint?: string): OnboardingImportanceRequest {
    return {
      level: level === "none" ? null : level,
      scope: {
        item_ids: scope === "selected" ? selectedIds : null,
        types: type ? [type] : [],
        tags: tag ? [tag] : [],
        only_unset: onlyUnset,
      },
      exclude_item_ids: [...exclude],
      overwrite,
      dry_run: dryRun,
      fingerprint: fingerprint ?? null,
    };
  }

  async function show(exclude: Set<string> = excluded) {
    setBusy(true);
    setError(null);
    try {
      setPreview(await api.onboardingImportance(batch.batch_id, request(true, exclude)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Предпросмотр не удался.");
    } finally {
      setBusy(false);
    }
  }

  async function applyLevels() {
    if (!preview) return;
    setBusy(true);
    setError(null);
    try {
      const done = await api.onboardingImportance(batch.batch_id, request(false, excluded, preview.fingerprint));
      setPreview(null);
      setExcluded(new Set());
      onApplied(`Важность ${code(done.level)} назначена: ${files(done.changes)}${done.overwrites ? ` (перезаписано: ${done.overwrites})` : ""}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Важность не назначена.");
      if (err instanceof ApiError && err.status === 409) void show();
    } finally {
      setBusy(false);
    }
  }

  function changed() {
    setPreview(null);
    setExcluded(new Set());
  }

  function toggleExcluded(itemId: string, include: boolean) {
    const next = new Set(excluded);
    if (include) next.delete(itemId);
    else next.add(itemId);
    setExcluded(next);
    void show(next);
  }

  return (
    <section className="onb-importance" aria-labelledby={`${ids}-title`}>
      <h3 id={`${ids}-title`} className="onb-section-title">
        Важность T1–T4
      </h3>
      <p className="muted">Уровень выбираете вы: тип и теги — только фильтры, ИИ и правила уровни не назначают.</p>
      {counts ? (
        <p>
          Сейчас: <ImportanceDistribution counts={counts} />
        </p>
      ) : null}
      <div className="onb-importance__form">
        <label>
          Уровень{" "}
          <select
            value={level}
            disabled={locked}
            onChange={(e) => {
              setLevel(e.target.value as DocumentImportance | "none");
              changed();
            }}
          >
            {IMPORTANCE_VALUES.map((value) => (
              <option key={value} value={value}>
                {IMPORTANCE_LEVELS[value].code} — {IMPORTANCE_LEVELS[value].name}
              </option>
            ))}
            <option value="none">Не определён</option>
          </select>
        </label>
        <label>
          Файлы{" "}
          <select
            value={scope}
            disabled={locked}
            onChange={(e) => {
              setScope(e.target.value as "all" | "selected");
              changed();
            }}
          >
            <option value="all">все файлы пакета</option>
            <option value="selected" disabled={selectedIds.length === 0}>
              выбранные ({selectedIds.length})
            </option>
          </select>
        </label>
        <label>
          Тип{" "}
          <select
            value={type}
            disabled={locked}
            onChange={(e) => {
              setType(e.target.value);
              changed();
            }}
          >
            <option value="">любой</option>
            {types.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label>
          Тег{" "}
          <select
            value={tag}
            disabled={locked}
            onChange={(e) => {
              setTag(e.target.value);
              changed();
            }}
          >
            <option value="">любой</option>
            {tags.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={onlyUnset}
            disabled={locked}
            onChange={(e) => {
              setOnlyUnset(e.target.checked);
              changed();
            }}
          />{" "}
          только без уровня
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={overwrite}
            disabled={locked}
            onChange={(e) => {
              setOverwrite(e.target.checked);
              changed();
            }}
          />{" "}
          перезаписать уже назначенные уровни
        </label>
        <Button size="sm" disabled={locked || busy} onClick={() => void show()}>
          Предпросмотр
        </Button>
      </div>
      {error ? <p className="onb-message" role="status">{error}</p> : null}
      {preview ? (
        <div className="onb-importance__preview" role="region" aria-label="Предпросмотр назначения важности">
          <p>
            Подходит: <strong>{files(preview.matched)}</strong>. Будет назначено {code(preview.level)}: <strong>{preview.changes}</strong>
            {preview.overwrites ? ` (из них перезапись: ${preview.overwrites})` : ""} · оставлено как есть: {preview.kept} · уже такой уровень:{" "}
            {preview.unchanged} · пропущено: {preview.skipped} · исключено вами: {preview.excluded}
          </p>
          <p>
            После: <ImportanceDistribution counts={preview.distribution_after} />
          </p>
          {preview.kept > 0 ? (
            <Notice tone="info">
              У {files(preview.kept)} уровень уже назначен — он не изменится. Чтобы заменить, отметьте «перезаписать уже назначенные уровни».
            </Notice>
          ) : null}
          <details open={preview.items.length <= 12}>
            <summary>Файлы ({preview.items.length}) — снимите отметку, чтобы исключить файл</summary>
            <ul className="onb-importance__items">
              {preview.items.map((c) => (
                <li key={c.item_id}>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={!excluded.has(c.item_id)}
                      disabled={busy || (c.action === "skipped" && !excluded.has(c.item_id))}
                      onChange={(e) => toggleExcluded(c.item_id, e.target.checked)}
                      aria-label={`Включить «${c.path}»`}
                    />{" "}
                    {c.path}
                  </label>{" "}
                  <span className="muted">
                    {code(c.previous)} → {c.action === "set" || c.action === "overwrite" ? code(c.level) : code(c.previous)}: {ACTION_LABEL[c.action]}
                    {c.reason && c.action !== "excluded" ? ` — ${c.reason}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </details>
          <div className="onb-plan__actions">
            <Button variant="primary" disabled={busy || preview.changes === 0} onClick={() => void applyLevels()}>
              Назначить {code(preview.level)}: {files(preview.changes)}
            </Button>
            <Button onClick={changed}>Отмена</Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
