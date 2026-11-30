import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type {
  EntityDetail,
  EntityEvidence,
  EntityKind,
  EntityPath,
  EntityPredicate,
  EntityRelationView,
  EntitySubgraph,
  EntitySummary,
  GraphEdge,
  GraphNode,
  RelationCandidate,
} from "../api/types";
import { GraphCanvas } from "../components/GraphCanvas";
import { GraphViewsNav } from "../components/GraphViewsNav";
import { EmptyState, ErrorState, Loading, Notice } from "../components/Feedback";
import { Button } from "../components/ui/Button";
import {
  EDGE_LEGEND,
  ENTITY_KIND_LABEL,
  ENTITY_KIND_ORDER,
  ENTITY_LABELS,
  ENTITY_STATUS_LABEL,
  HIDDEN_END_PREFIX,
  HIDDEN_ENTITY_LABEL,
  HYPOTHESIS_PREFIX,
  INCOMING_PHRASE,
  PREDICATE_LABEL,
  describeEntityEdge,
  describeEntityNode,
  entityEdge,
  entityNode,
  shortRevision,
  useEntitySummaries,
  type EntityEdgeState,
} from "../lib/entityGraph";
import { layoutGraph } from "../lib/graph";
import { useNodePositions } from "../lib/graphPositions";
import { pluralRu, STATUS_LABEL } from "../lib/labels";
import { quoteHref } from "../lib/quoteLink";

/**
 * `/graph/entities` — «Предметные сущности» (M9, docs/ENTITY_GRAPH.md): systems, integrations, datasets, business
 * entities, attributes and constraints declared by approved documents, with typed relations and their evidence.
 * Verified facts only by default; unconfirmed (draft / deprecated sources) only on request. Large bases are browsed
 * by kind with server paging and a neighbourhood per entity — never a truncated global picture.
 */
