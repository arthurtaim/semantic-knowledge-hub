import { useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { GraphEdge, OnboardingBatchRelation, OnboardingPreviewGraph, OnboardingQuoteRef, OnboardingSemanticView } from "../../api/types";
import { ENTITY_LABELS } from "../../lib/entityGraph";
import { graphLabels, layoutGraph } from "../../lib/graph";
import { useNodePositions } from "../../lib/graphPositions";
import { TYPE_LABEL } from "../../lib/labels";
import { EmptyState, ErrorState, Loading, Notice } from "../Feedback";
import { GraphCanvas } from "../GraphCanvas";
import { Button } from "../ui/Button";
import { SegmentedControl } from "../ui/SegmentedControl";
import {
  CONFLICT_KIND_LABEL,
  CONFLICT_ORIGIN_LABEL,
  DOC_RELATION_ORIGIN_LABEL,
  ENTITY_STATUS_LABEL,
  MERGE_BASIS_LABEL,
  MERGE_DECISION_LABEL,
  MERGE_VERDICT_LABEL,
  POLARITY_BADGE,
  RESOLVE_LABEL,
  STATE_BADGE,
  TAG_KIND_LABEL,
  VERDICT_BADGE,
} from "./semanticLabels";

/*
 * Semantic import: the batch as a whole — its summary, the entity candidates with their quotes, merge suggestions the
 * person decides («Это одна сущность» / «Разные»), relations with their polarity, state, conflicts and the batch
 * review's verdict, links between documents and the conflicts list; and the PRELIMINARY graph (never stored). Every
 * item is a hypothesis from the text: it reaches the knowledge base only through a reviewed draft.
 */

const DOC_TYPE_LABEL = TYPE_LABEL as Record<string, string>;

/** Badges of a relation hypothesis: a denial, a planned or past state, the batch review's verdict. */
export function RelationBadges({ polarity, state, verdict, model }: { polarity?: string | null; state?: string | null; verdict?: string | null; model?: boolean }) {
  const badges: { key: string; text: string; tone: string }[] = [];
  if (model) badges.push({ key: "model", text: "модель", tone: "model" });
  if (polarity && POLARITY_BADGE[polarity]) badges.push({ key: "polarity", text: POLARITY_BADGE[polarity], tone: "danger" });
  if (state && STATE_BADGE[state]) badges.push({ key: "state", text: STATE_BADGE[state], tone: "warning" });
  if (verdict && VERDICT_BADGE[verdict]) badges.push({ key: "verdict", text: VERDICT_BADGE[verdict], tone: verdict === "confirm" ? "ok" : "warning" });
  if (badges.length === 0) return null;
  return (
    <span className="onb-badges">
      {badges.map((b) => (
        <span key={b.key} className={`onb-badge onb-badge--${b.tone}`}>
          {b.text}
        </span>
      ))}
    </span>
  );
}

function Quotes({ quotes, onOpen }: { quotes: OnboardingQuoteRef[]; onOpen?: (itemId: string) => void }) {
  if (quotes.length === 0) return null;
  return (
    <ul className="onb-quotes">
      {quotes.map((q, n) => (
        <li key={`${q.item_id}-${n}`}>
          {onOpen ? (
            <button type="button" className="link-button onb-quote__file" title={q.path} onClick={() => onOpen(q.item_id)}>
              {q.path}
            </button>
          ) : (
            <span className="onb-quote__file" title={q.path}>
              {q.path}
            </span>
          )}
          {q.quote ? <span className="onb-evidence"> «{q.quote}»</span> : null}
        </li>
      ))}
    </ul>
  );
}

export function SemanticSummaryView({ view }: { view: OnboardingSemanticView }) {
  const s = view.summary;
  const types = Object.entries(s.types).sort((a, b) => b[1] - a[1]);
  return (
    <section className="onb-semsum" aria-label="Смысловая сводка пакета">
      <p>
        Документов <strong>{s.documents}</strong> · разобрано {s.parsed} · дубликатов {s.duplicates} · ошибок {s.errors} · AI-анализ: готово{" "}
        {s.ai_done}, ожидают {s.ai_pending}, с ошибкой {s.ai_failed}
      </p>
      <p>
        Групп тегов {s.tags} · сущностей {s.entities} · связей сущностей {s.relations} · связей документов {s.doc_relations} ·{" "}
        <span className={s.disputed ? "onb-disputed" : undefined}>спорных {s.disputed}</span>
      </p>
      {types.length ? (
        <p className="muted">
          Типы: {types.map(([type, count]) => `${DOC_TYPE_LABEL[type] ?? type} — ${count}`).join(", ")}
        </p>
      ) : null}
    </section>
  );
}

function relationText(rel: OnboardingBatchRelation): string {
  return `${rel.subject.label} ${rel.predicate_label} ${rel.object.label}`;
}

interface EntitiesProps {
  batchId: string;
  view: OnboardingSemanticView;
  locked: boolean;
  /** The merge decision changed the batch: the page reloads the view (and the batch). */
  onChanged: (next: OnboardingSemanticView | null) => void;
  onOpenItem: (itemId: string) => void;
  nameOf: (itemId: string) => string;
}

export function SemanticEntitiesView({ batchId, view, locked, onChanged, onOpenItem, nameOf }: EntitiesProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function decide(mergeId: string, decision: "pending" | "accepted" | "rejected") {
    if (busy) return;
    setBusy(mergeId);
    setMessage(null);
    try {
      const next = await api.onboardingMerge(batchId, mergeId, decision, view.revision);
      setMessage(decision === "accepted" ? "Сущности объединены в этом пакете." : decision === "rejected" ? "Отмечено: это разные сущности." : "Решение снято.");
      onChanged(next);
    } catch (err) {
      setMessage(
        err instanceof ApiError && err.status === 409
          ? "Пакет уже изменился (другая вкладка или анализ): вид обновлён — решите ещё раз."
          : err instanceof ApiError
            ? err.message
            : "Нет связи с сервером.",
      );
      onChanged(null);
    } finally {
      setBusy(null);
    }
  }

  if (view.summary.ai_done === 0 && view.entities.length === 0 && view.relations.length === 0)
    return (
      <EmptyState title="Смысловой анализ ещё не сделан">
        <p className="muted">Сущности, связи и спорные места появятся после AI-анализа файлов. Базовый анализ (по правилам) их не находит.</p>
      </EmptyState>
    );

  return (
    <div className="onb-semantic">
      {message ? (
        <p className="onb-message" role="status">
          {message}
        </p>
      ) : null}

      {view.conflicts.length ? (
        <section aria-labelledby="onb-sem-conflicts">
          <h3 id="onb-sem-conflicts" className="onb-inspector__sub">
            Спорные места ({view.conflicts.length})
          </h3>
          <ul className="onb-semlist" aria-label="Спорные места">
            {view.conflicts.map((c, n) => (
              <li key={`${c.kind}-${n}`} className="onb-conflict">
                <strong>{CONFLICT_KIND_LABEL[c.kind] ?? c.kind}</strong> ({CONFLICT_ORIGIN_LABEL[c.origin] ?? c.origin}): {c.message}
                {c.quotes.length ? (
                  <Quotes quotes={c.quotes} onOpen={onOpenItem} />
                ) : c.item_ids.length ? (
                  <span className="muted"> Файлы: {c.item_ids.map(nameOf).join(", ")}</span>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {view.merges.length ? (
        <section aria-labelledby="onb-sem-merges">
          <h3 id="onb-sem-merges" className="onb-inspector__sub">
            Возможно, одна сущность ({view.merges.length})
          </h3>
          <ul className="onb-semlist" aria-label="Предложения объединить сущности">
            {view.merges.map((m) => (
              <li key={m.merge_id} className="onb-merge">
                <div>
                  <strong>{m.names.map((name) => `«${name}»`).join(" и ")}</strong> — {MERGE_BASIS_LABEL[m.basis] ?? m.basis}
                </div>
                <Quotes quotes={m.evidence} onOpen={onOpenItem} />
                {m.model_verdict ? (
                  <p className="muted onb-merge__verdict">
                    {MERGE_VERDICT_LABEL[m.model_verdict] ?? m.model_verdict}
                    {m.model_reason ? `: ${m.model_reason}` : ""}
                  </p>
                ) : null}
                <div className="onb-merge__actions">
                  <span className="muted">{MERGE_DECISION_LABEL[m.decision]}</span>
                  {!locked && m.decision !== "accepted" ? (
                    <Button size="sm" aria-disabled={busy !== null || undefined} onClick={() => void decide(m.merge_id, "accepted")}>
                      Это одна сущность
                    </Button>
                  ) : null}
                  {!locked && m.decision !== "rejected" ? (
                    <Button size="sm" aria-disabled={busy !== null || undefined} onClick={() => void decide(m.merge_id, "rejected")}>
                      Разные
                    </Button>
                  ) : null}
                  {!locked && m.decision !== "pending" ? (
                    <Button size="sm" variant="quiet" aria-disabled={busy !== null || undefined} onClick={() => void decide(m.merge_id, "pending")}>
                      Снять решение
                    </Button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section aria-labelledby="onb-sem-entities">
        <h3 id="onb-sem-entities" className="onb-inspector__sub">
          Сущности ({view.entities.length})
        </h3>
        {view.entities.length === 0 ? (
          <p className="muted">Сущностей не найдено.</p>
        ) : (
          <div className="onb-table-wrap onb-semtable-wrap">
            <table className="onb-table onb-semtable">
              <caption className="visually-hidden">Сущности пакета</caption>
              <thead>
                <tr>
                  <th scope="col">Сущность</th>
                  <th scope="col">Вид</th>
                  <th scope="col">Состояние</th>
                  <th scope="col">Документы и цитаты</th>
                </tr>
              </thead>
              <tbody>
                {view.entities.map((e) => (
                  <tr key={e.entity_id}>
                    <td className="onb-col-name">
                      <strong>{e.name}</strong>
                      {e.aliases.length ? <span className="muted onb-aliases">также: {e.aliases.join(", ")}</span> : null}
                    </td>
                    <td>{e.kind_label}</td>
                    <td>
                      {ENTITY_STATUS_LABEL[e.status] ?? e.status}
                      {e.existing_id ? <span className="muted onb-aliases">{e.existing_id}</span> : null}
                    </td>
                    <td>
                      <Quotes quotes={e.documents} onOpen={onOpenItem} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-labelledby="onb-sem-relations">
        <h3 id="onb-sem-relations" className="onb-inspector__sub">
          Связи сущностей ({view.relations.length})
        </h3>
        {view.relations.length === 0 ? (
          <p className="muted">Связей между сущностями не найдено.</p>
        ) : (
          <ul className="onb-semlist" aria-label="Связи сущностей">
            {view.relations.map((rel) => (
              <li key={`${rel.item_id}-${rel.relation_id}`}>
                <div>
                  <strong>{relationText(rel)}</strong>{" "}
                  <RelationBadges polarity={rel.polarity} state={rel.state} verdict={rel.review_verdict} model={rel.method === "model"} />
                </div>
                <Quotes quotes={[{ item_id: rel.item_id, path: rel.path, quote: rel.excerpt }]} onOpen={onOpenItem} />
                {rel.conflicts.map((c, i) => (
                  <span key={`${c.path}-${i}`} className="candidate__conflict onb-semconflict">
                    Противоречит: {c.path} — «{c.excerpt}»
                  </span>
                ))}
                {!rel.selectable && rel.unresolved_reason ? <span className="muted onb-unresolved">Нельзя принять: {rel.unresolved_reason}</span> : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="onb-sem-docrel">
        <h3 id="onb-sem-docrel" className="onb-inspector__sub">
          Связи документов ({view.doc_relations.length})
        </h3>
        {view.doc_relations.length === 0 ? (
          <p className="muted">Связей между документами не найдено.</p>
        ) : (
          <ul className="onb-semlist" aria-label="Связи документов">
            {view.doc_relations.map((rel) => (
              <li key={`${rel.item_id}-${rel.rel_id}`}>
                <div>
                  <button type="button" className="link-button onb-quote__file" title={rel.path} onClick={() => onOpenItem(rel.item_id)}>
                    {rel.path}
                  </button>{" "}
                  {rel.predicate_label} <strong>{rel.target_path ?? rel.target_document_id ?? rel.target_label}</strong>{" "}
                  <span className="muted">
                    ({RESOLVE_LABEL[rel.resolve_state] ?? rel.resolve_state}, {DOC_RELATION_ORIGIN_LABEL[rel.origin] ?? rel.origin})
                  </span>{" "}
                  <RelationBadges polarity={rel.polarity} state={rel.state} />
                </div>
                {rel.excerpt ? <span className="onb-evidence">«{rel.excerpt}»</span> : null}
                {rel.reason ? <span className="muted onb-unresolved">{rel.reason}</span> : null}
                {!rel.selectable && rel.unresolved_reason ? <span className="muted onb-unresolved">Нельзя принять: {rel.unresolved_reason}</span> : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      {view.tags.length ? (
        <section aria-labelledby="onb-sem-tags">
          <h3 id="onb-sem-tags" className="onb-inspector__sub">
            Группы тегов ({view.tags.length})
          </h3>
          <ul className="onb-tags" aria-label="Группы тегов">
            {view.tags.map((t) => (
              <li key={t.tag} className="onb-tag" title={t.variants.length ? `Варианты: ${t.variants.join(", ")}` : undefined}>
                {t.tag} <span className="muted">· {TAG_KIND_LABEL[t.kind] ?? t.kind} · {t.count}</span>
                {t.existing ? <span className="muted"> · есть в базе</span> : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

const DOC_LABELS = graphLabels(null);

/** Hypothesis edges of the preliminary graph: dashed, said to be unconfirmed. */
const describePreviewEdge = (edge: GraphEdge) => ({ modifier: "hypothesis", text: edge.path ? `гипотеза из ${edge.path}` : "гипотеза из текста" });

export function PreviewGraphView({ batchId, version }: { batchId: string; version: number }) {
  const [layer, setLayer] = useState<"entities" | "documents">("entities");
  const [graph, setGraph] = useState<OnboardingPreviewGraph | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    setGraph(null);
    setError(null);
    setSelected(null);
    api
      .onboardingGraph(batchId, layer)
      .then((g) => alive && setGraph(g))
      .catch((err: unknown) => alive && setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null)));
    return () => {
      alive = false;
    };
  }, [batchId, layer, version, reload]);

  const nodes = useMemo(() => graph?.nodes ?? [], [graph]);
  const edges = useMemo(() => graph?.edges ?? [], [graph]);
  const layout = useMemo(() => layoutGraph(nodes, edges, null), [nodes, edges]);
  const positions = useNodePositions(`onboarding|${batchId}|${layer}`, `onboarding|${batchId}`);

  return (
    <section className="onb-graph" aria-label="Предварительный граф пакета">
      <div className="onb-graph__bar">
        <SegmentedControl
          label="Слой графа"
          options={[
            { value: "entities", label: "Сущности" },
            { value: "documents", label: "Документы" },
          ]}
          value={layer}
          onChange={setLayer}
        />
      </div>
      {graph ? <Notice tone="info">{graph.note}</Notice> : null}
      {error ? <ErrorState error={error} title="Граф не построен" onRetry={() => setReload((n) => n + 1)} /> : null}
      {!graph && !error ? <Loading label="Строю предварительный граф…" /> : null}
      {graph && graph.nodes.length === 0 ? (
        <EmptyState title="Граф пуст">
          <p className="muted">{layer === "entities" ? "Сущностей и связей пока нет: запустите AI-анализ." : "Связей между документами пакета не найдено."}</p>
        </EmptyState>
      ) : null}
      {graph && graph.nodes.length > 0 ? (
        <div className="onb-graph__canvas">
          <GraphCanvas
            nodes={nodes}
            edges={edges}
            layout={layout}
            overrides={positions.overrides}
            onMoveNode={positions.move}
            onResetLayout={positions.reset}
            center={null}
            selectedId={selected}
            matches={new Set()}
            labels={layer === "entities" ? ENTITY_LABELS : DOC_LABELS}
            onSelect={setSelected}
            focusRequest={null}
            describeEdge={describePreviewEdge}
            overview={nodes.length > 40}
          />
        </div>
      ) : null}
    </section>
  );
}
