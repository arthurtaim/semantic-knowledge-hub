import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type {
  EntityDetail,
  EntityEvidence,
  EntityKind,
  EntityPath,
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
  HYPOTHESIS_PREFIX,
  describeEntityEdge,
  describeEntityNode,
  entityEdge,
  entityNode,
  shortRevision,
  type EntityEdgeState,
} from "../lib/entityGraph";
import { layoutGraph } from "../lib/graph";
import { useNodePositions } from "../lib/graphPositions";
import { pluralRu } from "../lib/labels";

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
      .entities({ kind: kind || undefined, q: q || undefined, status, limit: 50 })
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
  }, [kind, q, status]);

  async function loadMore() {
    if (!cursor) return;
    try {
      const page = await api.entities({ kind: kind || undefined, q: q || undefined, status, limit: 50, cursor });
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
    Promise.all([api.entity(selected, status), api.entityNeighbours(selected, { depth, status, limit: 100 })])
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
  }, [selected, status, depth]);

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
  const verifiedNodes = useMemo(() => (near ? near.nodes.map(entityNode) : []), [near]);
  const verifiedEdges = useMemo(() => (near ? near.edges.map(entityEdge) : []), [near]);
  const { nodes, edges } = useMemo(() => overlayHypotheses(verifiedNodes, verifiedEdges, hypotheses), [verifiedNodes, verifiedEdges, hypotheses]);
  // verified / declared / deprecated / hypothesis: each drawn, described and voiced in its own way (DEF-21)
  const edgeStates = useMemo(() => new Map((near?.edges ?? []).map((e) => [e.id, e.status])), [near]);
  const describeEdge = useCallback((edge: GraphEdge) => describeEntityEdge(edge, edgeStates), [edgeStates]);
  const shownStates = useMemo(() => {
    const states = new Set<EntityEdgeState>(["verified"]);
    if (all) ["declared", "deprecated"].forEach((state) => states.add(state as EntityEdgeState));
    if (overlay) states.add("hypothesis");
    return states;
  }, [all, overlay]);
  const layout = useMemo(() => layoutGraph(nodes, edges, near?.focus ?? null), [nodes, edges, near]);
  const positions = useNodePositions(`entities|${selected ?? ""}|${depth}|${all ? "all" : "verified"}`, `entities|${selected ?? ""}`);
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
            <label className="entity-graph__toggle">
              <input type="checkbox" checked={all} onChange={(e) => update({ status: e.target.checked ? "all" : null })} /> Показать
              неутверждённые и устаревшие
            </label>
            <label className="entity-graph__toggle">
              <input type="checkbox" checked={overlay} onChange={(e) => setOverlay(e.target.checked)} /> Показать гипотезы (не
              подтверждено)
            </label>
          </form>
          <p className="muted entity-graph__scope">
            {all
              ? "Показаны все объявленные сущности: неутверждённые и устаревшие отмечены."
              : "Показаны только подтверждённые сущности и связи из утверждённых документов."}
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
        {detail ? <EntityInspector detail={detail} candidates={items} status={status} /> : null}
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

function Evidence({ evidence }: { evidence: EntityEvidence }) {
  return (
    <div className="entity-evidence">
      {evidence.excerpt ? <blockquote className="entity-evidence__quote">{evidence.excerpt}</blockquote> : <p className="muted">Объявлено в поле {evidence.field} (без цитаты).</p>}
      <p className="entity-evidence__source">
        <Link to={evidence.url}>{evidence.document_title}</Link> · ревизия {shortRevision(evidence.revision)}
        {evidence.section ? ` · раздел «${evidence.section}»` : ""}
        {evidence.status !== "approved" ? ` · документ: ${evidence.status}` : ""}
      </p>
    </div>
  );
}

function relationName(rel: EntityRelationView, self: string): string {
  return rel.direction === "out" ? `${rel.predicate_label} ${rel.other.name}` : `${rel.other.name} ${rel.predicate_label} ${self}`;
}