export function EntityGraphPage() {
  const [params, setParams] = useSearchParams();
  const selected = params.get("entity");
  const kind = (params.get("kind") ?? "") as EntityKind | "";
  const q = params.get("q") ?? "";
  const all = params.get("status") === "all";
  const status = all ? "all" : undefined;
  // DEF-24: one relation type for the map, the relations, the hypotheses and the path (an unknown one is ignored)
  const rawPredicate = params.get("predicate") ?? "";
  const predicate = (Object.prototype.hasOwnProperty.call(PREDICATE_LABEL, rawPredicate) ? rawPredicate : "") as EntityPredicate | "";
  const [query, setQuery] = useState(q);

  const update = useCallback(
    (changes: Record<string, string | null>) => {
      const next = new URLSearchParams(params);
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      setParams(next);
    },
    [params, setParams],
  );

  // --- the list (server paging) ---
  const [items, setItems] = useState<EntitySummary[]>([]);
  const [total, setTotal] = useState(0);
  const [cursor, setCursor] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [listError, setListError] = useState<ApiError | null>(null);
  const [listLoading, setListLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setListLoading(true);
    setListError(null);
    api
      .entities({ kind: kind || undefined, q: q || undefined, status, predicate: predicate || undefined, limit: 50 })
      .then((page) => {
        if (!active) return;
        setItems(page.items);
        setTotal(page.total);
        setCursor(page.next_cursor);
        setStale(page.stale);
      })
      .catch((err: unknown) => active && setListError(err instanceof ApiError ? err : new ApiError(0, "network", "Нет связи с сервером.", null)))
      .finally(() => active && setListLoading(false));
    return () => {
      active = false;
    };
  }, [kind, q, status, predicate]);

  async function loadMore() {
    if (!cursor) return;
    try {
      const page = await api.entities({ kind: kind || undefined, q: q || undefined, status, predicate: predicate || undefined, limit: 50, cursor });
      setItems((prev) => [...prev, ...page.items.filter((e) => !prev.some((p) => p.id === e.id))]);
      setCursor(page.next_cursor);
    } catch (err) {
      setListError(err instanceof ApiError ? err : new ApiError(0, "network", "Нет связи с сервером.", null));
    }
  }

  // --- the selected entity ---
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [near, setNear] = useState<EntitySubgraph | null>(null);
  const [detailError, setDetailError] = useState<ApiError | null>(null);
  const [depth, setDepth] = useState(1);
  useEffect(() => {
    if (!selected) {
      setDetail(null);
      setNear(null);
      return;
    }
    let active = true;
    setDetailError(null);
    Promise.all([api.entity(selected, status), api.entityNeighbours(selected, { depth, status, limit: 100, predicate: predicate || undefined })])
      .then(([d, n]) => {
        if (!active) return;
        setDetail(d);
        setNear(n);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setDetail(null);
        setNear(null);
        setDetailError(err instanceof ApiError ? err : new ApiError(0, "network", "Нет связи с сервером.", null));
      });
    return () => {
      active = false;
    };
  }, [selected, status, depth, predicate]);

  // M10 hypotheses: opt-in, drawn dashed, never part of the verified neighbourhood or a path
  const [overlay, setOverlay] = useState(false);
  const [hypotheses, setHypotheses] = useState<RelationCandidate[]>([]);
  useEffect(() => {
    if (!overlay) {
      setHypotheses([]);
      return;
    }
    let active = true;
    api
      .discoveryCandidates()
      .then((page) => active && setHypotheses(page.items))
      .catch(() => active && setHypotheses([]));
    return () => {
      active = false;
    };
  }, [overlay]);
  const shownHypotheses = useMemo(() => (predicate ? hypotheses.filter((h) => h.predicate === predicate) : hypotheses), [hypotheses, predicate]);
  const verifiedNodes = useMemo(() => (near ? near.nodes.map(entityNode) : []), [near]);
  const verifiedEdges = useMemo(() => (near ? near.edges.map(entityEdge) : []), [near]);
  // DEF-20: the other end of a hypothesis may be an entity outside the neighbourhood — read it with the reader's rights
  const outsideIds = useMemo(() => endsOutside(verifiedNodes, shownHypotheses), [verifiedNodes, shownHypotheses]);
  const outside = useEntitySummaries(outsideIds, status);
  const { nodes, edges, hidden } = useMemo(
    () => overlayHypotheses(verifiedNodes, verifiedEdges, shownHypotheses, outside),
    [verifiedNodes, verifiedEdges, shownHypotheses, outside],
  );
  // verified / declared / deprecated / hypothesis: each drawn, described and voiced in its own way (DEF-21)
  const edgeStates = useMemo(() => new Map((near?.edges ?? []).map((e) => [e.id, e.status])), [near]);
  // DEF-16: a verified relation another approved document denies says so on the map too (the inspector shows details)
  const contested = useMemo(
    () => new Map((detail?.diagnostics ?? []).filter((d) => d.code === CONTRADICTED && d.label).map((d) => [d.label as string, d.document_id ?? ""])),
    [detail],
  );
  const describeEdge = useCallback(
    (edge: GraphEdge) => {
      const base = describeEntityEdge(edge, edgeStates);
      const by = contested.get(edge.id);
      return by === undefined ? base : { ...base, text: `${base.text} · оспаривается документом ${by}` };
    },
    [edgeStates, contested],
  );
  const shownStates = useMemo(() => {
    const states = new Set<EntityEdgeState>(["verified"]);
    if (all) ["declared", "deprecated"].forEach((state) => states.add(state as EntityEdgeState));
    if (overlay) states.add("hypothesis");
    return states;
  }, [all, overlay]);
  const layout = useMemo(() => layoutGraph(nodes, edges, near?.focus ?? null), [nodes, edges, near]);
  const positions = useNodePositions(`entities|${selected ?? ""}|${depth}|${all ? "all" : "verified"}|${predicate}`, `entities|${selected ?? ""}`);
  const [focusRequest, setFocusRequest] = useState<{ id: string; nonce: number } | null>(null);

  return (
    <div className="entity-graph">
      <GraphViewsNav current="/graph/entities" />
      <header className="entity-graph__head">
        <h1>Предметные сущности</h1>
        <p className="muted">
          Системы, интеграции, датасеты, бизнес-сущности, атрибуты и ограничения, объявленные в документах, и типизированные
          связи между ними. У каждой связи — документ, ревизия и цитата, на которых она основана.
        </p>
      </header>
      {stale ? (
        <Notice tone="warning">
          <p>Граф сущностей не удалось пересобрать после последней синхронизации: показана предыдущая исправная проекция.</p>
        </Notice>
      ) : null}
      <div className="entity-graph__layout">
        <section className="entity-graph__list" aria-labelledby="entity-list-title">
          <h2 id="entity-list-title" className="visually-hidden">
            Список сущностей
          </h2>
          <form
            className="entity-graph__filters"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              update({ q: query.trim() || null });
            }}
          >
            <label htmlFor="entity-q">Найти</label>
            <input id="entity-q" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Название, ключ или псевдоним" />
            <label htmlFor="entity-kind">Вид</label>
            <select id="entity-kind" value={kind} onChange={(e) => update({ kind: e.target.value || null })}>
              <option value="">Все виды</option>
              {ENTITY_KIND_ORDER.map((k) => (
                <option key={k} value={k}>
                  {ENTITY_KIND_LABEL[k]}
                </option>
              ))}
            </select>
            <label htmlFor="entity-predicate">Тип связи</label>
            <select id="entity-predicate" value={predicate} onChange={(e) => update({ predicate: e.target.value || null })}>
              <option value="">Все типы связей</option>
              {Object.entries(PREDICATE_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <label className="entity-graph__toggle">
              <input type="checkbox" checked={all} onChange={(e) => update({ status: e.target.checked ? "all" : null })} /> Показать
              неутверждённые и устаревшие
            </label>
            <label className="entity-graph__toggle">
              <input type="checkbox" checked={overlay} onChange={(e) => setOverlay(e.target.checked)} /> Показать гипотезы (не
              подтверждены)
            </label>
          </form>
          <p className="muted entity-graph__scope">
            {all
              ? "Показаны все объявленные сущности: неутверждённые и устаревшие отмечены."
              : "Показаны только подтверждённые сущности и связи из утверждённых документов."}
            {predicate ? ` Только сущности со связью «${PREDICATE_LABEL[predicate]}» и только такие связи — в списке, на карте, в карточке и в пути.` : ""}
          </p>
          {listLoading ? <Loading label="Загрузка сущностей…" /> : null}
          {listError ? <ErrorState error={listError} title="Сущности не загружены" /> : null}
          {!listLoading && !listError && items.length === 0 ? (
            <EmptyState title="Сущностей нет">
              <p>Сущности появляются, когда утверждённые документы объявляют их в поле `entities`.</p>
            </EmptyState>
          ) : null}
          <ul className="entity-graph__items" aria-label="Сущности">
            {items.map((entity) => (
              <li key={entity.id}>
                <button
                  type="button"
                  className={entity.id === selected ? "entity-item entity-item--current" : "entity-item"}
                  aria-current={entity.id === selected ? "true" : undefined}
                  onClick={() => update({ entity: entity.id })}
                >
                  <span className={`entity-kind entity-kind--${entity.kind}`}>{entity.kind_label}</span>
                  <span className="entity-item__name">{entity.name}</span>
                  <code className="doc-id">{entity.key}</code>
                  <span className="muted">
                    {entity.degree} {pluralRu(entity.degree, "связь", "связи", "связей")}
                  </span>
                  {entity.status !== "verified" ? <span className={`entity-status entity-status--${entity.status}`}>{ENTITY_STATUS_LABEL[entity.status]}</span> : null}
                </button>
              </li>
            ))}
          </ul>
          {items.length > 0 ? (
            <p className="muted">
              Показано {items.length} из {total}
            </p>
          ) : null}
          {cursor ? (
            <Button size="sm" onClick={() => void loadMore()}>
              Показать ещё
            </Button>
          ) : null}
        </section>
        <section className="entity-graph__map" aria-label="Окружение сущности">
          {!selected ? (
            <EmptyState title="Выберите сущность">
              <p>Слева — сущности по видам. Выберите одну, чтобы увидеть её связи на карте и доказательства каждой связи.</p>
            </EmptyState>
          ) : null}
          {detailError ? (
            detailError.status === 404 ? (
              <EmptyState title="Сущность не найдена или недоступна">
                <p>Её нет в утверждённых документах, к которым у вас есть доступ.</p>
              </EmptyState>
            ) : (
              <ErrorState error={detailError} title="Сущность не загружена" />
            )
          ) : null}
          {near && nodes.length > 0 ? (
            <>
              <div className="entity-graph__bar">
                <label htmlFor="entity-depth">Глубина</label>
                <select id="entity-depth" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
                  <option value={1}>1 шаг</option>
                  <option value={2}>2 шага</option>
                </select>
                {near.partial ? (
                  <span className="muted">
                    Показано {near.nodes.length} из {near.total_nodes}
                  </span>
                ) : null}
                {overlay && hidden > 0 ? (
                  <span className="muted">
                    Гипотез к скрытым сущностям: {hidden} — они недоступны вам или вне фильтра статуса и показаны без названия.
                  </span>
                ) : null}
              </div>
              <GraphCanvas
                nodes={nodes}
                edges={edges}
                layout={layout}
                overrides={positions.overrides}
                onMoveNode={positions.move}
                onResetLayout={positions.reset}
                center={near.focus}
                selectedId={selected}
                matches={new Set()}
                labels={ENTITY_LABELS}
                onSelect={(id) => {
                  if (id && id.startsWith("ent:")) {
                    update({ entity: id });
                    setFocusRequest({ id, nonce: Date.now() });
                  }
                }}
                focusRequest={focusRequest}
                describeEdge={describeEdge}
                describeNode={describeEntityNode}
              />
              <EntityLegend shown={shownStates} />
            </>
          ) : null}
        </section>
        {detail ? <EntityInspector detail={detail} candidates={items} status={status} predicate={predicate} /> : null}
      </div>
    </div>
  );
}

