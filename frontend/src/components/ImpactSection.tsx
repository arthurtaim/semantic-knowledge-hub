import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { ImpactAffectedItem, ImpactChange, ImpactPreview } from "../api/types";
import { describeChange, entityKind, entityStatus, evidenceText, IMPACT_COPY, IMPACT_LABEL, IMPACT_READ_ONLY, impactSummary } from "../lib/impact";
import { shortRevision, STATUS_LABEL } from "../lib/labels";
import { ErrorState, Loading, Notice } from "./Feedback";
import { Button } from "./ui/Button";

const STALE_TEXT =
  "Документ изменился после создания предложения: влияние для прежней ревизии не показывается. Создайте новое предложение на текущей ревизии.";

function ChangeRow({ change }: { change: ImpactChange }) {
  const { title } = describeChange(change);
  return (
    <li className="impact-change">
      <p className="impact-change__title">{title}</p>
      {change.kind === "text_change" ? (
        <dl className="impact-change__text">
          {change.before ? (
            <div>
              <dt>Было</dt>
              <dd>{change.before}</dd>
            </div>
          ) : null}
          {change.after ? (
            <div>
              <dt>Стало</dt>
              <dd>{change.after}</dd>
            </div>
          ) : null}
        </dl>
      ) : null}
    </li>
  );
}

function ItemRow({ item }: { item: ImpactAffectedItem }) {
  const status =
    item.kind === "document"
      ? (STATUS_LABEL[item.status as keyof typeof STATUS_LABEL] ?? item.status)
      : `сущность · ${entityKind(item.type)} · ${entityStatus(item.status)}`;
  return (
    <li className={`impact-item impact-item--${item.label}`}>
      <div className="impact-item__head">
        <span className={`impact-label impact-label--${item.label}`}>{IMPACT_LABEL[item.label]}</span>
        <Link to={item.app_path} className="text-link impact-item__title">
          <code className="doc-id">{item.id}</code> {item.title}
        </Link>
        <span className="muted impact-item__meta">
          {status}
          {item.revision ? ` · текущая ревизия ${shortRevision(item.revision)}` : ""}
          {item.depth === 2 && item.via ? ` · через ${item.via}` : ""}
        </span>
      </div>
      <p className="impact-item__why">
        <span className="impact-item__why-term">Почему показано: </span>
        {item.why}
      </p>
      {item.quotes.length > 0 ? (
        <ul className="impact-item__quotes" aria-label="Цитаты">
          {item.quotes.map((q) => (
            <li key={`${q.section ?? ""}-${q.text}`}>
              <blockquote>{q.text}</blockquote>
              {q.section ? <span className="muted"> — раздел «{q.section}»</span> : null}
            </li>
          ))}
        </ul>
      ) : null}
      <details className="impact-item__evidence">
        <summary>Доказательства ({item.evidence.length})</summary>
        <ul>
          {item.evidence.map((e) => (
            <li key={`${e.kind}-${e.field}-${e.line ?? ""}-${e.source_document_id}`}>
              <span>{evidenceText(e)}</span>
              {e.excerpt ? <q className="impact-item__excerpt">{e.excerpt}</q> : null}
            </li>
          ))}
        </ul>
      </details>
    </li>
  );
}

