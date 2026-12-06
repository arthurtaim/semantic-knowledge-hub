import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { DecisionEvent, DecisionEventLink, DecisionHistory } from "../api/types";
import { formatDateTime, shortRevision, STATUS_LABEL } from "../lib/labels";
import { ErrorState, Loading, Notice } from "./Feedback";

/*
 * M12-G5 «История решений» (docs/DECISION_HISTORY.md): read-only, from the reader's snapshot. The server decides what
 * is evidence (the strict MR match, a declared `relations: supersedes`, a declared link to a decision); this section
 * only says it — and says «неизвестно» / «не удалось подтвердить» instead of filling a gap.
 */

const VIA_TEXT = { inline: "WikiLink", related_ids: "related_ids", typed: "типизированная связь" } as const;

function viaText(link: DecisionEventLink): string {
  return link.via
    .map((via) => {
      if (via === "inline" && link.lines.length > 0) return `WikiLink (строка ${link.lines.join(", ")})`;
      if (via === "typed") return `${VIA_TEXT.typed} «${link.relation}»`;
      return VIA_TEXT[via];
    })
    .join(", ");
}

function linkSentence(event: DecisionEvent, link: DecisionEventLink): string {
  const adr = event.document.type === "decision";
  if (link.relation === "supersedes") {
    return link.direction === "outgoing"
      ? "Этот документ объявляет замену: relations: supersedes"
      : `${event.document.id} объявляет замену этого документа: relations: supersedes`;
  }
  const who = adr ? "ADR" : "Документ";
  return link.direction === "incoming"
    ? `${who} ссылается на этот документ: ${viaText(link)}`
    : `Этот документ ссылается на ${adr ? "ADR" : "документ"}: ${viaText(link)}`;
}

function EventRow({ event }: { event: DecisionEvent }) {
  const d = event.document;
  const excerpts = event.links.flatMap((link) => link.excerpts);
  return (
    <li className="decision-event">
      <div className="decision-event__head">
        <Link to={d.app_path} className="text-link">
          <code className="doc-id">{d.id}</code> {d.title}
        </Link>
        <span className="muted">
          {" "}
          · {STATUS_LABEL[d.status] ?? d.status} · ревизия {shortRevision(d.revision)}
        </span>
        {event.evidence_eligible ? null : <span className="decision-event__unapproved">Не утверждено — не подтверждение</span>}
      </div>
      {event.evidence_eligible ? null : <p className="muted">{event.why}</p>}
      <ul className="decision-event__links">
        {event.links.map((link) => (
          <li key={`${link.direction}-${link.relation}`}>{linkSentence(event, link)}</li>
        ))}
      </ul>
      {excerpts.length > 0 ? (
        <ul className="decision-event__quotes" aria-label="Цитаты">
          {excerpts.map((text) => (
            <li key={text}>
              <q>{text}</q>
            </li>
          ))}
        </ul>
      ) : null}
      {event.kind === "related_decision" ? (
        <p className="muted decision-event__mr">
          {d.stale ? (
            "Индекс ADR устарел: MR его текущей ревизии не показывается."
          ) : event.merge_request_url ? (
            <a href={event.merge_request_url} target="_blank" rel="noreferrer" className="text-link">
              MR текущей ревизии ADR
            </a>
          ) : (
            "MR текущей ревизии ADR не подтверждён."
          )}
        </p>
      ) : null}
    </li>
  );
}

function Group({ title, items }: { title: string; items: DecisionEvent[] }) {
  if (items.length === 0) return null;
  const id = `decisions-${title.replace(/[^a-zа-яё]+/gi, "-").toLowerCase()}`;
  return (
    <section className="decision-history__group" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      <ul className="decision-history__list">
        {items.map((event) => (
          <EventRow key={`${event.kind}-${event.document.id}`} event={event} />
        ))}
      </ul>
    </section>
  );
}

function Result({ data }: { data: DecisionHistory }) {
  const current = data.current_revision;
  const of = (kind: DecisionEvent["kind"]) => data.events.filter((e) => e.kind === kind);
  const declared = of("document_declared")[0];
  const related = of("related_decision");
  const anyLinked = data.events.some((e) => e.kind !== "document_declared");
  return (
    <>
      {data.warnings.length > 0 ? (
        <Notice tone="warning">
          {data.warnings.map((w) => (
            <p key={w}>{w}</p>
          ))}
        </Notice>
      ) : null}
      <section className="decision-history__group" aria-labelledby="decisions-current-title">
        {/* «Текущая ревизия» is the page's own block; a stale index means the revision is only the last one read */}
        <h3 id="decisions-current-title">{data.source_stale ? "MR последней прочитанной ревизии" : "MR текущей ревизии"}</h3>
        {current.state === "verified_merge_request" && current.merge_request_url ? (
          <>
            <dl className="doc-history__facts">
              <div>
                <dt>Слита через</dt>
                <dd>
                  <a href={current.merge_request_url} target="_blank" rel="noreferrer" className="text-link">
                    Открыть MR
                  </a>
                </dd>
              </div>
              <div>
                <dt>Предложил</dt>
                <dd>{current.proposed_by ?? "неизвестно"}</dd>
              </div>
              <div>
                <dt>Утвердил (merge)</dt>
                <dd>неизвестно</dd>
              </div>
              {current.revision_date ? (
                <div>
                  <dt>Дата ревизии</dt>
                  <dd>
                    <time dateTime={current.revision_date}>{formatDateTime(current.revision_date)}</time>
                  </dd>
                </div>
              ) : null}
            </dl>
            <p className="muted">{current.note}</p>
          </>
        ) : (
          <p className="muted">{current.note}</p>
        )}
      </section>
      {declared ? (
        <p className="decision-history__declared">
          Этот документ — решение (ADR), статус «{STATUS_LABEL[declared.document.status] ?? declared.document.status}».
        </p>
      ) : null}
      <Group title="Заменяет" items={of("supersedes")} />
      <Group title="Заменён" items={of("superseded_by")} />
      {related.length > 0 ? (
        <Group title="Связанные решения (ADR)" items={related} />
      ) : !anyLinked ? (
        <p className="muted">Нет связанных решений.</p>
      ) : null}
      {data.notes.length > 0 ? (
        <ul className="muted decision-history__notes">
          {data.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      ) : null}
    </>
  );
}

/** «История решений» of one document (M12-G5) — read on open of the «История» tab, nothing is written. */
export function DecisionHistorySection({ documentId, revision }: { documentId: string; revision: string }) {
  const [data, setData] = useState<DecisionHistory | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setData(null);
    setError(null);
    api
      .documentDecisions(documentId)
      .then((d) => alive && setData(d))
      .catch((err: unknown) => alive && setError(err instanceof ApiError ? err : new ApiError(0, "network_error", String(err), null)));
    return () => {
      alive = false;
    };
  }, [documentId, revision, attempt]);

  return (
    <section className="doc-history__block decision-history" aria-labelledby="history-decisions-title">
      <h2 id="history-decisions-title">История решений</h2>
      <p className="muted">
        Только подтверждённое: MR — если GitLab подтверждает, что ревизия получена через него, и её текст в точности
        совпадает с текстом предложения; замена — только по явному relations: supersedes,
        решения — по объявленным ссылкам.
      </p>
      {error ? (
        <ErrorState error={error} onRetry={() => setAttempt((n) => n + 1)} title="История решений недоступна" />
      ) : data ? (
        <Result data={data} />
      ) : (
        <Loading label="Загружаем историю решений…" />
      )}
    </section>
  );
}
