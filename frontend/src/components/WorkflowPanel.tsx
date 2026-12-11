import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type {
  SemanticProfileClaim,
  ConflictItem,
  EvidenceItem,
  GapCategory,
  GapItem,
  GraphEligibility,
  WorkflowLink,
  WorkflowPath,
  WorkflowResult,
  WorkflowState,
  WorkflowStepState,
  WorkflowTask,
} from "../api/types";
import { docStatusLabel, pluralRu, shortRevision } from "../lib/labels";

/*
 * M13 «Ассистент 2.0» (docs/M13_AI_ASSISTANT.md §6): what a workflow skill did and found — verified quotes,
 * a comparison of statements, gaps of the visible base, a document outline, links — and what it did NOT check.
 * Everything here is the assistant's result, never approved knowledge: a person decides. Statuses are words, never a
 * colour only; a wide table scrolls on its own (keyboard-focusable) instead of clipping on a phone.
 */

/** While the step runs (the progress track). */
export const TASK_PROGRESS: Record<WorkflowTask, string> = {
  research: "Ищу источники",
  graph_analysis: "Смотрю связи",
  knowledge_gaps: "Ищу пробелы",
  coauthor_outline: "Готовлю черновик",
};

/** After the fact («Как получен ответ»). */
const TASK_DONE: Record<WorkflowTask, string> = {
  research: "Поиск источников",
  graph_analysis: "Анализ связей",
  knowledge_gaps: "Поиск пробелов",
  coauthor_outline: "План черновика",
};

const STEP_STATE: Record<WorkflowStepState, string> = {
  completed: "выполнено",
  partial: "выполнено частично",
  failed: "не выполнено",
  skipped: "пропущено",
  cancelled: "остановлено",
};

const TOOL_LABEL: Record<string, string> = {
  knowledge_search: "поиск по базе",
  catalog_query: "каталог",
  graph_inspect: "граф связей",
  templates_inspect: "шаблоны",
};

const GAP_GROUPS: { category: GapCategory; title: string }[] = [
  { category: "missing_in_visible_kb", title: "Не найдено в доступной базе" },
  { category: "conflicting", title: "Противоречиво" },
  { category: "ambiguous", title: "Неоднозначно" },
  { category: "not_checked", title: "Не проверялось" },
];

const CONFLICT_LABEL: Record<ConflictItem["classification"], string> = {
  real: "Противоречие",
  possible: "Возможное противоречие",
  insufficient_evidence: "Недостаточно данных",
};

const PREDICATE_LABEL: Record<string, string> = { frequency: "частота" };

const OUTLINE_STATE: Record<"evidenced" | "partial" | "missing", string> = {
  evidenced: "есть доказательства",
  partial: "доказательства частично",
  missing: "нет доказательств",
};

/** The live progress of a workflow, from the stream events. */
export interface TurnWorkflowStep {
  id: string;
  task: WorkflowTask;
  state: "pending" | "running" | "done" | "failed";
}

export interface TurnWorkflow {
  steps: TurnWorkflowStep[];
  checked: { kept: number; dropped: number; stale: boolean } | null;
}

/** «Ищу источники → Ищу пробелы → Проверяю цитаты»: the steps of the plan, then the server's quote check. */
export function WorkflowTrack({ workflow }: { workflow: TurnWorkflow }) {
  const stages = [
    ...workflow.steps.map((step) => ({ key: step.id, label: TASK_PROGRESS[step.task], done: step.state === "done" || step.state === "failed", current: !workflow.checked && step.state === "running" })),
    { key: "check", label: "Проверяю цитаты", done: false, current: workflow.checked !== null },
  ];
  return (
    <ol className="stages" aria-label="Этапы процесса">
      {stages.map((stage) => (
        <li
          key={stage.key}
          className={`stages__step${stage.done ? " stages__step--done" : ""}${stage.current ? " stages__step--current" : ""}`}
          aria-current={stage.current ? "step" : undefined}
        >
          {stage.label}
        </li>
      ))}
    </ol>
  );
}