function Result({ preview }: { preview: ImpactPreview }) {
  const textual = preview.changes;
  const attention = preview.potentially_affected;
  return (
    <div className="impact__result">
      <p className="impact__summary">
        <strong>{impactSummary(preview.summary)}</strong>
      </p>
      <p className="muted">{IMPACT_COPY}</p>
      {preview.warnings.length > 0 ? (
        <Notice tone={preview.source_stale || preview.truncated ? "warning" : "info"}>
          <ul className="impact__warnings">
            {preview.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Notice>
      ) : null}

      <section className="impact__group" aria-labelledby="impact-changes-title">
        <h3 id="impact-changes-title">Связи изменены</h3>
        {textual.length === 0 ? (
          <p className="muted">Текст, ссылки и поля не меняются.</p>
        ) : (
          <ul className="impact__changes">
            {textual.map((c, index) => (
              <ChangeRow key={`${c.kind}-${index}`} change={c} />
            ))}
          </ul>
        )}
      </section>

      <section className="impact__group" aria-labelledby="impact-attention-title">
        <h3 id="impact-attention-title">Связано, требует внимания</h3>
        {attention.length === 0 ? (
          <p className="muted">Видимых вам документов и сущностей, связанных с этим документом, нет.</p>
        ) : (
          <ul className="impact__items">
            {attention.map((item) => (
              <ItemRow key={`${item.kind}-${item.id}`} item={item} />
            ))}
          </ul>
        )}
      </section>

      <section className="impact__group" aria-labelledby="impact-tasks-title">
        <h3 id="impact-tasks-title">Задачи</h3>
        {preview.tasks_state === "disabled" ? (
          <p className="muted">Задачи на этом стенде выключены.</p>
        ) : preview.tasks_state === "not_permitted" ? (
          <p className="muted">Просмотр задач вам недоступен.</p>
        ) : preview.tasks_state === "unavailable" ? (
          <p className="muted">Связанные задачи сейчас недоступны.</p>
        ) : preview.visible_task_links.length === 0 ? (
          <p className="muted">Связанных задач в доступных вам проектах нет.</p>
        ) : (
          <ul className="impact__tasks">
            {preview.visible_task_links.map((t) => (
              <li key={t.link_id}>
                <Link to={t.app_path} className="text-link">
                  {t.task_key} — {t.title}
                </Link>{" "}
                <span className="muted">· {t.project_title}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="muted impact__footer">
        {IMPACT_READ_ONLY} Отпечаток <code className="doc-id">{preview.snapshot_fingerprint.slice(0, 12)}</code>, поколение{" "}
        {preview.generation}.
      </p>
    </div>
  );
}

/**
 * «Влияние изменений» of a change proposal (M12-G2): computed only when the person asks, read-only; the second hop is
 * opt-in. A proposal whose document moved past its base gets no stale preview.
 */
export function ImpactSection({ draftId }: { draftId: string }) {
  const [deep, setDeep] = useState(false);
  const [loading, setLoading] = useState(false);
  const [preview, setPreview] = useState<ImpactPreview | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  /** A result of the other depth is not this depth's: it is dropped, the person asks again. */
  function changeDepth(next: boolean) {
    setDeep(next);
    setPreview(null);
    setError(null);
  }

  async function load() {
    setLoading(true);
    setError(null);
    try {
      setPreview(await api.draftImpact(draftId, deep ? 2 : 1));
    } catch (err) {
      setPreview(null);
      setError(err instanceof ApiError ? err : new ApiError(0, "network_error", String(err), null));
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="proposal__impact impact" aria-labelledby="impact-title">
      <h2 id="impact-title">Влияние изменений</h2>
      <p className="muted">
        Какие видимые вам документы, сущности и задачи связаны с изменяемым документом — и почему. Только явные связи;
        ничего не меняется.
      </p>
      <div className="button-row impact__controls">
        <Button variant={preview ? "secondary" : "primary"} onClick={() => void load()} disabled={loading}>
          {preview ? "Обновить" : "Посмотреть влияние"}
        </Button>
        <label className="impact__depth">
          <input type="checkbox" checked={deep} onChange={(event) => changeDepth(event.target.checked)} disabled={loading} /> Показать и
          вторые связи (глубина 2)
        </label>
      </div>
      <div aria-live="polite">
        {loading ? <Loading label="Считаем влияние…" /> : null}
        {error && !loading ? (
          error.code === "impact_stale_revision" ? (
            <Notice tone="warning">{STALE_TEXT}</Notice>
          ) : (
            <ErrorState error={error} onRetry={() => void load()} title="Влияние не посчитано" />
          )
        ) : null}
        {preview && !loading ? <Result preview={preview} /> : null}
      </div>
    </section>
  );
}