/** The map's legend, outside the canvas so it is never clipped: only the kinds of edge this view can draw (DEF-21). */
function EntityLegend({ shown }: { shown: ReadonlySet<EntityEdgeState> }) {
  return (
    <ul className="entity-legend" aria-label="Условные обозначения карты">
      {EDGE_LEGEND.filter((item) => shown.has(item.state)).map((item) => (
        <li key={item.state}>
          <svg className="entity-legend__sample" width="32" height="10" aria-hidden="true" focusable="false">
            <line x1="1" y1="5" x2="31" y2="5" className={`graph-edge graph-edge--${item.modifier}`} />
          </svg>
          {item.label}
        </li>
      ))}
    </ul>
  );
}

/** The graph's warning: a verified relation that another approved document denies (DEF-16, label = relation id). */
const CONTRADICTED = "entity_relation_contradicted";

/** The path target search: one server page of matches, after a short pause in typing. */
const PATH_SEARCH_LIMIT = 20;
const PATH_SEARCH_DELAY_MS = 250;

/** DEF-19: the MR that approved this revision — shown only when the server matched it exactly, and only as a web link. */
function approvingMr(evidence: EntityEvidence) {
  const url = evidence.merge_request_url;
  if (!url || !/^https?:\/\//i.test(url)) return null;
  return (
    <>
      {" · "}
      <a href={url} target="_blank" rel="noopener noreferrer">
        утверждено в MR
      </a>
      {evidence.merge_proposal_id ? (
        <>
          {" ("}
          <Link to={`/drafts/${encodeURIComponent(evidence.merge_proposal_id)}`}>черновик</Link>
          {")"}
        </>
      ) : null}
    </>
  );
}

function Evidence({ evidence }: { evidence: EntityEvidence }) {
  return (
    <div className="entity-evidence">
      {evidence.excerpt ? <blockquote className="entity-evidence__quote">{evidence.excerpt}</blockquote> : <p className="muted">Объявлено в поле {evidence.field} (без цитаты).</p>}
      <p className="entity-evidence__source">
        <Link to={quoteHref(evidence.url, evidence.excerpt, evidence.section, evidence.start_offset)}>{evidence.document_title}</Link> · ревизия{" "}
        {shortRevision(evidence.revision)}
        {evidence.section ? ` · раздел «${evidence.section}»` : ""}
        {evidence.status !== "approved" ? ` · документ: ${(STATUS_LABEL[evidence.status as keyof typeof STATUS_LABEL] ?? evidence.status).toLocaleLowerCase("ru")}` : ""}
        {approvingMr(evidence)}
      </p>
    </div>
  );
}

function incoming(rel: EntityRelationView): string {
  return INCOMING_PHRASE[rel.predicate] ?? `${rel.predicate_label} (эта сущность)`;
}

function relationName(rel: EntityRelationView, self: string): string {
  return rel.direction === "out" ? `${rel.predicate_label} ${rel.other.name}` : `${rel.other.name} ${incoming(rel)} («${self}»)`;
}

function EntityInspector({
  detail,
  candidates,
  status,
  predicate,
}: {
  detail: EntityDetail;
  candidates: EntitySummary[];
  status: string | undefined;
  predicate: EntityPredicate | "";
}) {
  const relations = predicate ? detail.relations.filter((rel) => rel.predicate === predicate) : detail.relations;
  const contradictions = (id: string) => detail.diagnostics.filter((d) => d.code === CONTRADICTED && d.label === id);
  const [target, setTarget] = useState("");
  // DEF-22: any entity can be the target — searched on the server, not only the page loaded in the list
  const [targetQuery, setTargetQuery] = useState("");
  const [found, setFound] = useState<{ items: EntitySummary[]; total: number; failed: boolean } | null>(null);
  useEffect(() => {
    const q = targetQuery.trim();
    if (!q) {
      setFound(null);
      return undefined;
    }
    let active = true;
    const timer = window.setTimeout(() => {
      api
        .entities({ q, status, predicate: predicate || undefined, limit: PATH_SEARCH_LIMIT })
        .then((result) => active && setFound({ items: result.items, total: result.total, failed: false }))
        .catch(() => active && setFound({ items: [], total: 0, failed: true }));
    }, PATH_SEARCH_DELAY_MS);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [targetQuery, status, predicate]);
  const options = (found ? found.items : candidates).filter((c) => c.id !== detail.id);
  const chosen = options.some((c) => c.id === target) ? target : "";
  const [path, setPath] = useState<EntityPath | null>(null);
  const [pathError, setPathError] = useState<string | null>(null);
  useEffect(() => {
    setPath(null);
    setPathError(null);
  }, [detail.id, predicate]);

  async function findPath() {
    if (!chosen) return;
    try {
      setPathError(null);
      setPath(await api.entityPath(detail.id, chosen, status, predicate || undefined));
    } catch (err) {
      setPathError(err instanceof ApiError ? err.message : "Путь не найден.");
    }
  }

  return (
    <section className="entity-inspector" aria-label={`Сущность ${detail.name}`}>
      <p className={`entity-kind entity-kind--${detail.kind}`}>{detail.kind_label}</p>
      <h2>{detail.name}</h2>
      <p>
        <code className="doc-id">{detail.key}</code> · <span className={`entity-status entity-status--${detail.status}`}>{ENTITY_STATUS_LABEL[detail.status]}</span>
      </p>
      {detail.aliases.length ? <p className="muted">Псевдонимы: {detail.aliases.join(", ")}</p> : null}
      {detail.scope ? <p className="muted">Область: {detail.scope}</p> : null}
      {detail.description ? <p>{detail.description}</p> : null}
      <h3>Связи</h3>
      {relations.length === 0 ? (
        <p className="muted">{predicate ? `Связей «${PREDICATE_LABEL[predicate]}» нет.` : "Подтверждённых связей нет."}</p>
      ) : null}
      <ul className="entity-relations">
        {relations.map((rel) => (
          <li key={rel.id} aria-label={relationName(rel, detail.name)}>
            <p className="entity-relation__head">
              {rel.direction === "in" ? (
                <>
                  <Link to={`/graph/entities?entity=${encodeURIComponent(rel.other.id)}`}>{rel.other.name}</Link> {incoming(rel)}
                </>
              ) : (
                <>
                  {rel.predicate_label} <Link to={`/graph/entities?entity=${encodeURIComponent(rel.other.id)}`}>{rel.other.name}</Link>
                </>
              )}
              {rel.status !== "verified" ? <span className={`entity-status entity-status--${rel.status}`}> {ENTITY_STATUS_LABEL[rel.status]}</span> : null}
            </p>
            {contradictions(rel.id).map((d, i) => (
              <p key={i} className="entity-relation__contradicted" role="note">
                Оспаривается: {d.message}
                {d.document_id ? (
                  <>
                    {" "}
                    <Link to={`/documents/${encodeURIComponent(d.document_id)}`}>{d.document_title ?? d.document_id}</Link>
                  </>
                ) : null}
              </p>
            ))}
            {rel.evidence.map((ev) => (
              <Evidence key={`${ev.document_id}-${ev.field}`} evidence={ev} />
            ))}
          </li>
        ))}
      </ul>
      <h3>Где объявлена</h3>
      <ul className="entity-docs">
        {detail.documents.map((doc) => (
          <li key={doc.id}>
            <Link to={doc.url}>{doc.title}</Link> <code className="doc-id">{doc.id}</code>
          </li>
        ))}
      </ul>
      {detail.diagnostics.length ? (
        <>
          <h3>Замечания</h3>
          <ul aria-label="Замечания" className="entity-remarks">
            {detail.diagnostics.map((d, i) => (
              <li key={i} className={`entity-remark entity-remark--${d.severity}`}>
                {d.severity === "warning" ? "Предупреждение: " : "Ошибка: "}
                {d.message}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      <h3>Путь до другой сущности</h3>
      <label htmlFor="entity-path-q" className="entity-path__label">
        Найти сущность назначения
      </label>
      <input
        id="entity-path-q"
        type="search"
        className="entity-path__search"
        value={targetQuery}
        onChange={(e) => setTargetQuery(e.target.value)}
        placeholder="Название, ключ или псевдоним"
        aria-describedby="entity-path-found"
      />
      <p id="entity-path-found" className="muted entity-path__found" aria-live="polite">
        {found === null
          ? `Без поиска — сущности из списка слева (${options.length}).`
          : found.failed
            ? "Поиск не удался — попробуйте ещё раз."
            : found.total === 0
              ? "Ничего не найдено."
              : found.total > found.items.length
                ? `Показаны первые ${found.items.length} из ${found.total} — уточните запрос.`
                : `Найдено: ${found.total}.`}
      </p>
      <div className="entity-path">
        <label htmlFor="entity-path-target" className="visually-hidden">
          Сущность назначения
        </label>
        <select id="entity-path-target" value={chosen} onChange={(e) => setTarget(e.target.value)}>
          <option value="">Выберите сущность</option>
          {options.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} ({c.kind_label}) · {c.key}
            </option>
          ))}
        </select>
        <Button size="sm" onClick={() => void findPath()} disabled={!chosen}>
          Найти путь
        </Button>
      </div>
      {pathError ? <p role="status">{pathError}</p> : null}
      {path ? (
        path.found ? (
          <ol className="entity-path__steps" aria-label="Путь">
            {path.edges.map((edge) => (
              <li key={edge.id}>
                {path.nodes.find((n) => n.id === edge.source)?.name} — {edge.predicate_label} → {path.nodes.find((n) => n.id === edge.target)?.name}
              </li>
            ))}
          </ol>
        ) : (
          <p role="status">{predicate ? `Пути только по связям «${PREDICATE_LABEL[predicate]}» нет (до 6 шагов).` : "Подтверждённого пути нет (до 6 шагов)."}</p>
        )
      ) : null}
      <p className="muted entity-inspector__generation">
        Поколение {detail.generation} · онтология {detail.ontology_version}
      </p>
    </section>
  );
}

/** Resolved ends of hypotheses that touch the neighbourhood but lie outside it (sorted, unique). */
function endsOutside(nodes: GraphNode[], hypotheses: RelationCandidate[]): string[] {
  const shown = new Set(nodes.map((n) => n.id));
  const ids = new Set<string>();
  for (const h of hypotheses) {
    const ends = [h.subject.entity_id, h.object.entity_id];
    if (!ends.some((id) => id && shown.has(id))) continue;
    for (const id of ends) if (id && !shown.has(id)) ids.add(id);
  }
  return [...ids].sort();
}

/**
 * Hypotheses that touch the shown neighbourhood: edges of origin `ai_suggestion` with ids `hyp:<candidate>` — drawn,
 * described and voiced as hypotheses (`describeEntityEdge` / `describeEntityNode`), never like a declared relation.
 * The other end is a node of the neighbourhood, a permitted entity outside it (`outside`, DEF-20) or a name the graph
 * does not know yet (`hyp:<key>`). An end the reader may not see (left out of the batch answer) is drawn as an unnamed
 * «скрытая сущность» whose node id is not the entity's; such hypotheses are counted (`hidden`).
 */
function overlayHypotheses(
  nodes: GraphNode[],
  edges: GraphEdge[],
  hypotheses: RelationCandidate[],
  outside: ReadonlyMap<string, EntitySummary | null>,
): { nodes: GraphNode[]; edges: GraphEdge[]; hidden: number } {
  if (!hypotheses.length) return { nodes, edges, hidden: 0 };
  const shown = new Set(nodes.map((n) => n.id));
  const ids = new Set(shown);
  const extraNodes: GraphNode[] = [];
  const extraEdges: GraphEdge[] = [];
  let hidden = 0;
  /** The node of an end: an id with the node to add (if new), or null while it is being read. */
  const endOf = (h: RelationCandidate, side: "subject" | "object"): { id: string; node: GraphNode | null; hidden: boolean } | null => {
    const ep = h[side];
    if (ep.entity_id) {
      if (shown.has(ep.entity_id)) return { id: ep.entity_id, node: null, hidden: false };
      const other = outside.get(ep.entity_id);
      if (other === undefined) return null;
      if (other) return { id: other.id, node: entityNode(other), hidden: false };
      const id = `${HIDDEN_END_PREFIX}${h.id}:${side}`;
      const kind = ep.kind ?? "dataset";
      return {
        id,
        node: entityNode({ id, kind, kind_label: "", key: "", name: HIDDEN_ENTITY_LABEL, aliases: [], status: "declared", degree: 0, sources: 0, synthetic: true, scope: null }),
        hidden: true,
      };
    }
    const id = `${HYPOTHESIS_PREFIX}${ep.proposed_key ?? ep.label}`;
    const node = entityNode({ id, kind: ep.kind ?? "dataset", kind_label: "", key: ep.proposed_key ?? ep.label, name: ep.label, aliases: [], status: "declared", degree: 0, sources: 0, synthetic: true, scope: null });
    return { id, node, hidden: false };
  };
  for (const h of hypotheses) {
    const touches = (h.subject.entity_id && shown.has(h.subject.entity_id)) || (h.object.entity_id && shown.has(h.object.entity_id));
    if (!touches) continue;
    const source = endOf(h, "subject");
    const target = endOf(h, "object");
    if (!source || !target) continue;
    if (source.hidden || target.hidden) hidden += 1;
    for (const end of [source, target]) {
      if (end.node && !ids.has(end.id)) {
        ids.add(end.id);
        extraNodes.push(end.node);
      }
    }
    extraEdges.push({
      id: `${HYPOTHESIS_PREFIX}${h.id}`,
      source: source.id,
      target: target.id,
      type: h.predicate,
      origin: "ai_suggestion",
      verified: false,
      declared_in: h.source_doc_id,
      field: null,
      path: null,
      revision: h.source_revision,
      status: "active",
      expires_at: null,
      feedback: null,
      provenance: [`гипотеза: ${h.source_doc_id}`],
    });
  }
  return { nodes: [...nodes, ...extraNodes], edges: [...edges, ...extraEdges], hidden };
}