/** One line for the live status region while a workflow runs. */
export function workflowStatus(workflow: TurnWorkflow): string {
  if (workflow.checked) {
    const { kept, dropped, stale } = workflow.checked;
    const base = `Цитаты сверены с документами: ${kept} подтверждено, ${dropped} отклонено`;
    return stale ? `${base}; документ изменился во время анализа` : `${base}…`;
  }
  const running = workflow.steps.filter((step) => step.state === "running");
  if (running.length > 0) return `${running.map((step) => TASK_PROGRESS[step.task]).join(", ")}…`;
  return "Планирую шаги…";
}

function stateNotice(result: WorkflowResult): string | null {
  const sources = result.steps.reduce((n, step) => n + step.sources, 0);
  const notes = result.steps.map((step) => step.note).filter((note): note is string => Boolean(note));
  const NOTICE: Record<WorkflowState, string | null> = {
    completed: null,
    completed_partial: `Результат неполный: часть шагов выполнена не полностью.${notes.length ? ` ${notes.join(" ")}` : ""}`,
    budget_exhausted: `Бюджет времени исчерпан: проверено источников — ${sources}, остальное не проверялось. Результат неполный.`,
    stale_snapshot: "Документ изменился во время анализа — обновите анализ. Цитаты прежнего текста фактами не считаются.",
    insufficient_evidence: "Недостаточно данных: в доступной вам базе не нашлось проверяемых цитат по вопросу.",
    tool_error: "Часть проверок не выполнена: инструмент чтения не ответил. Результат неполный.",
    model_unavailable: "Модель недоступна: показан результат правил сервера, без выводов модели.",
    cancelled: "Процесс остановлен: результат неполный.",
    sources_changed: "Часть прочитанных источников стала недоступна во время ответа: ответ не показан. Задайте вопрос ещё раз.",
  };
  return NOTICE[result.state];
}

/** DEF-M13-001: a quote of a non-approved document the reader allowed — its status, said next to the quote. */
const UNAPPROVED_MARK: Record<string, string> = {
  draft: "Черновик — не утверждённое знание",
  in_review: "На рассмотрении — не утверждённое знание",
  deprecated: "Устаревший документ — не утверждённое знание",
};

function Quote({ item }: { item: EvidenceItem | undefined }) {
  if (!item || !item.quote) return null;
  const href = item.document_id
    ? `/documents/${encodeURIComponent(item.document_id)}${item.section_anchor ? `#${item.section_anchor}` : ""}`
    : null;
  return (
    <figure className="workflow__quote">
      <blockquote>«{item.quote}»</blockquote>
      <figcaption>
        {href ? <Link to={href}>{item.document_id}</Link> : item.document_id}
        {item.section ? `, раздел «${item.section}»` : ""}
        {item.status ? `, ${docStatusLabel(item.status).toLocaleLowerCase("ru")}` : ""}
        {item.kind === "unapproved_quote" ? (
          <span className="workflow__unapproved">{UNAPPROVED_MARK[item.status ?? ""] ?? "Не утверждённое знание"}</span>
        ) : null}
      </figcaption>
    </figure>
  );
}

