import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../../api/client";
import type { DocType, OnboardingAcceptResult, OnboardingField, OnboardingItemDetail, OnboardingItemPatch } from "../../api/types";
import { IMPORTANCE_VALUES, importanceLabel, importanceMeaning, isImportance, UNDEFINED_NAME } from "../../lib/importance";
import { TYPE_LABEL } from "../../lib/labels";
import { DiffView } from "../DiffView";
import { ErrorState, Loading, Notice } from "../Feedback";
import { SafeHtml } from "../SafeHtml";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { AcceptItemView, acceptSummary } from "./AcceptPreview";
import { RelationBadges } from "./SemanticPanel";
import { DROPPED_LABEL, ENTITY_STATUS_LABEL, RESOLVE_LABEL as DOC_RESOLVE_LABEL, TAG_KIND_LABEL, TEMPORAL_LABEL } from "./semanticLabels";

/*
 * M8 (docs/KNOWLEDGE_ONBOARDING.md): one staged file — diagnostics, the sanitized preview (raw bytes are never
 * rendered), every suggestion with its origin and evidence, relation candidates (unchecked unless the author declared
 * them in YAML), and the person's decisions saved with the item revision (a stale edit is refused, nothing is lost).
 * Model suggestions are never applied by themselves: «Принять» turns one into the person's value. Semantic import: the
 * file's semantic profile (tags, entities, links to documents — each with a quote) is chosen by checkboxes; «Принять всё
 * совместимое» shows a dry run first and applies only on «Применить». A field shows the current value next to the
 * model's recommendation (never the same value twice); no confidence percentage is shown.
 * Accessibility (audit DEF-13): the panel takes focus when a file is opened (it stands after the whole table), Escape
 * outside a form field closes it, and a busy action is aria-disabled — a disabled button would drop focus to <body>.
 */

/** The kind of a relation conflict, as M10 names it (DEF-16 post-audit); an older response without `kind` says
 * «Противоречит». */
const CONFLICT_LABEL: Record<string, string> = {
  negation: "Отрицается",
  opposite_direction: "Обратное направление",
};

export const ORIGIN_LABEL: Record<string, string> = {
  frontmatter: "из YAML файла",
  parser: "из текста",
  heuristic: "по правилам",
  model: "предложение ИИ",
  user: "изменено вами",
  system: "выделит сервер",
};
const RESOLVE_LABEL: Record<string, string> = {
  resolved: "найден в базе",
  in_batch: "в этом пакете",
  missing: "не найден",
  ambiguous: "неоднозначно",
};
const KIND_LABEL: Record<string, string> = {
  wikilink: "ссылка [[…]]",
  related_id: "related_ids в YAML",
  mention: "упоминание ID",
  similar: "похожий документ",
};
const EDITABLE = ["title", "type", "owner", "importance", "tags", "summary", "template_id"] as const;
const MIN_REASON = 3;
type Editable = (typeof EDITABLE)[number];
const FIELD_LABEL: Record<Editable, string> = {
  title: "Название",
  type: "Тип",
  owner: "Владелец",
  importance: "Уровень важности",
  tags: "Теги",
  summary: "Краткое описание",
  template_id: "Шаблон",
};

function asText(value: unknown): string {
  if (Array.isArray(value)) return value.map(String).join(", ");
  return value === null || value === undefined ? "" : String(value);
}

/*
 * DEF-14: the server renders the preview with raw HTML escaped and unsafe links dropped, so nothing runs — but the
 * draft keeps the file text as is. The server checks the WHOLE text and reports `risky_markup` (field + diagnostic);
 * only an older backend without that field gets this client-side scan of the preview text as a fallback.
 */
const RISKY: { label: string; pattern: RegExp }[] = [
  { label: "скрипты (<script>)", pattern: /<\s*script\b/i },
  { label: "обработчики событий (on…=)", pattern: /<[a-z][^>]*\son[a-z]+\s*=/i },
  { label: "ссылки javascript: или data:", pattern: /\b(?:javascript|vbscript)\s*:|\bdata\s*:\s*text\/html/i },
  { label: "встроенные фреймы и объекты (<iframe>, <object>, <embed>)", pattern: /<\s*(?:iframe|object|embed|frame|frameset)\b/i },
  { label: "стили и формы (<style>, <form>)", pattern: /<\s*(?:style|form|link|meta|base)\b/i },
];
const RAW_TAG = /<\/?[a-z][a-z0-9-]*(?:\s[^<>]*)?\/?>/i;
const RISKY_CODES = new Set(["risky_markup", "unsafe_html", "raw_html"]);