function EntityInspector({ detail, candidates, status }: { detail: EntityDetail; candidates: EntitySummary[]; status: string | undefined }) {
  const [target, setTarget] = useState("");
  const [path, setPath] = useState<EntityPath | null>(null);
  const [pathError, setPathError] = useState<string | null>(null);
  useEffect(() => {
    setPath(null);
    setPathError(null);
  }, [detail.id]);

  async function findPath() {
    if (!target) return;
    try {
      setPathError(null);
      setPath(await api.entityPath(detail.id, target, status));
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
      {detail.relations.length === 0 ? <p className="muted">Подтверждённых связей нет.</p> : null}
      <ul className="entity-relations">
        {detail.relations.map((rel) => (
          <li key={rel.id} aria-label={relationName(rel, detail.name)}>
            <p className="entity-relation__head">
              {rel.direction === "in" ? (
                <>
                  <Link to={`/graph/entities?entity=${encodeURIComponent(rel.other.id)}`}>{rel.other.name}</Link> {rel.predicate_label} эту сущность
                </>
              ) : (
                <>
                  {rel.predicate_label} <Link to={`/graph/entities?entity=${encodeURIComponent(rel.other.id)}`}>{rel.other.name}</Link>
                </>
              )}
              {rel.status !== "verified" ? <span className={`entity-status entity-status--${rel.status}`}> {ENTITY_STATUS_LABEL[rel.status]}</span> : null}
            </p>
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
          <ul>
            {detail.diagnostics.map((d, i) => (
              <li key={i}>{d.message}</li>
            ))}
          </ul>
        </>
      ) : null}
      <h3>Путь до другой сущности</h3>
      <div className="entity-path">
        <label htmlFor="entity-path-target" className="visually-hidden">
          Сущность назначения
        </label>
        <select id="entity-path-target" value={target} onChange={(e) => setTarget(e.target.value)}>
          <option value="">Выберите сущность</option>
          {candidates
            .filter((c) => c.id !== detail.id)
            .map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.kind_label})
              </option>
            ))}
        </select>
        <Button size="sm" onClick={() => void findPath()} disabled={!target}>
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
          <p role="status">Подтверждённого пути нет (до 6 шагов).</p>
        )
      ) : null}
      <p className="muted entity-inspector__generation">
        Поколение {detail.generation} · онтология {detail.ontology_version}
      </p>
    </section>
  );
}

/**
 * Hypotheses that touch the shown neighbourhood: edges of origin `ai_suggestion` with ids `hyp:<candidate>` — drawn,
 * described and voiced as hypotheses (`describeEntityEdge` / `describeEntityNode`), never like a declared relation.
 */
function overlayHypotheses(nodes: GraphNode[], edges: GraphEdge[], hypotheses: RelationCandidate[]): { nodes: GraphNode[]; edges: GraphEdge[] } {
  if (!hypotheses.length) return { nodes, edges };
  const ids = new Set(nodes.map((n) => n.id));
  const extraNodes: GraphNode[] = [];
  const extraEdges: GraphEdge[] = [];
  const nodeFor = (ep: RelationCandidate["subject"]): string => {
    if (ep.entity_id) return ep.entity_id;
    const id = `${HYPOTHESIS_PREFIX}${ep.proposed_key ?? ep.label}`;
    if (!ids.has(id)) {
      ids.add(id);
      extraNodes.push({
        ...entityNode({ id, kind: ep.kind ?? "dataset", kind_label: "", key: ep.proposed_key ?? ep.label, name: ep.label, aliases: [], status: "declared", degree: 0, sources: 0, synthetic: true, scope: null }),
      });
    }
    return id;
  };
  for (const h of hypotheses) {
    const touches = (h.subject.entity_id && ids.has(h.subject.entity_id)) || (h.object.entity_id && ids.has(h.object.entity_id));
    if (!touches) continue;
    const source = nodeFor(h.subject);
    const target = nodeFor(h.object);
    if (!ids.has(source) || !ids.has(target)) continue;
    extraEdges.push({
      id: `${HYPOTHESIS_PREFIX}${h.id}`,
      source,
      target,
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
  return { nodes: [...nodes, ...extraNodes], edges: [...edges, ...extraEdges] };
}