function Comparison({ conflicts, evidence }: { conflicts: ConflictItem[]; evidence: Map<string, EvidenceItem> }) {
  const resolution = conflicts[0]?.resolution;
  return (
    <div className="workflow__section">
      <h4 className="workflow__title">Сравнение утверждений</h4>
      <div className="workflow__scroll" role="region" aria-label="Сравнение утверждений" tabIndex={0}>
        <table className="workflow__table">
          <thead>
            <tr>
              <th scope="col">Утверждение</th>
              <th scope="col">Источник A</th>
              <th scope="col">Источник B</th>
              <th scope="col">Вывод</th>
            </tr>
          </thead>
          <tbody>
            {conflicts.map((conflict, index) => {
              const [first, ...rest] = conflict.evidence_ids;
              return (
                <tr key={`${conflict.subject}-${conflict.predicate}-${index}`}>
                  <th scope="row">
                    {conflict.subject} · {PREDICATE_LABEL[conflict.predicate] ?? conflict.predicate}
                  </th>
                  <td>
                    <Quote item={first ? evidence.get(first) : undefined} />
                  </td>
                  <td>
                    {rest.map((id) => (
                      <Quote key={id} item={evidence.get(id)} />
                    ))}
                  </td>
                  <td>
                    <strong>{CONFLICT_LABEL[conflict.classification]}</strong>
                    <span className="workflow__explain">{conflict.explanation}</span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {resolution ? <p className="workflow__hint">{resolution}</p> : null}
      </div>
    </div>
  );
}

function Gaps({
  gaps,
  evidence,
  draftButton,
}: {
  gaps: GapItem[];
  evidence: Map<string, EvidenceItem>;
  draftButton: ReactNode;
}) {
  return (
    <section className="workflow__section" role="region" aria-label="Пробелы в доступной вам базе SKH">
      <h4 className="workflow__title">Пробелы в доступной вам базе SKH</h4>
      <p className="workflow__hint">
        Пробел относится только к доступной вам базе SKH: «нет здесь» не означает «нет в банке».
      </p>
      {GAP_GROUPS.map((group) => {
        const items = gaps.filter((gap) => gap.category === group.category);
        if (items.length === 0) return null;
        return (
          <div className="workflow__gap-group" key={group.category}>
            <h5 className="workflow__subtitle">
              {group.title} · {items.length}
            </h5>
            <ul aria-label={group.title} className="workflow__list">
              {items.map((gap, index) => (
                <li key={`${gap.topic}-${index}`}>
                  <p>
                    <strong>{gap.topic}</strong>
                    {gap.document_id ? ` (${gap.document_id})` : ""}: {gap.explanation}
                  </p>
                  {gap.evidence_ids.map((id) => (
                    <Quote key={id} item={evidence.get(id)} />
                  ))}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {draftButton}
    </section>
  );
}

function linkKind(link: WorkflowLink): string {
  if (link.declared) return `объявленная связь «${link.relation}»`;
  return `ссылка, не зависимость${link.via.includes("inline") ? " (WikiLink)" : ""}`;
}

/** M14: how far a declared link is confirmed — never «confirmed» for a draft's declaration. */
const ELIGIBILITY_TEXT: Record<GraphEligibility, string> = {
  verified: "подтверждена: объявлена в утверждённом документе",
  declared_unapproved: "объявлена в неутверждённом документе — не подтверждённое знание",
  historical: "историческая: объявлена в устаревшем документе",
};

/** M14.1 GR-16: a reference is connectivity — said where it was written, never «подтверждена». */
const REFERENCE_TEXT: Record<GraphEligibility, string> = {
  verified: "ссылка из утверждённого документа",
  declared_unapproved: "ссылка из неутверждённого документа",
  historical: "ссылка из устаревшего документа",
};

const GRAPH_TEXT: Record<WorkflowPath["graph"], string> = { entity: "граф сущностей", document: "граф документов" };

/** M14.1 (GR-01, GR-02, GR-10, GR-11): the heading of one path — graph, meaning and direction, admission, cut. */
function pathHeading(path: WorkflowPath, names: Map<string, string>, cut: boolean): string {
  const a = names.get(path.nodes[0] ?? "") ?? `«${path.nodes[0] ?? "?"}»`;
  const b = names.get(path.nodes[path.nodes.length - 1] ?? "") ?? `«${path.nodes[path.nodes.length - 1] ?? "?"}»`;
  const meaning =
    path.meaning === "data_flow"
      ? `поток данных${path.reverse ? " в обратном направлении" : ""}: из ${a} в ${b}`
      : path.meaning === "dependency"
        ? `зависимость: ${a} зависит от ${b} (не поток данных)`
        : `связность: ${a} и ${b} связаны цепочкой связей — не поток данных и не зависимость`;
  const admission = path.confirmed
    ? path.meaning === "connected"
      ? "все связи из утверждённых документов"
      : "подтверждён"
    : path.eligibility === "historical"
      ? "не подтверждён: есть связь из устаревшего документа"
      : "не подтверждён: есть связь из неутверждённого документа";
  const more = cut && path.found != null && path.found > path.shown ? ` · показаны ${path.shown} из ${path.found}` : "";
  return `Путь ${path.number} · ${GRAPH_TEXT[path.graph]} · ${meaning} · ${admission}${more}`;
}

function graphName(link: WorkflowLink, id: string): string {
  if (id === link.source) return `«${link.source_label ?? link.source}»`;
  if (id === link.target) return `«${link.target_label ?? link.target}»`;
  return `«${id}»`;
}

/** An M14 link (it has an edge id): the declared arrow, how far it is confirmed, who declared it, where the data goes. */
function GraphLinkItem({ link }: { link: WorkflowLink }) {
  const predicate =
    link.graph === "document" && !link.declared ? `${link.relation} (ссылка, не зависимость)` : (link.label ?? link.relation);
  return (
    <li>
      {graphName(link, link.source)} — {predicate} → {graphName(link, link.target)}
      {link.eligibility ? (
        <span className={`workflow__eligibility workflow__eligibility--${link.eligibility}`}>
          {" "}
          ·{" "}
          {link.graph === "document" && link.relation === "references"
            ? REFERENCE_TEXT[link.eligibility]
            : ELIGIBILITY_TEXT[link.eligibility]}
        </span>
      ) : null}
      {link.declared_in && link.declared_in.length > 0 ? (
        <span>
          {" "}
          · объявлено в{" "}
          {link.declared_in.map((id, index) => {
            // T51: the revision of the declaration the link was checked at (aligned with `declared_in`)
            const revision = link.revisions?.length === link.declared_in?.length ? link.revisions?.[index] : undefined;
            return (
              <span key={id}>
                {index > 0 ? ", " : ""}
                <Link to={`/documents/${encodeURIComponent(id)}`}>{id}</Link>
                {revision ? <span title={revision}> (ревизия {shortRevision(revision)})</span> : null}
              </span>
            );
          })}
        </span>
      ) : null}
      {link.flow_from && link.flow_to ? ` · данные: ${graphName(link, link.flow_from)} → ${graphName(link, link.flow_to)}` : ""}
    </li>
  );
}

function GraphLinks({ result }: { result: WorkflowResult }) {
  const rows: ReactNode[] = [];
  let currentPath: string | null = null;
  const paths = new Map((result.paths ?? []).map((p) => [p.path_id, p]));
  const names = new Map<string, string>();
  for (const link of result.links) {
    names.set(link.source, `«${link.source_label ?? link.source}»`);
    names.set(link.target, `«${link.target_label ?? link.target}»`);
  }
  const searches = new Set<string>(); // a cut is said once per search
  result.links.forEach((link, index) => {
    const key = `${link.edge_id ?? link.source}-${link.target}-${index}`;
    if (!link.edge_id) {
      rows.push(
        <li key={key}>
          {link.source} → {link.target} — {linkKind(link)}
          {link.status ? `, ${docStatusLabel(link.status).toLocaleLowerCase("ru")}` : ""}
        </li>,
      );
      return;
    }
    const pathKey = link.path_id ?? (link.path != null ? `n${link.path}` : null);
    if (link.direction === "path" && pathKey != null && pathKey !== currentPath) {
      currentPath = pathKey;
      const path = link.path_id ? paths.get(link.path_id) : undefined;
      let heading = `Путь ${link.path ?? ""} — цепочка объявленных связей, не причинность`;
      if (path) {
        const search = [path.graph, path.asked_from, path.asked_to, path.found ?? "", path.shown].join("|");
        heading = `${pathHeading(path, names, !searches.has(search))} — цепочка объявленных связей, не причинность`;
        searches.add(search);
      }
      rows.push(
        <li key={`path-${pathKey}`} className="workflow__path-heading">
          {heading}
        </li>,
      );
    }
    rows.push(<GraphLinkItem key={key} link={link} />);
  });
  for (const path of result.paths ?? []) {
    if (!path.complete) {
      rows.push(
        <li key={`broken-${path.path_id}`} className="workflow__explain">
          Путь {path.number} ({GRAPH_TEXT[path.graph]}) не подтверждён целиком: часть его связей изменилась во время
          ответа; оставшиеся связи показаны как отдельные факты, а не как путь.
        </li>,
      );
    }
  }
  const flows = result.derived_flows ?? [];
  const dropped = result.dropped_links ?? 0;
  const outOfScope = result.out_of_scope_links ?? 0;
  return (
    <section className="workflow__section" role="region" aria-label="Связи">
      <h4 className="workflow__title">Связи</h4>
      {rows.length > 0 ? <ul className="workflow__list">{rows}</ul> : null}
      {flows.length > 0 ? (
        <>
          <p className="workflow__hint">Потоки данных — вывод сервера из двух объявленных связей, а не связь графа</p>
          <ul className="workflow__list">
            {flows.map((flow) => (
              <li key={flow.edge_ids.join("+")}>
                «{flow.source_label ?? flow.source}» → «{flow.via_label ?? flow.via}» → «{flow.target_label ?? flow.target}»
                {flow.eligibility !== "verified" ? ` · ${ELIGIBILITY_TEXT[flow.eligibility]}` : ""}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {dropped > 0 ? (
        <p className="workflow__explain">
          {/* M14.1: a lost document withholds the whole answer (SEC-03); this count is changed sources or no re-check */}
          Не показано {dropped} {pluralRu(dropped, "связь", "связи", "связей")}: их документы-источники изменились во
          время ответа или их не удалось перепроверить.
        </p>
      ) : null}
      {outOfScope > 0 ? (
        <p className="workflow__explain">
          Вне заданной рамки документов не показано: {outOfScope} {pluralRu(outOfScope, "связь", "связи", "связей")}.
        </p>
      ) : null}
    </section>
  );
}

const ASPECT_TEXT: Record<string, string> = {
  purpose: "назначение",
  boundary: "границы",
  characteristic_entities: "сущности",
  constraint: "ограничения",
  typical_relation: "связь",
  alias_signal: "другие названия",
  tag_signal: "метки",
  member_purpose: "назначение документа области",
  gap: "пробел",
};
// M14.1 SM-01: why a claim is not asserted — the analyst's assessment of its source
const ACTUALITY_MARK: Record<string, string> = {
  outdated: "источник отмечен аналитиком как неактуальный",
  needs_clarification: "источник требует уточнения",
};
const MODALITY_TEXT: Record<string, string> = {
  asserted: "",
  conditional: "условное",
  negated: "отрицание",
  hypothesis: "гипотеза",
  historical: "историческое",
  unknown: "",
};

function ProfileClaimItem({ claim }: { claim: SemanticProfileClaim }) {
  const marks = [
    MODALITY_TEXT[claim.modality],
    claim.experimental ? "экспериментальный признак" : "",
    claim.source?.actuality ? ACTUALITY_MARK[claim.source.actuality] ?? "" : "",
  ].filter(Boolean);
  const docs = claim.source?.document_id ? [claim.source.document_id] : (claim.source?.declared_in ?? []);
  return (
    <li>
      <span className="muted">{ASPECT_TEXT[claim.aspect] ?? claim.aspect}: </span>
      {claim.text}
      {marks.length > 0 ? <span className="workflow__eligibility"> · {marks.join(" · ")}</span> : null}
      {docs.length > 0 ? (
        <span className="muted">
          {" "}
          — {docs.map((id, i) => (
            <span key={id}>
              {i > 0 ? ", " : ""}
              <Link to={`/documents/${encodeURIComponent(id)}`}>{id}</Link>
            </span>
          ))}
        </span>
      ) : null}
    </li>
  );
}

/** M14.E1: derived passports — collapsed, labelled, never citations; a suppressed one is only counted. */
function ProfilesSection({ result }: { result: WorkflowResult }) {
  const profiles = result.profiles ?? [];
  const suppressed = result.suppressed_profiles ?? 0;
  return (
    <section className="workflow__section" role="region" aria-label="Паспорта — производное знание">
      <h4 className="workflow__title">Паспорта — производное знание</h4>
      <p className="workflow__hint">
        Сводка из утверждённых документов и объявленных связей, собранная сервером: не доказательство и не цитата. Ответ
        опирается только на проверенные цитаты выше.
      </p>
      {profiles.map((profile) => (
        <details key={profile.profile_id} className="workflow__details">
          <summary>
            {profile.label}
            {profile.experimental ? " (экспериментальная область)" : ""}
            {profile.aggregate ? " — сводка документов области, не описание области" : ""}
            {profile.state === "incomplete" ? " — неполный" : ""}
          </summary>
          <ul className="workflow__list">
            {profile.claims
              .filter((claim) => claim.aspect !== "gap")
              .map((claim) => (
                <ProfileClaimItem key={claim.claim_id} claim={claim} />
              ))}
          </ul>
          {profile.gaps.length > 0 ? (
            <p className="workflow__explain">
              Не найдено в доступных документах: {profile.gaps.map((gap) => ASPECT_TEXT[gap] ?? gap).join(", ")}.
            </p>
          ) : null}
        </details>
      ))}
      {suppressed > 0 ? (
        <p className="workflow__explain">
          {suppressed === 1
            ? "Паспорт не показан: его документы-источники или их оценка актуальности изменились во время ответа."
            : `Не показано паспортов: ${suppressed} — их документы-источники или их оценка актуальности изменились во время ответа.`}
        </p>
      ) : null}
    </section>
  );
}

export interface WorkflowPanelProps {
  result: WorkflowResult;
  question: string;
  compact?: boolean;
  /** Puts a skill and the question into the composer — the reader sends it (never sent automatically). */
  onRunSkill?: (skillId: string, question: string) => void;
}

export function WorkflowPanel({ result, question, compact = false, onRunSkill }: WorkflowPanelProps) {
  const evidence = new Map(result.evidence.map((item) => [item.id, item]));
  const notice = stateNotice(result);
  const runSkill = result.next_actions.find((action) => action.kind === "run_skill" && action.target === "coauthor_outline");
  const draftButton =
    runSkill && onRunSkill ? (
      <p className="workflow__actions">
        <button type="button" className="button button--secondary button--sm" onClick={() => onRunSkill("coauthor_outline", question)}>
          Создать черновик навыком «Соавтор»
        </button>
        <span className="workflow__hint">Навык и вопрос окажутся в поле ввода; отправите вы. Черновик принимает человек.</span>
      </p>
    ) : null;
  const otherActions = result.next_actions.filter((action) => action !== runSkill);
  const trace = result.trace;
  return (
    <section className={`workflow${compact ? " workflow--compact" : ""}`} role="region" aria-label="Результат ассистента">
      <h3 className="workflow__heading">Результат ассистента</h3>
      <p className="workflow__disclaimer">
        Это результат ассистента, а не утверждённое знание: цитаты сверены сервером с документами, выводы и пробелы
        проверяют и решают люди.
      </p>
      {notice ? (
        <p className="workflow__notice" role="status">
          {notice}
        </p>
      ) : null}

      {result.conflicts.length > 0 ? <Comparison conflicts={result.conflicts} evidence={evidence} /> : null}
      {result.gaps.length > 0 ? <Gaps gaps={result.gaps} evidence={evidence} draftButton={draftButton} /> : null}

      {result.outline ? (
        <section className="workflow__section" role="region" aria-label="План документа">
          <h4 className="workflow__title">План документа</h4>
          <p className="workflow__hint">
            Шаблон {result.outline.template_id}, версия {result.outline.template_version} · «{result.outline.title}»
          </p>
          <ol className="workflow__list">
            {result.outline.sections.map((section) => (
              <li key={section.heading}>
                <p>
                  <strong>{section.heading}</strong>
                  {section.required ? " (обязательный)" : ""} — {OUTLINE_STATE[section.state]}
                </p>
                {section.evidence_ids.map((id) => (
                  <Quote key={id} item={evidence.get(id)} />
                ))}
                {section.missing.map((text) => (
                  <p key={text} className="workflow__explain">
                    {text}
                  </p>
                ))}
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {result.links.length > 0 ||
      (result.derived_flows ?? []).length > 0 ||
      (result.dropped_links ?? 0) > 0 ||
      (result.out_of_scope_links ?? 0) > 0 ? (
        <GraphLinks result={result} />
      ) : null}

      {(result.profiles ?? []).length > 0 || (result.suppressed_profiles ?? 0) > 0 ? <ProfilesSection result={result} /> : null}

      {otherActions.length > 0 || (runSkill && !draftButton) ? (
        <section className="workflow__section" role="region" aria-label="Что можно сделать дальше">
          <h4 className="workflow__title">Что можно сделать дальше</h4>
          <ul className="workflow__list">
            {[...(runSkill && !draftButton ? [runSkill] : []), ...otherActions].map((action) => (
              <li key={`${action.kind}-${action.target ?? action.label}`}>
                {action.kind === "open_document" && action.target ? (
                  <Link to={`/documents/${encodeURIComponent(action.target)}`}>{action.label}</Link>
                ) : (
                  action.label
                )}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {result.scope ? (
        <section className="workflow__section" role="region" aria-label="Область проверки">
          <h4 className="workflow__title">Область проверки</h4>
          <p>Проверено: {result.scope.checked}.</p>
          {result.scope.not_checked.length > 0 ? <p>Не проверялось: {result.scope.not_checked.join(", ")}.</p> : null}
        </section>
      ) : null}

      <details className="workflow__details">
        <summary>Как получен ответ</summary>
        <ul className="workflow__list" aria-label="Шаги процесса">
          {result.steps.map((step) => (
            <li key={step.id}>
              <strong>{TASK_DONE[step.task]}</strong> — {STEP_STATE[step.state]}
              {step.tools && step.tools.length > 0 ? ` · инструменты: ${step.tools.map((tool) => TOOL_LABEL[tool] ?? tool).join(", ")}` : ""}
              {` · ${step.duration_ms} мс · источников: ${step.sources}`}
              {step.note ? <span className="workflow__explain">{step.note}</span> : null}
            </li>
          ))}
        </ul>
        {trace ? (
          <>
            <p>
              Навык {trace.skill_id}, версия {trace.skill_version},{" "}
              {trace.plan_source === "model" ? "план предложила модель, сервер его проверил" : "план навыка по умолчанию"}.
            </p>
            <p>
              Вызовов инструментов: {trace.tool_calls}, вызовов модели: {trace.model_calls}, {trace.duration_ms} мс.
              {result.dropped_evidence > 0
                ? ` Сервер отклонил ${result.dropped_evidence} ${pluralRu(result.dropped_evidence, "цитату", "цитаты", "цитат")}.`
                : ""}
              {result.unfocused_evidence
                ? ` Не показано как не относящееся к вопросу: ${result.unfocused_evidence} ${pluralRu(result.unfocused_evidence, "цитата", "цитаты", "цитат")}.`
                : ""}
            </p>
            <p>Токены: {trace.tokens === "not_reported" ? "провайдер не сообщает" : trace.tokens}.</p>
          </>
        ) : null}
      </details>
    </section>
  );
}