export function riskyMarkup(text: string): string[] {
  const found = RISKY.filter((r) => r.pattern.test(text)).map((r) => r.label);
  if (found.length === 0 && RAW_TAG.test(text)) found.push("HTML-теги");
  return found;
}

function current(fields: OnboardingField[], name: string): OnboardingField | undefined {
  return fields.find((f) => f.field === name && f.origin === "user") ?? fields.find((f) => f.field === name && f.origin !== "model");
}

interface Props {
  batchId: string;
  itemId: string;
  /** The file's path from the batch table: names the panel while it loads. */
  path?: string;
  /** Bumped when the page changed this file itself (a bulk operation): the panel reloads it, focus stays put. */
  version?: number;
  /** DEF-15: «Повторить разбор» of this failed file (the page sends it with its revision); resolves to the outcome text. */
  onRetry?: (item: { item_id: string; revision: number }) => Promise<string>;
  templates: { id: string; title: string }[];
  locked: boolean;
  onChanged: () => void;
  onClose: () => void;
  /** The panel takes the wider share of the page (the table narrows; both scroll on their own). */
  wide?: boolean;
  onToggleWide?: () => void;
}

export function ItemInspector({ batchId, itemId, path, version = 0, onRetry, templates, locked, onChanged, onClose, wide = false, onToggleWide }: Props) {
  const id = useId();
  const panelRef = useRef<HTMLElement>(null);
  const refocus = useRef(false);
  const [detail, setDetail] = useState<OnboardingItemDetail | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [links, setLinks] = useState<Set<string>>(new Set());
  const [relations, setRelations] = useState<Set<string>>(new Set());
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [entities, setEntities] = useState<Set<string>>(new Set());
  const [docRelations, setDocRelations] = useState<Set<string>>(new Set());
  const [accept, setAccept] = useState<OnboardingAcceptResult | null>(null);
  const [fullPreview, setFullPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  function adopt(item: OnboardingItemDetail) {
    setDetail(item);
    setDraft(Object.fromEntries(EDITABLE.map((name) => [name, asText(current(item.fields, name)?.value)])));
    setLinks(new Set(item.candidate_links.filter((l) => l.selected_by_user).map((l) => l.link_id)));
    setRelations(new Set((item.relation_candidates ?? []).filter((r) => r.selected_by_user).map((r) => r.relation_id)));
    setReasons({ ...(item.decisions.relation_reasons ?? {}) });
    setEntities(new Set((item.profile?.entities ?? []).filter((e) => e.selected_by_user).map((e) => e.entity_id)));
    setDocRelations(new Set((item.profile?.doc_relations ?? []).filter((r) => r.selected_by_user).map((r) => r.rel_id)));
  }

  // A reload of the same file (`version`: a bulk change, «Повторить разбор») keeps the shown file until the new one
  // arrives — the panel and its status message stay in place; another file starts from «Открываю файл…».
  useEffect(() => {
    let alive = true;
    setError(null);
    api
      .onboardingItem(batchId, itemId)
      .then((item) => alive && adopt(item))
      .catch((err: unknown) => alive && setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null)));
    return () => {
      alive = false;
    };
  }, [batchId, itemId, version]);
  // DEF-13: an opened file takes focus (and scrolls into view) — the panel follows the whole table in the DOM.
  useEffect(() => {
    setDetail(null);
    setMessage(null);
    setAccept(null);
    panelRef.current?.focus();
  }, [itemId]);
  // after «Повторить разбор» the button may be gone (the file parsed): focus stays in the panel, never on <body>
  useEffect(() => {
    if (!detail || !refocus.current) return;
    refocus.current = false;
    if (!panelRef.current?.contains(document.activeElement)) panelRef.current?.focus();
  }, [detail]);

  async function retry() {
    if (!detail || saving || !onRetry) return;
    setSaving(true);
    setMessage(null);
    const note = await onRetry({ item_id: detail.item_id, revision: detail.revision });
    refocus.current = true;
    setMessage(note || null);
    setSaving(false);
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    const target = event.target as HTMLElement;
    if (event.key !== "Escape" || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return; // never drop a typed value
    event.preventDefault();
    onClose();
  }

  async function save(patch: Omit<OnboardingItemPatch, "expected_revision">, note: string) {
    if (!detail || saving) return;
    setSaving(true);
    setMessage(null);
    try {
      const next = await api.onboardingPatchItem(batchId, itemId, { expected_revision: detail.revision, ...patch });
      adopt(next);
      setMessage(note);
      onChanged();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) setMessage("Файл уже изменили в другой вкладке: обновите страницу, ваши правки не сохранены.");
      else setMessage(err instanceof ApiError ? err.message : "Не удалось сохранить.");
    } finally {
      setSaving(false);
    }
  }

  function saveFields() {
    if (!detail || saving) return;
    const fields: Record<string, unknown> = {};
    // An invalid level in the file's YAML needs the person's choice — «Не определён» is a choice too.
    const importanceUnresolved =
      detail.diagnostics.some((d) => d.code === "invalid_importance") && !("importance" in detail.decisions.fields);
    for (const name of EDITABLE) {
      const before = asText(current(detail.fields, name)?.value);
      const value = draft[name] ?? "";
      if (value === before && !(name === "importance" && importanceUnresolved)) continue;
      fields[name] = name === "tags" ? value.split(",").map((t) => t.trim()).filter(Boolean) : value || null;
    }
    const selected = [...links];
    // A contradicted relation is chosen only with a reason (the same rule as «Связи на проверке»); the conflict and
    // the reason go into the draft's description for the reviewer of the merge.
    const contested = (detail.relation_candidates ?? []).filter((r) => relations.has(r.relation_id) && r.conflicts.length);
    if (contested.some((r) => (reasons[r.relation_id] ?? "").trim().length < MIN_REASON)) {
      setMessage("У отмеченной связи есть противоречащий файл: укажите, почему она всё же верна.");
      return;
    }
    const relationPatch = (detail.relation_candidates ?? []).length
      ? {
          selected_relations: [...relations],
          relation_reasons: Object.fromEntries(contested.map((r) => [r.relation_id, (reasons[r.relation_id] ?? "").trim()])),
        }
      : {};
    void save({ fields, selected_links: selected, ...relationPatch, ...profilePatch(), reviewed: true }, "Решения сохранены, файл отмечен как проверенный.");
  }

  /** The profile's chosen entities and links to documents (only when the file has a profile). */
  function profilePatch(): Pick<OnboardingItemPatch, "selected_entities" | "selected_doc_relations"> {
    if (!detail?.profile) return {};
    const update = detail.proposed_operation === "update";
    return update ? { selected_entities: [...entities] } : { selected_entities: [...entities], selected_doc_relations: [...docRelations] };
  }

  /* «Принять всё совместимое» for this file: a dry run first (inline), then «Применить» with the file's revision. */
  async function previewAccept() {
    if (!detail || saving) return;
    setSaving(true);
    setMessage(null);
    try {
      setAccept(await api.onboardingAccept(batchId, { item_ids: [itemId], dry_run: true }));
    } catch (err) {
      setMessage(err instanceof ApiError ? err.message : "Нет связи с сервером.");
    } finally {
      setSaving(false);
    }
  }

  async function applyAccept() {
    if (!detail || !accept || saving || accept.changes === 0) return;
    setSaving(true);
    setMessage(null);
    try {
      const res = await api.onboardingAccept(batchId, { item_ids: [itemId], dry_run: false, expected_revisions: { [itemId]: detail.revision } });
      const refused = res.items.find((i) => i.refused)?.refused;
      setAccept(null);
      adopt(await api.onboardingItem(batchId, itemId));
      setMessage(refused ? `Не принято: ${refused}` : `${acceptSummary(res, 1)} Файл ещё не отмечен проверенным — проверьте и нажмите «Сохранить решения».`);
      onChanged();
    } catch (err) {
      setMessage(err instanceof ApiError ? err.message : "Нет связи с сервером.");
    } finally {
      setSaving(false);
    }
  }

  const label = `Файл ${detail?.path ?? path ?? ""}`.trim();
  if (error || !detail)
    return (
      <section ref={panelRef} tabIndex={-1} className="onb-inspector" aria-label={label} onKeyDown={onKeyDown}>
        <div className="onb-inspector__head">
          {error ? <ErrorState error={error} title="Файл не открывается" /> : <Loading label="Открываю файл…" />}
          <Button size="sm" onClick={onClose}>
            Закрыть
          </Button>
        </div>
      </section>
    );
  const update = detail.proposed_operation === "update";
  const importable = detail.parse_status !== "invalid" && detail.parse_status !== "unsupported";
  const editable = importable && !locked && detail.outcome?.state !== "draft_created"; // a failed draft can be fixed and retried
  // model values of the editable fields stand next to the field; only the others are listed apart
  const modelFields = detail.fields.filter((f) => f.origin === "model" && !(EDITABLE as readonly string[]).includes(f.field));
  const profile = detail.profile ?? null;
  const serverChecked = detail.risky_markup !== undefined || detail.diagnostics.some((d) => RISKY_CODES.has(d.code));
  const risky = serverChecked ? [] : riskyMarkup(detail.body_preview);
  const outcome = detail.outcome;

  return (
    <section ref={panelRef} tabIndex={-1} className="onb-inspector" aria-label={label} onKeyDown={onKeyDown}>
      <div className="onb-inspector__head">
        <h2 className="onb-inspector__title" title={detail.display_name}>
          {detail.display_name}
        </h2>
        <span className="onb-inspector__tools">
          {onToggleWide ? (
            <Button size="sm" variant="quiet" aria-pressed={wide} onClick={onToggleWide}>
              {wide ? "Уже" : "Шире"}
            </Button>
          ) : null}
          <Button size="sm" onClick={onClose}>
            Закрыть
          </Button>
        </span>
      </div>
      <p className="muted onb-inspector__path">
        {detail.path} · {detail.parser} · {Math.max(1, Math.round(detail.size / 1024))} КБ
      </p>
      {detail.diagnostics.length > 0 ? (
        <ul className="onb-diagnostics" aria-label="Диагностика">
          {detail.diagnostics.map((d, n) => (
            <li key={`${d.code}-${n}`} className={`onb-diag onb-diag--${d.severity}`}>
              <strong>{d.severity === "error" ? "Ошибка" : d.severity === "warning" ? "Внимание" : "Сведения"}:</strong> {d.message}
            </li>
          ))}
        </ul>
      ) : null}
      {detail.retryable && !locked && onRetry ? (
        <div className="onb-inspector__actions onb-retry">
          <Button onClick={() => void retry()} aria-disabled={saving || undefined}>
            Повторить разбор
          </Button>
          <span className="muted">Ошибка может пройти при повторе: файл разберётся заново из сохранённой копии. Черновик не создаётся.</span>
        </div>
      ) : null}
      {risky.length > 0 ? (
        <div className="notice notice--warning" role="note" aria-label="Опасная разметка">
          В файле есть HTML-разметка: {risky.join(", ")}. В предпросмотре она обезврежена и не выполняется, но в черновик текст файла
          попадёт как есть — проверьте, нужна ли эта разметка, до создания черновика.
        </div>
      ) : null}
      {detail.duplicates.map((dup, n) => (
        <Notice key={`${dup.kind}-${n}`} tone="warning">
          {dup.message}
        </Notice>
      ))}
      {update && detail.existing_doc ? (
        <Notice tone="info">
          Изменение существующего документа {detail.existing_doc.document_id} «{detail.existing_doc.title}»: черновик пройдёт обычное
          ревью изменения, документ не заменяется. Поля правятся в черновике после создания.
        </Notice>
      ) : null}
      {outcome ? (
        <Notice tone={outcome.state === "draft_created" ? "success" : "danger"}>
          {outcome.state === "draft_created" ? (
            <>
              По файлу создан{" "}
              {outcome.proposal_id ? (
                <Link to={`/proposals/${outcome.proposal_id}`}>{`черновик ${outcome.document_id ?? ""}`.trim()}</Link>
              ) : (
                `черновик ${outcome.document_id ?? ""}`.trim()
              )}
              : он не утверждён — дальше ревью, merge request в GitLab и синхронизация.
            </>
          ) : (
            `Черновик не создан: ${outcome.message ?? ""}`
          )}
        </Notice>
      ) : null}

      {importable ? (
        <>
          <h3 className="onb-inspector__sub">Метаданные</h3>
          <div className="onb-fields">
            {EDITABLE.map((name) => {
              const suggestion = current(detail.fields, name);
              const inputId = `${id}-${name}`;
              // the model's value next to the current one — only when it differs (never the same value twice)
              const model = detail.fields.find((f) => f.field === name && f.origin === "model");
              const modelText = model ? asText(model.value) : "";
              const showModel = model !== undefined && modelText !== "" && modelText !== asText(suggestion?.value) && name !== "importance";
              const taken = showModel && (draft[name] ?? "") === modelText;
              return (
                <div key={name} className={`field onb-field${showModel ? " onb-field--compare" : ""}`}>
                  <label htmlFor={inputId}>{FIELD_LABEL[name]}</label>
                  <div className="onb-compare">
                    <div className="onb-compare__current">
                      {name === "type" ? (
                        <select id={inputId} value={draft[name] ?? ""} disabled={!editable || update} onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}>
                          <option value="">— по шаблону —</option>
                          {(Object.keys(TYPE_LABEL) as DocType[]).map((t) => (
                            <option key={t} value={t}>
                              {TYPE_LABEL[t]}
                            </option>
                          ))}
                        </select>
                      ) : name === "importance" ? (
                        <select
                          id={inputId}
                          value={draft[name] ?? ""}
                          disabled={!editable || update}
                          aria-describedby={`${inputId}-hint`}
                          onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}
                        >
                          <option value="">{UNDEFINED_NAME}</option>
                          {IMPORTANCE_VALUES.map((level) => (
                            <option key={level} value={level}>
                              {importanceLabel(level)}
                            </option>
                          ))}
                        </select>
                      ) : name === "template_id" ? (
                        <select id={inputId} value={draft[name] ?? ""} disabled={!editable || update} onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}>
                          <option value="">Без шаблона</option>
                          {templates.map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.title}
                            </option>
                          ))}
                        </select>
                      ) : name === "summary" ? (
                        <textarea id={inputId} rows={2} value={draft[name] ?? ""} disabled={!editable || update} onChange={(e) => setDraft({ ...draft, [name]: e.target.value })} />
                      ) : (
                        <input id={inputId} value={draft[name] ?? ""} disabled={!editable || update} onChange={(e) => setDraft({ ...draft, [name]: e.target.value })} />
                      )}
                      {name === "importance" ? (
                        <span id={`${inputId}-hint`} className="field__hint">
                          {importanceMeaning(isImportance(draft[name]) ? draft[name] : null)} Уровень выбирает человек: ни
                          импорт, ни ИИ его не назначают.
                        </span>
                      ) : null}
                      {suggestion ? (
                        <span className="onb-origin">
                          {ORIGIN_LABEL[suggestion.origin] ?? suggestion.origin}
                          {suggestion.evidence[0]?.snippet && suggestion.evidence[0].snippet !== ORIGIN_LABEL[suggestion.origin]
                            ? ` · «${suggestion.evidence[0].snippet}»`
                            : ""}
                        </span>
                      ) : (
                        <span className="onb-origin onb-origin--missing">не определено</span>
                      )}
                    </div>
                    {showModel && model ? (
                      <div className="onb-compare__model">
                        <span className="onb-compare__label">Модель</span>
                        <span className="onb-compare__value">{modelText}</span>
                        {model.evidence[0]?.snippet ? <span className="onb-evidence">опора: «{model.evidence[0].snippet}»</span> : null}
                        {editable && !update ? (
                          <Button
                            size="sm"
                            aria-disabled={taken || undefined}
                            title={taken ? "Значение уже подставлено в поле" : undefined}
                            onClick={() => {
                              if (taken) return;
                              setDraft({ ...draft, [name]: modelText });
                              setMessage(`Значение подставлено в поле «${FIELD_LABEL[name]}»: нажмите «Сохранить решения», чтобы записать его.`);
                            }}
                          >
                            Принять
                          </Button>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
          {modelFields.length > 0 ? (
            <div className="onb-model">
              <h3 className="onb-inspector__sub">Другие предложения модели (не проверены)</h3>
              <ul>
                {modelFields.map((f) => (
                  <li key={`${f.field}-${asText(f.value)}`}>
                    <span>
                      {f.field}: <strong>{asText(f.value)}</strong>
                      {f.evidence[0]?.snippet ? ` · опора: «${f.evidence[0].snippet}»` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {detail.ai_note ? <p className="muted">{detail.ai_note}</p> : null}

          {profile ? (
            <section className="onb-profile" aria-labelledby={`${id}-profile`}>
              <h3 id={`${id}-profile`} className="onb-inspector__sub">
                Смысловой профиль
              </h3>
              {profile.stale ? (
                <Notice tone="warning">Профиль устарел: файл или настройки анализа изменились. Следующий запуск AI-анализа составит его заново.</Notice>
              ) : null}
              {profile.template_note ? <Notice tone="info">{profile.template_note}</Notice> : null}
              <p className="onb-profile__line">
                Время: {TEMPORAL_LABEL[profile.temporal] ?? profile.temporal}
                {profile.temporal_quote ? <span className="onb-evidence"> «{profile.temporal_quote}»</span> : null}
              </p>
              {profile.tags.length ? (
                <>
                  <h4 className="onb-profile__sub">Теги</h4>
                  <ul className="onb-tags" aria-label="Теги профиля">
                    {profile.tags.map((t) => (
                      <li key={t.canonical || t.tag} className="onb-tag" title={t.quote ? `«${t.quote}»` : undefined}>
                        {t.tag} <span className="muted">· {TAG_KIND_LABEL[t.kind] ?? t.kind}{t.existing ? " · есть в базе" : " · новый"}</span>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {profile.entities.length ? (
                <>
                  <h4 className="onb-profile__sub">Сущности</h4>
                  <ul className="onb-links" aria-label="Сущности профиля">
                    {profile.entities.map((e) => (
                      <li key={e.entity_id}>
                        <label className="checkbox">
                          <input
                            type="checkbox"
                            checked={entities.has(e.entity_id)}
                            disabled={!editable || !e.selectable}
                            onChange={(ev) => {
                              const next = new Set(entities);
                              if (ev.target.checked) next.add(e.entity_id);
                              else next.delete(e.entity_id);
                              setEntities(next);
                            }}
                          />{" "}
                          {e.name} — {e.kind_label}, {ENTITY_STATUS_LABEL[e.status] ?? e.status}
                          {e.aliases.length ? ` (также: ${e.aliases.join(", ")})` : ""}
                        </label>
                        {e.quote ? <span className="onb-evidence">«{e.quote}»</span> : null}
                        {!e.selectable ? <span className="muted onb-unresolved">Нельзя объявить: {e.unresolved_reason ?? "не разрешена"}</span> : null}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {profile.doc_relations.length ? (
                <>
                  <h4 className="onb-profile__sub">Связи с документами</h4>
                  <ul className="onb-links" aria-label="Связи с документами (профиль)">
                    {profile.doc_relations.map((r) => (
                      <li key={r.rel_id}>
                        <label className="checkbox">
                          <input
                            type="checkbox"
                            checked={docRelations.has(r.rel_id)}
                            disabled={!editable || update || !r.selectable}
                            onChange={(ev) => {
                              const next = new Set(docRelations);
                              if (ev.target.checked) next.add(r.rel_id);
                              else next.delete(r.rel_id);
                              setDocRelations(next);
                            }}
                          />{" "}
                          {r.predicate_label} {r.target_path ?? r.target_document_id ?? r.target_label} — {DOC_RESOLVE_LABEL[r.resolve_state] ?? r.resolve_state}
                        </label>
                        <RelationBadges polarity={r.polarity} state={r.state} model />
                        {r.excerpt ? <span className="onb-evidence">«{r.excerpt}»</span> : null}
                        {r.reason ? <span className="muted onb-unresolved">{r.reason}</span> : null}
                        {!r.selectable ? <span className="muted onb-unresolved">Нельзя принять: {r.unresolved_reason ?? "цель не найдена"}</span> : null}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {profile.terms.length ? (
                <>
                  <h4 className="onb-profile__sub">Термины</h4>
                  <ul className="onb-diagnostics" aria-label="Термины профиля">
                    {profile.terms.map((t) => (
                      <li key={t.term}>
                        {t.term} <span className="onb-evidence">«{t.quote}»</span>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {profile.constraints.length ? (
                <>
                  <h4 className="onb-profile__sub">Ограничения и правила</h4>
                  <ul className="onb-diagnostics" aria-label="Ограничения профиля">
                    {profile.constraints.map((c, n) => (
                      <li key={`${c.text}-${n}`}>
                        {c.text} <span className="onb-evidence">«{c.quote}»</span>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {profile.ambiguities.length ? (
                <>
                  <h4 className="onb-profile__sub">Неясности</h4>
                  <ul className="onb-diagnostics" aria-label="Неясности профиля">
                    {profile.ambiguities.map((a, n) => (
                      <li key={`${a}-${n}`}>{a}</li>
                    ))}
                  </ul>
                </>
              ) : null}
              {Object.keys(profile.dropped).length ? (
                <p className="muted onb-links__note">
                  Отброшено сервером (цитата не найдена в тексте или значение недопустимо):{" "}
                  {Object.entries(profile.dropped)
                    .map(([kind, n]) => `${DROPPED_LABEL[kind] ?? kind} — ${n}`)
                    .join(", ")}
                  .
                </p>
              ) : null}
              <p className="muted onb-links__note">
                Отмеченные сущности и связи попадут в черновик после «Сохранить решения»; фактами графа они станут только после ревью, merge и
                синхронизации.
              </p>
              {editable ? (
                accept ? (
                  <div className="onb-accept onb-accept--one" role="region" aria-label="Что будет принято">
                    {accept.items[0] ? <AcceptItemView item={accept.items[0]} showPath={false} /> : null}
                    <div className="onb-inspector__actions">
                      <Button variant="primary" size="sm" aria-disabled={saving || accept.changes === 0 || undefined} onClick={() => void applyAccept()}>
                        Применить ({accept.changes})
                      </Button>
                      <Button size="sm" onClick={() => setAccept(null)}>
                        Отмена
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="onb-inspector__actions">
                    <Button size="sm" aria-disabled={saving || profile.stale || undefined} onClick={() => void previewAccept()}>
                      Принять всё совместимое
                    </Button>
                    <span className="muted">Сначала покажет, что изменится и что пропускается; несохранённые правки формы будут заменены.</span>
                  </div>
                )
              ) : null}
            </section>
          ) : null}

          <h3 className="onb-inspector__sub">Кандидаты связей</h3>
          {detail.candidate_links.length === 0 ? (
            <p className="muted">Связей в тексте не найдено.</p>
          ) : (
            <ul className="onb-links" aria-label="Кандидаты связей">
              {detail.candidate_links.map((link) => {
                const selectable = link.resolve_state === "resolved" || link.resolve_state === "in_batch";
                return (
                  <li key={link.link_id}>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={links.has(link.link_id)}
                        disabled={!editable || update || !selectable}
                        onChange={(e) => {
                          const next = new Set(links);
                          if (e.target.checked) next.add(link.link_id);
                          else next.delete(link.link_id);
                          setLinks(next);
                        }}
                      />{" "}
                      {link.target_document_id}
                      {link.target_title ? ` «${link.target_title}»` : ""} — {KIND_LABEL[link.link_kind]}, {RESOLVE_LABEL[link.resolve_state]}
                    </label>
                    <span className="onb-evidence">
                      {link.evidence.line ? `строка ${link.evidence.line}: ` : ""}«{link.evidence.snippet}»
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
          <p className="muted onb-links__note">Связь — только кандидат: в графе она появится после ревью, merge и синхронизации документа.</p>

          {(detail.relation_candidates ?? []).length ? (
            <>
              <h3 className="onb-inspector__sub">Сущности и связи (гипотезы)</h3>
              <ul className="onb-links" aria-label="Связи сущностей (гипотезы)">
                {(detail.relation_candidates ?? []).map((rel) => (
                  <li key={rel.relation_id}>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={relations.has(rel.relation_id)}
                        disabled={!editable || !rel.selectable}
                        onChange={(e) => {
                          const next = new Set(relations);
                          if (e.target.checked) next.add(rel.relation_id);
                          else next.delete(rel.relation_id);
                          setRelations(next);
                        }}
                      />{" "}
                      {rel.subject.label} {rel.predicate_label} {rel.object.label}
                    </label>
                    <RelationBadges polarity={rel.polarity} state={rel.state} verdict={rel.review_verdict} model={rel.method === "model"} />
                    <span className="onb-evidence">«{rel.excerpt}»</span>
                    {rel.unresolved_reason ? <span className="muted"> {rel.unresolved_reason}</span> : null}
                    {rel.conflicts.map((c, i) => (
                      <span key={`${c.path}:${c.start_offset ?? ""}:${i}`} className="candidate__conflict">
                        {" "}
                        {CONFLICT_LABEL[c.kind ?? ""] ?? "Противоречит"}:{" "}
                        {c.source === "knowledge" && c.document_id ? (
                          <Link to={`/documents/${encodeURIComponent(c.document_id)}`}>{c.document_id}</Link>
                        ) : (
                          c.path
                        )}{" "}
                        — «{c.excerpt}»
                      </span>
                    ))}
                    {rel.conflicts.length > 0 && relations.has(rel.relation_id) ? (
                      <label className="field onb-relation__reason">
                        <span className="field__label">Почему связь всё же верна (обязательно)</span>
                        <textarea
                          value={reasons[rel.relation_id] ?? ""}
                          maxLength={500}
                          rows={2}
                          disabled={!editable}
                          onChange={(e) => setReasons({ ...reasons, [rel.relation_id]: e.target.value })}
                        />
                      </label>
                    ) : null}
                  </li>
                ))}
              </ul>
              <p className="muted onb-links__note">
                Отмеченная связь попадёт в черновик документа как объявление с этой цитатой. Фактом графа она станет только после
                ревью, merge и синхронизации.
              </p>
            </>
          ) : null}

          {editable ? (
            <div className="onb-inspector__actions">
              {!update ? (
                <Button variant="primary" onClick={saveFields} aria-disabled={saving || undefined}>
                  Сохранить решения
                </Button>
              ) : (
                <Button variant="primary" onClick={() => void save({ ...profilePatch(), reviewed: true }, "Файл отмечен как проверенный.")} aria-disabled={saving || undefined}>
                  Отметить проверенным
                </Button>
              )}
              <Button
                onClick={() => void save({ excluded: !detail.excluded }, detail.excluded ? "Файл возвращён в импорт." : "Файл исключён из импорта.")}
                aria-disabled={saving || undefined}
              >
                {detail.excluded ? "Вернуть в импорт" : "Исключить из импорта"}
              </Button>
            </div>
          ) : null}
        </>
      ) : null}
      {/* one status slot for every state of the file (before and after «Повторить разбор») */}
      {message ? (
        <p className="onb-message" role="status">
          {message}
        </p>
      ) : null}
      {importable ? (
        <>
          <div className="onb-inspector__subhead">
            <h3 className="onb-inspector__sub">{update ? "Изменения относительно текущей версии" : "Предпросмотр"}</h3>
            {!(update && detail.diff) ? (
              <Button size="sm" variant="quiet" onClick={() => setFullPreview(true)}>
                Во весь экран
              </Button>
            ) : null}
          </div>
          {update && detail.diff ? (
            <DiffView
              diff={{ unified: "", lines: detail.diff, additions: detail.diff_stats?.additions ?? 0, deletions: detail.diff_stats?.deletions ?? 0, changed: true }}
              label="Изменения файла относительно текущей версии"
            />
          ) : detail.preview_html ? (
            <SafeHtml html={detail.preview_html} className="prose onb-preview" />
          ) : (
            <pre className="onb-preview onb-preview--plain">{detail.body_preview}</pre>
          )}
          {fullPreview ? (
            <Dialog title={`Предпросмотр: ${detail.display_name}`} size="large" onClose={() => setFullPreview(false)} dismissOnScrim>
              {detail.preview_html ? (
                <SafeHtml html={detail.preview_html} className="prose onb-preview onb-preview--full" />
              ) : (
                <pre className="onb-preview onb-preview--plain onb-preview--full">{detail.body_preview}</pre>
              )}
            </Dialog>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
