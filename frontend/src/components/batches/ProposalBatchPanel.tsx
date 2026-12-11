import { Fragment, useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../../api/client";
import type { BatchCheck, BatchIssue, BatchMember, ProposalBatch, ProposalBatchState, ProposalDetail } from "../../api/types";
import { pluralRu } from "../../lib/labels";
import { DiffView } from "../DiffView";
import { BatchMembersEdit } from "./BatchMembersEdit";
import { ErrorState, Loading, Notice } from "../Feedback";
import { ImportanceDistribution } from "../ImportanceDistribution";
import { ImportanceMark } from "../ImportanceMark";
import { ProposalStateLabel } from "../ProposalState";
import { Button } from "../ui/Button";
import { SegmentedControl } from "../ui/SegmentedControl";

/*
 * Batch approval (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): ONE check of the whole batch (blocking errors apart from
 * warnings), ONE approval — the «Готово к ревью» decision of every member, recorded together — and ONE GitLab MR with
 * one multi-file commit. The merge stays the reviewers' decision in GitLab; after it, one sync publishes the batch.
 * The members stay ordinary drafts: each keeps its id, history and revision, and can leave the batch.
 */

const STATE_LABEL: Record<ProposalBatchState, string> = {
  open: "на проверке",
  approved: "согласован",
  submitting: "отправляется в GitLab",
  submitted: "MR в GitLab",
  submission_failed: "ошибка отправки",
  conflict: "конфликт версий",
  merged: "принят (merge) и синхронизирован",
  closed: "MR закрыт без merge",
};
const STAGES = ["Проверка", "Согласование", "Единый MR", "Merge", "Синхронизация"];
const STAGE_OF: Record<ProposalBatchState, number> = {
  open: 0,
  conflict: 0,
  approved: 1,
  submitting: 2,
  submission_failed: 2,
  submitted: 3,
  closed: 3,
  merged: 4,
};
const OPERATION: Record<string, string> = { create: "Новый", update: "Изменение" };
const docs = (n: number) => `${n} ${pluralRu(n, "документ", "документа", "документов")}`;

function Issues({ items, tone }: { items: BatchIssue[]; tone: "error" | "warning" }) {
  if (items.length === 0) return null;
  return (
    <ul className={`batch-issues batch-issues--${tone}`}>
      {items.map((issue, n) => (
        <li key={`${issue.code}-${n}`}>
          <span className="visually-hidden">{tone === "error" ? "Ошибка: " : "Предупреждение: "}</span>
          {issue.message}
        </li>
      ))}
    </ul>
  );
}

function MemberChanges({ member }: { member: BatchMember }) {
  const [detail, setDetail] = useState<ProposalDetail | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => {
    api
      .draft(member.proposal_id)
      .then(setDetail)
      .catch((err: unknown) => setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null)));
  }, [member.proposal_id]);
  if (error) return <ErrorState error={error} title="Изменения не загрузились" />;
  if (!detail) return <Loading label="Загружаю изменения…" />;
  return <DiffView diff={detail.diff} newFile={member.operation === "create"} label={`Изменения: ${member.document_id}`} />;
}

