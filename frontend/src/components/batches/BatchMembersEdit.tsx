import { useId, useMemo, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { BatchMember, BatchMemberEditRequest, BatchMemberEditResult, DocumentImportance, ProposalBatch } from "../../api/types";
import { IMPORTANCE_LEVELS, IMPORTANCE_VALUES } from "../../lib/importance";
import { pluralRu } from "../../lib/labels";
import { Notice } from "../Feedback";
import { ImportanceDistribution } from "../ImportanceDistribution";
import { Button } from "../ui/Button";

/*
 * The person's bulk change of an OPEN batch's drafts (docs/KNOWLEDGE_ONBOARDING.md §11) — for drafts that already exist,
 * e.g. a bulk import whose drafts were created before the level was chosen: a level T1–T4 and «Готовая документация»
 * (`status: approved` in the new documents' texts, in force only after the merge and the sync). The level is the
 * person's choice; a preview comes first, the apply changes exactly the drafts of the preview (its fingerprint) or
 * none, and a level already chosen is replaced only with the explicit overwrite.
 */

const ACTION_LABEL: Record<string, string> = {
  set: "будет изменён",
  overwrite: "будет перезаписан",
  unchanged: "уже такой",
  kept: "оставлен как есть",
  skipped: "пропущен",
  excluded: "исключён вами",
};
const docs = (n: number) => `${n} ${pluralRu(n, "документ", "документа", "документов")}`;
const levelCode = (value: string | null) => (value && value in IMPORTANCE_LEVELS ? IMPORTANCE_LEVELS[value as DocumentImportance].code : "без уровня");

type Kind = "importance" | "source_ready";

export function BatchMembersEdit({ batch, members, onApplied }: { batch: ProposalBatch; members: BatchMember[]; onApplied: (text: string) => void }) {
  const ids = useId();
  const [level, setLevel] = useState<DocumentImportance | "none">("t3");
  const [type, setType] = useState("");
  const [onlyUnset, setOnlyUnset] = useState(true);
  const [overwrite, setOverwrite] = useState(false);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<BatchMemberEditResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const types = useMemo(() => [...new Set(members.map((m) => m.doc_type).filter((t): t is string => Boolean(t)))].sort(), [members]);

  function request(kind: Kind, dryRun: boolean, exclude: Set<string>, fingerprint?: string): BatchMemberEditRequest {
    const base = { expected_version: batch.version, exclude: [...exclude], dry_run: dryRun, fingerprint: fingerprint ?? null };
    if (kind === "source_ready") return base;
    return {
      ...base,
      level: level === "none" ? null : level,
      proposal_ids: type ? members.filter((m) => m.doc_type === type).map((m) => m.proposal_id) : null,
      only_unset: onlyUnset,
      overwrite,
    };
  }

  const call = (kind: Kind, payload: BatchMemberEditRequest) =>
    kind === "importance" ? api.proposalBatchImportance(batch.id, payload) : api.proposalBatchSourceReady(batch.id, payload);

  async function show(kind: Kind, exclude: Set<string> = excluded) {
    setBusy(true);
    setError(null);
    try {
      setPreview(await call(kind, request(kind, true, exclude)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Предпросмотр не удался.");
    } finally {
      setBusy(false);
    }
  }

  async function applyChange() {
    if (!preview) return;
    const kind = preview.kind;
    setBusy(true);
    setError(null);
    try {
      const done = await call(kind, request(kind, false, excluded, preview.fingerprint));
      setPreview(null);
      setExcluded(new Set());
      onApplied(
        kind === "importance"
          ? `Важность ${levelCode(done.value)} назначена: ${docs(done.changes)}${done.overwrites ? ` (перезаписано: ${done.overwrites})` : ""}.`
          : `«Готовая документация»: статус approved записан в ${docs(done.changes)}; действует после merge и синхронизации.`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Изменение не записано.");
      if (err instanceof ApiError && err.status === 409) void show(kind);
    } finally {
      setBusy(false);
    }
  }

  function changed() {
    setPreview(null);
    setExcluded(new Set());
  }

  function toggleExcluded(proposalId: string, include: boolean) {
    if (!preview) return;
    const next = new Set(excluded);
    if (include) next.delete(proposalId);
    else next.add(proposalId);
    setExcluded(next);
    void show(preview.kind, next);
  }

  const isLevel = preview?.kind === "importance";
  const verb = isLevel ? `Назначить ${levelCode(preview?.value ?? null)}: ${docs(preview?.changes ?? 0)}` : `Отметить готовыми: ${docs(preview?.changes ?? 0)}`;

  return (
    <section className="onb-importance batch-edit" aria-labelledby={`${ids}-title`}>
      <h3 id={`${ids}-title`} className="onb-section-title">
        Важность и готовность документов пакета
      </h3>
      <p className="muted">
        Для черновиков, которые уже созданы. Уровень выбираете вы: тип — только фильтр, ИИ и правила уровни не назначают. Меняется только строка
        метаданных черновика; изменения существующих документов и документы после «Готово к ревью» не трогаются.
      </p>
      <div className="onb-importance__form">
        <label>
          Уровень{" "}
          <select
            value={level}
            disabled={busy}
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
          Тип{" "}
          <select
            value={type}
            disabled={busy}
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
        <label className="checkbox">
          <input
            type="checkbox"
            checked={onlyUnset}
            disabled={busy}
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
            disabled={busy}
            onChange={(e) => {
              setOverwrite(e.target.checked);
              changed();
            }}
          />{" "}
          перезаписать уже назначенные уровни
        </label>
        <Button size="sm" disabled={busy} onClick={() => void show("importance", new Set())}>
          Предпросмотр важности
        </Button>
        <Button size="sm" disabled={busy} onClick={() => void show("source_ready", new Set())}>
          «Готовая документация»: предпросмотр
        </Button>
      </div>
      {error ? <Notice tone="warning">{error}</Notice> : null}
      {preview ? (
        <div className="onb-importance__preview" role="region" aria-label="Предпросмотр изменения документов пакета">
          {isLevel ? (
            <>
              <p>
                Подходит: <strong>{docs(preview.matched)}</strong>. Будет назначено {levelCode(preview.value)}: {preview.changes} · оставлено как есть:{" "}
                {preview.kept} · уже такой уровень: {preview.unchanged} · пропущено: {preview.skipped} · исключено вами: {preview.excluded}
              </p>
              <p>
                После: <ImportanceDistribution counts={preview.distribution_after} />
              </p>
            </>
          ) : (
            <p>
              Статус <code>approved</code> получат: <strong>{docs(preview.changes)}</strong> · уже approved: {preview.unchanged} · пропущено:{" "}
              {preview.skipped} · исключено вами: {preview.excluded}. Утверждёнными они станут только после merge и синхронизации; подсказки и
              гипотезы ИИ этим не принимаются.
            </p>
          )}
          <details open={preview.items.length <= 12}>
            <summary>
              Документы ({preview.items.length}) — снимите отметку, чтобы исключить документ
            </summary>
            <ul className="onb-importance__items">
              {preview.items.map((c) => (
                <li key={c.proposal_id}>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={!excluded.has(c.proposal_id)}
                      disabled={busy || c.action === "skipped"}
                      onChange={(e) => toggleExcluded(c.proposal_id, e.target.checked)}
                      aria-label={`Включить «${c.document_title || c.document_id}»`}
                    />{" "}
                    {c.document_title || c.document_id} <code>{c.document_id}</code>
                  </label>
                  <span className="muted">
                    {" "}
                    {isLevel ? `${levelCode(c.previous)} → ${levelCode(c.action === "set" || c.action === "overwrite" ? c.value : c.previous)}` : `${c.previous ?? "—"} → ${c.action === "set" ? "approved" : (c.previous ?? "—")}`}:{" "}
                    {ACTION_LABEL[c.action]}
                    {c.reason && c.action !== "excluded" ? ` — ${c.reason}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </details>
          <div className="batch-actions">
            <Button variant="primary" disabled={busy || preview.changes === 0} onClick={() => void applyChange()}>
              {verb}
            </Button>
            <Button size="sm" disabled={busy} onClick={changed}>
              Отмена
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