export function ProposalBatchPanel({ batchId, onChanged }: { batchId: string; onChanged?: (batch: ProposalBatch) => void }) {
  const [batch, setBatch] = useState<ProposalBatch | null>(null);
  const [check, setCheck] = useState<BatchCheck | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ tone: "info" | "warning" | "danger" | "success"; text: string } | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<"all" | "errors" | "warnings">("all");

  const apply = useCallback(
    (next: ProposalBatch) => {
      setBatch(next);
      onChanged?.(next);
    },
    [onChanged],
  );

  const runCheck = useCallback(async () => {
    setBusy("check");
    try {
      setCheck(await api.checkProposalBatch(batchId));
    } catch (err) {
      setMessage({ tone: "danger", text: err instanceof ApiError ? err.message : "Проверка пакета не удалась." });
    } finally {
      setBusy(null);
    }
  }, [batchId]);

  const load = useCallback(async () => {
    try {
      const next = await api.proposalBatch(batchId);
      apply(next);
      setError(null);
      if (next.state === "open") await runCheck();
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "network_error", "Нет связи с сервером.", null));
    }
  }, [apply, batchId, runCheck]);

  useEffect(() => {
    setCheck(null);
    setMessage(null);
    void load();
  }, [load]);

  async function act(name: string, call: () => Promise<ProposalBatch>, done: string) {
    setBusy(name);
    setMessage(null);
    try {
      const next = await call();
      apply(next);
      setMessage({ tone: "success", text: done });
      if (next.state === "open") await runCheck();
      else setCheck(null);
    } catch (err) {
      const text = err instanceof ApiError ? err.message : "Действие не выполнено.";
      setMessage({ tone: err instanceof ApiError && err.status === 409 ? "warning" : "danger", text });
      try {
        const next = await api.proposalBatch(batchId);
        apply(next);
        if (next.state === "open") await runCheck();
      } catch {
        // the message above already says what failed
      }
    } finally {
      setBusy(null);
    }
  }

  if (error) return <ErrorState error={error} title="Пакет не открывается" onRetry={() => void load()} />;
  if (!batch) return <Loading label="Открываю пакет…" />;

  const members: BatchMember[] = check ? check.members : batch.members;
  const shown = members.filter((m) => (filter === "errors" ? m.errors.length > 0 : filter === "warnings" ? m.warnings.length > 0 : true));
  const stage = STAGE_OF[batch.state];
  const mr = batch.merge_request;
  const approveOff = !check || !check.approvable || !batch.can_approve || busy !== null;

  function toggle(proposalId: string) {
    const next = new Set(open);
    if (next.has(proposalId)) next.delete(proposalId);
    else next.add(proposalId);
    setOpen(next);
  }

  return (
    <section className="batch-panel" aria-labelledby={`batch-${batch.id}`}>
      <h2 id={`batch-${batch.id}`} className="onb-section-title">
        Пакет на согласование: {batch.title}
      </h2>
      <ol className="onb-steps batch-stages" aria-label="Этапы пакета">
        {STAGES.map((label, index) => (
          <li
            key={label}
            className={`onb-step${index === stage ? " onb-step--current" : index < stage ? " onb-step--done" : ""}`}
            aria-current={index === stage ? "step" : undefined}
          >
            <span className="onb-step__no">{index + 1}</span> {label}
          </li>
        ))}
      </ol>
      <p>
        Состояние: <strong>{STATE_LABEL[batch.state]}</strong> · {docs(batch.members.length)}
        {batch.excluded.length ? ` · исключено: ${batch.excluded.length}` : ""}
        {batch.approved_by ? ` · согласовал ${batch.approved_by}` : ""}
      </p>
      <p className="muted">
        Согласование — это решение «Готово к ревью» для каждого документа пакета, записанное одной операцией. В GitLab уходит один
        Merge Request с одним коммитом; merge выполняют ревьюеры в GitLab, после него — одна синхронизация базы.
      </p>
      {mr?.url ? (
        <p className="batch-mr">
          Merge Request{mr.iid ? ` !${mr.iid}` : ""}:{" "}
          <a href={mr.url} target="_blank" rel="noopener noreferrer">
            открыть в GitLab <span aria-hidden="true">↗</span>
          </a>
          {mr.source_branch ? (
            <>
              {" "}
              · ветка <code>{mr.source_branch}</code>
            </>
          ) : null}
        </p>
      ) : null}
      {batch.error_message && batch.state !== "merged" ? <Notice tone={batch.state === "conflict" ? "warning" : "danger"}>{batch.error_message}</Notice> : null}
      {batch.state === "merged" ? (
        <Notice tone="success">Merge выполнен в GitLab, база синхронизирована: документы, связи и граф пакета — в базе знаний.</Notice>
      ) : null}
      {!batch.publisher_enabled ? (
        <Notice tone="info">Создание Merge Request в GitLab отключено на этом стенде: пакет можно проверить и согласовать, но не отправить.</Notice>
      ) : null}
      {message ? (
        <p className={`onb-message batch-message batch-message--${message.tone}`} role="status">
          {message.text}
        </p>
      ) : null}

      {check ? (
        <div className="batch-summary" role="region" aria-label="Сводка проверки пакета">
          <p>
            Документов: <strong>{check.summary.members}</strong> (новых {check.summary.creates}, изменений {check.summary.updates}) · исключено:{" "}
            {check.summary.excluded}
          </p>
          <p>
            Важность: <ImportanceDistribution counts={check.summary.importance} />
          </p>
          <p>
            Принятые сущности: {check.summary.entities} · связи сущностей: {check.summary.entity_relations} · связи документов:{" "}
            {check.summary.relations} · объём: {(check.summary.bytes / 1024).toFixed(1)} КБ (предел — {batch.max_files} документов,{" "}
            {Math.round(batch.max_bytes / 1048576)} МБ)
          </p>
          <p>
            <span className={check.summary.errors ? "flag" : undefined}>Блокирующих ошибок: {check.summary.errors}</span> · предупреждений:{" "}
            {check.summary.warnings} <span className="muted">(предупреждения не мешают согласованию)</span>
          </p>
          <Issues items={check.batch_errors} tone="error" />
        </div>
      ) : batch.state === "open" ? (
        <Loading label="Проверяю пакет…" />
      ) : null}

      <div className="batch-actions" role="group" aria-label="Действия с пакетом">
        {batch.state === "open" ? (
          <>
            <Button size="sm" disabled={busy !== null} onClick={() => void runCheck()}>
              Проверить заново
            </Button>
            <Button
              variant="primary"
              disabled={approveOff}
              onClick={() =>
                check &&
                void act(
                  "approve",
                  () => api.approveProposalBatch(batch.id, { expected_version: check.version, fingerprint: check.fingerprint }),
                  `Пакет согласован: ${docs(check.summary.members)} одним решением.`,
                )
              }
            >
              Согласовать пакет ({check?.summary.members ?? batch.members.length})
            </Button>
          </>
        ) : null}
        {batch.can_submit ? (
          <Button
            variant="primary"
            disabled={busy !== null}
            onClick={() => void act("submit", () => api.submitProposalBatch(batch.id), "Пакет отправлен в GitLab: один Merge Request на все документы.")}
          >
            {batch.state === "submission_failed" ? "Повторить отправку в GitLab" : "Отправить в GitLab одним MR"}
          </Button>
        ) : null}
        {batch.can_refresh ? (
          <Button
            size="sm"
            disabled={busy !== null}
            onClick={() => void act("refresh", () => api.refreshProposalBatch(batch.id), "Состояние Merge Request обновлено.")}
          >
            Обновить статус MR
          </Button>
        ) : null}
        {busy === "approve" || busy === "submit" || busy === "refresh" ? <Loading label="Выполняю…" /> : null}
      </div>

      {batch.state === "open" && batch.can_edit_members && members.some((m) => m.operation === "create") ? (
        <BatchMembersEdit
          batch={batch}
          members={members}
          onApplied={(text) => {
            setMessage({ tone: "success", text });
            void load();
          }}
        />
      ) : null}

      {members.length > 0 ? (
        <>
          {check ? (
            <SegmentedControl<"all" | "errors" | "warnings">
              label="Показать документы"
              className="batch-filter"
              options={[
                { value: "all", label: `Все (${members.length})` },
                { value: "errors", label: `С ошибками (${members.filter((m) => m.errors.length).length})` },
                { value: "warnings", label: `С предупреждениями (${members.filter((m) => m.warnings.length).length})` },
              ]}
              value={filter}
              onChange={setFilter}
            />
          ) : null}
          <div className="table-wrap">
            <table className="data-table batch-table">
              <caption className="visually-hidden">Документы пакета</caption>
              <thead>
                <tr>
                  <th scope="col">Документ</th>
                  <th scope="col">Операция</th>
                  <th scope="col">Важность</th>
                  <th scope="col">Статус документа</th>
                  <th scope="col">Предложение</th>
                  <th scope="col">Проверка</th>
                  <th scope="col">
                    <span className="visually-hidden">Действия</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((m) => (
                  <Fragment key={m.proposal_id}>
                    <tr data-member={m.proposal_id}>
                      <td>
                        <Link to={`/proposals/${m.proposal_id}`}>{m.document_title}</Link>
                        <code className="doc-id doc-id--block">{m.document_id}</code>
                      </td>
                      <td>{OPERATION[m.operation] ?? m.operation}</td>
                      <td>
                        <ImportanceMark value={m.importance} undefinedText="Не определён" />
                      </td>
                      <td>{m.doc_status === "approved" ? "approved после merge" : (m.doc_status ?? "—")}</td>
                      <td>
                        <ProposalStateLabel status={m.status} />
                      </td>
                      <td>
                        {check ? (
                          m.errors.length ? (
                            <span className="flag">Ошибок: {m.errors.length}</span>
                          ) : m.warnings.length ? (
                            <span>Предупреждений: {m.warnings.length}</span>
                          ) : (
                            <span>Пройдена</span>
                          )
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td className="batch-table__actions">
                        <Button size="sm" variant="quiet" aria-expanded={open.has(m.proposal_id)} onClick={() => toggle(m.proposal_id)}>
                          {open.has(m.proposal_id) ? "Скрыть" : "Изменения"}
                        </Button>
                        {batch.can_edit_members ? (
                          <Button
                            size="sm"
                            variant="quiet"
                            disabled={busy !== null}
                            onClick={() =>
                              void act(
                                "exclude",
                                () => api.updateProposalBatchMembers(batch.id, { expected_version: batch.version, exclude: [m.proposal_id] }),
                                `«${m.document_title}» исключён из пакета и остаётся обычным черновиком.`,
                              )
                            }
                          >
                            Исключить
                          </Button>
                        ) : null}
                      </td>
                    </tr>
                    {open.has(m.proposal_id) ? (
                      <tr className="batch-table__details">
                        <td colSpan={7}>
                          <Issues items={m.errors} tone="error" />
                          <Issues items={m.warnings} tone="warning" />
                          <MemberChanges member={m} />
                        </td>
                      </tr>
                    ) : check && (m.errors.length || m.warnings.length) ? (
                      <tr className="batch-table__details">
                        <td colSpan={7}>
                          <Issues items={m.errors} tone="error" />
                          <Issues items={m.warnings.slice(0, 3)} tone="warning" />
                          {m.warnings.length > 3 ? <p className="muted">… и ещё {m.warnings.length - 3}: «Изменения» покажет все.</p> : null}
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <p className="muted">В пакете нет документов.</p>
      )}
      {batch.excluded.length > 0 ? (
        <details className="batch-excluded">
          <summary>Исключены из пакета ({batch.excluded.length}) — остаются обычными черновиками</summary>
          <ul>
            {batch.excluded.map((e) => (
              <li key={e.proposal_id}>
                <Link to={`/proposals/${e.proposal_id}`}>{e.document_title}</Link> <code className="doc-id">{e.document_id}</code>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
