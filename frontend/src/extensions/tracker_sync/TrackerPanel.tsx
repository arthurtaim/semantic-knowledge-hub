import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import type { ApiError } from "../../api/client";
import type { WorkProject } from "../../api/types";
import { ErrorState, Notice } from "../../components/Feedback";
import { SidePanel, useSidePanelMode } from "../../components/shell/SidePanel";
import { When } from "../../components/When";
import { Button } from "../../components/ui/Button";
import { Icon } from "../../components/ui/Icon";
import { toApiError } from "../../lib/useWorkspace";
import { trackerApi } from "./api";
import type {
  TaskTrackerBadge,
  TrackerAdapterId,
  TrackerApplyResult,
  TrackerBinding,
  TrackerBindingState,
  TrackerConflict,
  TrackerConflictKind,
  TrackerConnection,
  TrackerConnectionCreated,
  TrackerDirection,
  TrackerDiscovery,
  TrackerPreview,
  TrackerPreviewAction,
  TrackerPreviewRow,
  TrackerProfile,
  TrackerProfileReport,
  TrackerResolveAction,
  TrackerSpace,
  TrackerStateChange,
  TrackerStatus,
  TrackerSyncState,
  TrackerTickReport,
} from "./types";
import "./tracker.css";

/*
 * «Внешний трекер» (M11-A, FAKE_ONLY): the project's bindings to a SYNTHETIC test tracker — their state, a manual
 * sync, pause / resume and the open conflicts with one button per decision the server accepts. Without a binding an
 * operator connects a test tracker step by step: connection → discovery → space, unit type and direction → binding
 * (a draft) → the synthetic mapping profile with its validation report → «Одобрить профиль» → the preview of the
 * first sync, where NOTHING is chosen by default → «Подтвердить первую синхронизацию» with the explicitly chosen rows.
 *
 * The panel never claims a real tracker: a banner says FAKE_ONLY, labels come from the synthetic adapters
 * («Тестовый трекер A / B»). While TRACKER_SYNC=disabled it shows one line and nothing else. Every write is an
 * operator action the server re-checks; API errors are shown as their plain messages.
 */

export const BINDING_STATE_LABEL: Record<TrackerBindingState, string> = {
  draft: "черновик",
  active: "работает",
  paused: "приостановлена",
  paused_schema_changed: "пауза: схема трекера изменилась",
  disabled: "выключена",
};

export const DIRECTION_LABEL: Record<TrackerDirection, string> = {
  bidirectional: "в обе стороны",
  inbound_only: "только из трекера в SKH",
  outbound_only: "только из SKH в трекер",
};

export const CONFLICT_KIND_LABEL: Record<TrackerConflictKind, string> = {
  field_conflict: "Изменено с обеих сторон",
  workflow_blocked: "Переход запрещён процессом трекера",
  mapping_required: "Нужно сопоставление",
  loss_requires_decision: "Потеря при преобразовании",
  validation_error: "Не проходит проверку",
  remote_create_uncertain: "Неизвестен результат создания",
  external_missing: "Задача пропала в трекере",
  remote_moved: "Перенесена в другое пространство",
  local_archived: "Задача SKH в архиве",
  local_schedule_conflict: "Даты нарушают план",
  permission_denied: "Нет прав",
  dead_letter: "Не удалось после повторов",
  schema_changed: "Схема трекера изменилась",
};

export const RESOLVE_ACTION_LABEL: Record<TrackerResolveAction, string> = {
  keep_local: "Оставить значение SKH",
  keep_remote: "Взять значение трекера",
  dismiss: "Оставить как есть",
  retry: "Повторить",
  detach: "Отвязать",
  confirm_not_created: "Подтвердить: не создано",
  link_remote: "Связать с задачей трекера…",
};

export const SYNC_STATE_LABEL: Record<TrackerSyncState, string> = {
  linked: "синхронизировано",
  conflict: "конфликт",
  create_pending: "создаётся",
  needs_reconciliation: "нужна сверка",
  external_missing: "пропала в трекере",
  remote_moved: "перенесена",
  local_archived: "в архиве SKH",
  detached: "отвязана",
  blocked: "ожидает решения",
};

const PREVIEW_ACTION_LABEL: Record<TrackerPreviewAction, string> = {
  create_local: "Создать в SKH",
  create_remote: "Создать в трекере",
  link_existing: "Связать",
  skip: "Пропустить",
  mapping_required: "Нужно сопоставление",
  unsupported: "Недоступно",
};

const PREVIEW_ACTION_ORDER: TrackerPreviewAction[] = ["create_remote", "create_local", "link_existing", "mapping_required", "skip", "unsupported"];

const SKIP_REASON_LABEL: Record<string, string> = {
  already_linked: "уже связана",
  direction_outbound_only: "привязка только из SKH в трекер",
  direction_inbound_only: "привязка только из трекера в SKH",
  task_not_linkable: "задачу SKH нельзя связать",
  remote_not_linkable: "задачу трекера нельзя связать",
};

const ADAPTERS: { id: TrackerAdapterId; label: string }[] = [
  { id: "fake_a", label: "Тестовый трекер A" },
  { id: "fake_b", label: "Тестовый трекер B" },
];

const label = <K extends string>(map: Record<K, string>, key: string): string => map[key as K] ?? key;

type ProjectRef = Pick<WorkProject, "id" | "key">;

// --- the sheet on the project page ----------------------------------------------------------------------------------

interface TrackerSheetProps {
  project: ProjectRef;
  onClose: () => void;
  /** Tasks may have changed (a sync, a confirmed first sync, a resolved conflict): re-read the plan. */
  onChanged?: () => void;
}

export function TrackerSheet({ project, onClose, onChanged }: TrackerSheetProps) {
  const mode = useSidePanelMode(true);
  return (
    <SidePanel id="tracker-panel" title="Внешний трекер" mode={mode} onClose={onClose} className="work-form work-plan tracker-sheet">
      <TrackerPanel project={project} onChanged={onChanged} />
    </SidePanel>
  );
}

export function TrackerPanel({ project, onChanged }: { project: ProjectRef; onChanged?: () => void }) {
  const [status, setStatus] = useState<TrackerStatus | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  // Bumped with every status read: the conflict lists re-read with it.
  const [round, setRound] = useState(0);

  const load = useCallback(() => {
    trackerApi
      .trackerStatus()
      .then((next) => {
        setStatus(next);
        setLoadError(null);
        setRound((n) => n + 1);
      })
      .catch((err: unknown) => setLoadError(toApiError(err)));
  }, []);

  useEffect(load, [load]);

  const changed = useCallback(() => {
    load();
    onChanged?.();
  }, [load, onChanged]);

  if (loadError) return <ErrorState error={loadError} onRetry={load} title="Не удалось прочитать состояние синхронизации" />;
  if (!status) return <p className="muted">Загружаем состояние синхронизации…</p>;
  if (!status.enabled) return <p className="tracker-panel__off">Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled).</p>;

  const mine = status.connections.flatMap((connection) =>
    connection.bindings
      .filter((binding) => binding.project_id === project.id || binding.project_key === project.key)
      .map((binding) => ({ connection, binding })),
  );

  return (
    <div className="tracker-panel" data-tracker-mode={status.mode}>
      <Notice tone="warning" className="tracker-panel__banner">
        <Icon name="alert" size={14} />
        <span>Тестовый трекер (FAKE_ONLY). Реальный внешний трекер не подключён.</span>
      </Notice>
      {mine.length ? (
        mine.map(({ connection, binding }) => (
          <BindingCard key={binding.id} connection={connection} binding={binding} canManage={status.can_manage} round={round} onChanged={changed} />
        ))
      ) : status.can_manage ? (
        <ConnectFlow project={project} onBound={load} />
      ) : (
        <p className="muted">
          Проект {project.key} не привязан к тестовому трекеру. Привязку настраивает оператор (в командном режиме — администратор проекта).
        </p>
      )}
    </div>
  );
}

// --- errors ---------------------------------------------------------------------------------------------------------------

function Problem({ error }: { error: ApiError }) {
  const listed = Array.isArray(error.details.errors) ? error.details.errors.filter((e): e is string => typeof e === "string") : [];
  return (
    <Notice tone={error.status === 409 ? "warning" : "danger"} className="tracker-problem">
      <p>{error.message}</p>
      {listed.length ? (
        <ul>
          {listed.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      ) : null}
    </Notice>
  );
}

// --- one binding of the project ---------------------------------------------------------------------------------------

function counters(values: Record<string, number>): string {
  const parts = Object.entries(values)
    .filter(([, n]) => n > 0)
    .map(([key, n]) => `${key} — ${n}`);
  return parts.length ? parts.join(", ") : "без изменений";
}

function tickText(report: TrackerTickReport): string {
  if (!report.acquired) return "Синхронизацию сейчас выполняет другой процесс — повторите позже.";
  const stopped = report.stopped ? ` Остановлена: ${report.stopped}.` : "";
  return `Синхронизация выполнена. Из SKH в трекер: ${counters(report.outbound)}. Из трекера в SKH: ${counters(report.inbound)}.${stopped}`;
}

function appliedText(result: TrackerApplyResult): string {
  return (
    `Первая синхронизация подтверждена: в трекер — ${result.create_remote}, в SKH — ${result.create_local}; ` +
    `не выбранные задачи трекера оставлены вне синхронизации — ${result.ignored_remote}. ` +
    "Задачи появятся после синхронизации («Синхронизировать сейчас»)."
  );
}

interface BindingCardProps {
  connection: TrackerConnection;
  binding: TrackerBinding;
  canManage: boolean;
  round: number;
  onChanged: () => void;
}

function BindingCard({ connection, binding, canManage, round, onChanged }: BindingCardProps) {
  const id = useId();
  const [busy, setBusy] = useState<"sync" | "state" | null>(null);
  const [problem, setProblem] = useState<ApiError | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const approved = binding.profiles.filter((p) => p.state === "approved");
  const createApproved = approved.some((p) => p.unit_type_id === binding.create_unit_type_id);

  async function syncNow() {
    setBusy("sync");
    setProblem(null);
    setNote(null);
    try {
      setNote(tickText(await trackerApi.trackerSyncNow(connection.id)));
      onChanged();
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  async function changeState(next: TrackerStateChange) {
    setBusy("state");
    setProblem(null);
    setNote(null);
    try {
      await trackerApi.trackerSetBindingState(binding.id, next);
      setNote(next === "paused" ? "Синхронизация привязки приостановлена." : "Синхронизация привязки возобновлена.");
      onChanged();
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="tracker-binding" aria-labelledby={`${id}-title`} data-binding-id={binding.id} data-binding-state={binding.state}>
      <h3 className="task-section__title" id={`${id}-title`}>
        {connection.adapter_label} · пространство {binding.remote_space_id}
      </h3>
      <dl className="task-props tracker-binding__facts">
        <div>
          <dt>Состояние</dt>
          <dd>{label(BINDING_STATE_LABEL, binding.state)}</dd>
        </div>
        <div>
          <dt>Направление</dt>
          <dd>{label(DIRECTION_LABEL, binding.direction)}</dd>
        </div>
        <div>
          <dt>Одобренный профиль</dt>
          <dd>{approved.length ? approved.map((p) => `версия ${p.version} (${p.unit_type_id})`).join(", ") : "не одобрен"}</dd>
        </div>
        <div>
          <dt>Последняя синхронизация</dt>
          <dd>
            <When value={connection.last_sync_at} fallback="ещё не было" />
          </dd>
        </div>
        <div>
          <dt>Очередь изменений</dt>
          <dd>{connection.queue_depth}</dd>
        </div>
        <div>
          <dt>Открытые конфликты</dt>
          <dd>{connection.open_conflicts}</dd>
        </div>
        <div>
          <dt>Связано задач</dt>
          <dd>{binding.links}</dd>
        </div>
      </dl>
      {connection.groups && connection.groups.length ? (
        <ul className="tracker-groups" aria-label="Группы изменений">
          {connection.groups.map((g) => (
            <li key={g.group_key}>
              Группа из {g.total} задач: отправлено {g.completed} из {g.total}
              {g.blocked ? ` — задержана проверкой группы (${g.blocked}), ничего не отправлено до решения в конфликтах` : ""}
              {g.waiting && !g.blocked ? " — ожидает отправки" : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {connection.state !== "active" ? (
        <p className="muted">Подключение {connection.state === "paused" ? "приостановлено" : "выключено"}: синхронизация не выполняется.</p>
      ) : null}
      {canManage && binding.state !== "draft" ? (
        <div className="button-row tracker-binding__actions">
          <Button size="sm" icon="history" onClick={() => void syncNow()} disabled={busy !== null}>
            {busy === "sync" ? "Синхронизируем…" : "Синхронизировать сейчас"}
          </Button>
          {binding.state === "active" ? (
            <Button size="sm" onClick={() => void changeState("paused")} disabled={busy !== null}>
              Приостановить
            </Button>
          ) : binding.state === "paused" ? (
            <Button size="sm" onClick={() => void changeState("active")} disabled={busy !== null}>
              Возобновить
            </Button>
          ) : null}
        </div>
      ) : null}
      {note ? (
        <p className="muted tracker-binding__note" role="status">
          {note}
        </p>
      ) : null}
      {problem ? <Problem error={problem} /> : null}
      {canManage && binding.state === "draft" ? (
        createApproved ? (
          <PreviewStep
            binding={binding}
            onApplied={(result) => {
              setNote(appliedText(result));
              onChanged();
            }}
          />
        ) : (
          <ProfileStep binding={binding} unitTypeId={binding.create_unit_type_id} step="Шаг 2. Профиль сопоставления" onApproved={onChanged} />
        )
      ) : null}
      {canManage && binding.state === "paused_schema_changed" ? (
        <ProfileStep binding={binding} unitTypeId={binding.create_unit_type_id} step="Новая версия профиля" onApproved={onChanged} />
      ) : null}
      {canManage ? <ConflictList bindingId={binding.id} round={round} onResolved={onChanged} /> : null}
    </section>
  );
}

// --- connecting a test tracker (no binding yet) -----------------------------------------------------------------------

/** The unit type to start with: one that has a synthetic profile. */
function defaultUnit(space: TrackerSpace | undefined): string {
  if (!space) return "";
  return (space.unit_types.find((u) => u.template_available) ?? space.unit_types[0])?.id ?? "";
}

function ConnectFlow({ project, onBound }: { project: ProjectRef; onBound: () => void }) {
  const id = useId();
  const [adapter, setAdapter] = useState<TrackerAdapterId>("fake_a");
  const [connection, setConnection] = useState<TrackerConnectionCreated | null>(null);
  const [discovery, setDiscovery] = useState<TrackerDiscovery | null>(null);
  const [spaceId, setSpaceId] = useState("");
  const [unitId, setUnitId] = useState("");
  const [direction, setDirection] = useState<TrackerDirection>("bidirectional");
  const [busy, setBusy] = useState<"connect" | "bind" | null>(null);
  const [problem, setProblem] = useState<ApiError | null>(null);
  const space = discovery?.spaces.find((s) => s.id === spaceId);
  const unit = space?.unit_types.find((u) => u.id === unitId);

  async function connect() {
    setBusy("connect");
    setProblem(null);
    try {
      // A connection that exists already (the discovery failed before) is reused, never created twice.
      const created = connection ?? (await trackerApi.trackerCreateConnection({ adapter_id: adapter }));
      setConnection(created);
      const found = await trackerApi.trackerDiscovery(created.id);
      setDiscovery(found);
      const first = found.spaces[0];
      setSpaceId(first?.id ?? "");
      setUnitId(defaultUnit(first));
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  async function bind(event: FormEvent) {
    event.preventDefault();
    if (!connection || !spaceId || !unitId) return;
    setBusy("bind");
    setProblem(null);
    try {
      await trackerApi.trackerCreateBinding({
        connection_id: connection.id,
        project_id: project.id,
        remote_space_id: spaceId,
        create_unit_type_id: unitId,
        direction,
      });
      onBound();
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="tracker-setup" aria-labelledby={`${id}-title`}>
      <h3 className="task-section__title" id={`${id}-title`}>
        Подключить тестовый трекер
      </h3>
      <p className="muted">Проект {project.key} пока не привязан. Ничего не синхронизируется, пока вы не подтвердите первую синхронизацию.</p>

      <div className="tracker-step">
        <h4 className="tracker-step__title">Шаг 1. Подключение и привязка</h4>
        <fieldset className="work-form__schedule" disabled={connection !== null || busy !== null}>
          <legend>Тестовый трекер</legend>
          {ADAPTERS.map((option) => (
            <label key={option.id} className="checkbox">
              <input type="radio" name={`${id}-adapter`} value={option.id} checked={adapter === option.id} onChange={() => setAdapter(option.id)} />
              {option.label}
            </label>
          ))}
        </fieldset>
        {!discovery ? (
          <Button onClick={() => void connect()} disabled={busy !== null}>
            {busy === "connect" ? "Подключаем…" : connection ? "Повторить обзор трекера" : "Создать подключение"}
          </Button>
        ) : (
          <form className="work-form__fields" onSubmit={(e) => void bind(e)}>
            <p className="muted">Подключение создано. Выберите, что привязать к проекту {project.key}.</p>
            <div className="field">
              <label htmlFor={`${id}-space`}>Пространство трекера</label>
              <select
                id={`${id}-space`}
                value={spaceId}
                onChange={(e) => {
                  const next = discovery.spaces.find((s) => s.id === e.target.value);
                  setSpaceId(e.target.value);
                  setUnitId(defaultUnit(next));
                }}
              >
                {discovery.spaces.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.code} — {s.title}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${id}-unit`}>Тип задач для новых задач</label>
              <select id={`${id}-unit`} value={unitId} onChange={(e) => setUnitId(e.target.value)}>
                {(space?.unit_types ?? []).map((u) => (
                  <option key={u.id} value={u.id} disabled={!u.template_available}>
                    {u.title}
                    {u.template_available ? "" : " — нет синтетического профиля"}
                  </option>
                ))}
              </select>
              {unit ? <p className="field__hint">Обязательные поля при создании: {unit.required_on_create.join(", ") || "нет"}.</p> : null}
            </div>
            <div className="field">
              <label htmlFor={`${id}-direction`}>Направление</label>
              <select id={`${id}-direction`} value={direction} onChange={(e) => setDirection(e.target.value as TrackerDirection)}>
                {(Object.keys(DIRECTION_LABEL) as TrackerDirection[]).map((d) => (
                  <option key={d} value={d}>
                    {DIRECTION_LABEL[d]}
                  </option>
                ))}
              </select>
            </div>
            <div className="button-row">
              <Button type="submit" variant="primary" disabled={busy !== null || !spaceId || !unit?.template_available}>
                {busy === "bind" ? "Создаём привязку…" : "Создать привязку"}
              </Button>
            </div>
          </form>
        )}
      </div>
      {problem ? <Problem error={problem} /> : null}
    </section>
  );
}

// --- the mapping profile: the synthetic template, its report, the approval ------------------------------------------------

function ReportList({ title, items, empty, tone }: { title: string; items: string[]; empty: string; tone?: "error" }) {
  return (
    <div className="tracker-report__group">
      <p className="tracker-report__title">
        {title} <span className="task-section__count">{items.length}</span>
      </p>
      {items.length ? (
        <ul className={`work-plan__list tracker-report__list${tone ? ` tracker-report__list--${tone}` : ""}`}>
          {items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : (
        <p className="muted">{empty}</p>
      )}
    </div>
  );
}

function ProfileReport({ report, version }: { report: TrackerProfileReport; version: number }) {
  return (
    <div className="tracker-report" data-report-ok={report.ok}>
      <p>
        Черновик профиля, версия {version}: {report.ok ? "проверка схемы трекера пройдена." : "есть ошибки — одобрить нельзя."}
      </p>
      <ReportList title="Ошибки" items={report.errors} empty="Ошибок нет." tone="error" />
      <ReportList title="Предупреждения" items={report.warnings} empty="Предупреждений нет." />
      <ReportList title="Потери при преобразовании" items={report.lossiness} empty="Потерь нет." />
    </div>
  );
}

interface ProfileStepProps {
  binding: TrackerBinding;
  unitTypeId: string;
  step: string;
  onApproved: () => void;
}

function ProfileStep({ binding, unitTypeId, step, onApproved }: ProfileStepProps) {
  const [profile, setProfile] = useState<TrackerProfile | null>(null);
  const [busy, setBusy] = useState<"propose" | "approve" | null>(null);
  const [problem, setProblem] = useState<ApiError | null>(null);

  async function propose() {
    setBusy("propose");
    setProblem(null);
    try {
      setProfile(await trackerApi.trackerProposeProfile(binding.id, { unit_type_id: unitTypeId, template: true }));
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  async function approve() {
    if (!profile) return;
    setBusy("approve");
    setProblem(null);
    try {
      await trackerApi.trackerApproveProfile(profile.id);
      onApproved();
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="tracker-step">
      <h4 className="tracker-step__title">{step}</h4>
      <p className="muted">
        Профиль сопоставляет поля и статусы SKH с полями типа «{unitTypeId}». Синтетический профиль — пример для тестового
        трекера, а не рекомендация для реального.
      </p>
      <div className="button-row">
        <Button onClick={() => void propose()} disabled={busy !== null}>
          {busy === "propose" ? "Проверяем профиль…" : "Использовать синтетический профиль"}
        </Button>
      </div>
      {profile ? <ProfileReport report={profile.report} version={profile.version} /> : null}
      {profile?.report.ok ? (
        <div className="button-row">
          <Button variant="primary" onClick={() => void approve()} disabled={busy !== null}>
            {busy === "approve" ? "Одобряем…" : "Одобрить профиль"}
          </Button>
        </div>
      ) : null}
      {problem ? <Problem error={problem} /> : null}
    </div>
  );
}

// --- the first sync: preview, explicit choice, confirmation ------------------------------------------------------------

function rowKey(row: TrackerPreviewRow): string {
  if (row.side === "local") return `local:${row.task_id ?? ""}`;
  if (row.side === "remote") return `remote:${row.remote_task_id ?? ""}`;
  return `link:${row.task_id ?? ""}|${row.remote_task_id ?? ""}`;
}

function rowCode(row: TrackerPreviewRow): string {
  if (row.side === "local") return row.task_key ?? row.task_id ?? "";
  if (row.side === "remote") return row.remote_code ?? row.remote_task_id ?? "";
  return `${row.task_key ?? row.task_id ?? ""} ↔ ${row.remote_code ?? row.remote_task_id ?? ""}`;
}

const SIDE_LABEL: Record<TrackerPreviewRow["side"], string> = { local: "SKH", remote: "Трекер", link: "Пара" };

function RowNote({ row }: { row: TrackerPreviewRow }) {
  if (row.action === "mapping_required") {
    const fields = (row.issues ?? []).map((i) => i.field).filter((f): f is string => Boolean(f));
    return (
      <span className="tracker-preview__note">
        причина: <code>{row.reason ?? "—"}</code>
        {fields.length ? ` (поля: ${[...new Set(fields)].join(", ")})` : ""}
      </span>
    );
  }
  if ((row.action === "skip" || row.action === "unsupported") && row.reason) {
    return <span className="tracker-preview__note">{SKIP_REASON_LABEL[row.reason] ?? row.reason}</span>;
  }
  return null;
}

function PreviewStep({ binding, onApplied }: { binding: TrackerBinding; onApplied: (result: TrackerApplyResult) => void }) {
  const id = useId();
  const [preview, setPreview] = useState<TrackerPreview | null>(null);
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set());
  const [busy, setBusy] = useState<"preview" | "apply" | null>(null);
  const [problem, setProblem] = useState<ApiError | null>(null);

  async function load() {
    setBusy("preview");
    setProblem(null);
    try {
      const next = await trackerApi.trackerPreviewInitialSync(binding.id, {});
      setPreview(next);
      setChosen(new Set()); // nothing is chosen by default
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  function toggle(key: string, on: boolean) {
    setChosen((current) => {
      const next = new Set(current);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  }

  async function apply() {
    if (!preview) return;
    const picked = preview.rows.filter((r) => r.selectable === true && chosen.has(rowKey(r)));
    setBusy("apply");
    setProblem(null);
    try {
      const result = await trackerApi.trackerApplyInitialSync(binding.id, {
        preview_id: preview.preview_id,
        fingerprint: preview.fingerprint,
        create_remote: picked.filter((r) => r.side === "local" && r.action === "create_remote" && r.task_id).map((r) => r.task_id as string),
        create_local: picked.filter((r) => r.side === "remote" && r.action === "create_local" && r.remote_task_id).map((r) => r.remote_task_id as string),
      });
      setPreview(null); // a preview is confirmed once
      setChosen(new Set());
      onApplied(result);
    } catch (err) {
      const e = toApiError(err);
      setProblem(e);
      if (e.code === "stale_preview") {
        setPreview(null);
        setChosen(new Set());
      }
    } finally {
      setBusy(null);
    }
  }

  const selectable = preview ? preview.rows.filter((r) => r.selectable === true).length : 0;
  const counts = preview ? PREVIEW_ACTION_ORDER.filter((a) => (preview.counts[a] ?? 0) > 0) : [];

  return (
    <div className="tracker-step">
      <h4 className="tracker-step__title">Шаг 3. Первая синхронизация</h4>
      <p className="muted">Профиль одобрен. Предпросмотр ничего не меняет: задачи копируются только выбранные вами и только после подтверждения.</p>
      <div className="button-row">
        <Button onClick={() => void load()} disabled={busy !== null}>
          {busy === "preview" ? "Готовим предпросмотр…" : preview ? "Обновить предпросмотр" : "Предпросмотр первой синхронизации"}
        </Button>
      </div>
      {preview ? (
        <>
          <p className="tracker-preview__counts" data-testid="tracker-preview-counts">
            {counts.length ? counts.map((a) => `${PREVIEW_ACTION_LABEL[a]}: ${preview.counts[a] ?? 0}`).join(" · ") : "Задач для первой синхронизации нет."}
          </p>
          {preview.rows.length ? (
            <div className="tracker-preview__wrap">
              <table className="data-table tracker-preview" aria-describedby={`${id}-note`}>
                <caption className="visually-hidden">Предпросмотр первой синхронизации</caption>
                <thead>
                  <tr>
                    <th scope="col">
                      <span className="visually-hidden">Выбрать</span>
                    </th>
                    <th scope="col">Где</th>
                    <th scope="col">Задача</th>
                    <th scope="col">Действие</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row) => {
                    const key = rowKey(row);
                    const can = row.selectable === true;
                    const code = rowCode(row);
                    return (
                      <tr key={key} data-row-action={row.action} className={can ? undefined : "tracker-preview__row--off"}>
                        <td>
                          <input
                            type="checkbox"
                            checked={chosen.has(key)}
                            disabled={!can || busy !== null}
                            onChange={(e) => toggle(key, e.target.checked)}
                            aria-label={`Выбрать: ${code}${row.title ? ` ${row.title}` : ""}`}
                          />
                        </td>
                        <td>{SIDE_LABEL[row.side]}</td>
                        <td className="tracker-preview__task">
                          <span className="task-mini-list__key">{code}</span> {row.title}
                          {row.demo ? <span className="tracker-tag">демо-задача</span> : null}
                          {row.same_title_as ? (
                            <span className="tracker-preview__note">совпадает название с {row.same_title_as} — связь только вручную</span>
                          ) : null}
                        </td>
                        <td>
                          {PREVIEW_ACTION_LABEL[row.action] ?? row.action}
                          <RowNote row={row} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
          <p className="muted" id={`${id}-note`}>
            {preview.note} Не выбранные задачи трекера останутся вне синхронизации. Выбрано: {chosen.size} из {selectable} доступных.
          </p>
          <div className="button-row">
            <Button variant="primary" onClick={() => void apply()} disabled={busy !== null}>
              {busy === "apply" ? "Подтверждаем…" : "Подтвердить первую синхронизацию"}
            </Button>
          </div>
        </>
      ) : null}
      {problem ? <Problem error={problem} /> : null}
    </div>
  );
}

// --- conflicts ------------------------------------------------------------------------------------------------------------

function shown(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (value === "") return "(пусто)";
  const text = typeof value === "string" ? value : typeof value === "number" || typeof value === "boolean" ? String(value) : JSON.stringify(value);
  return text.length > 160 ? `${text.slice(0, 160)}…` : text;
}

function detailCode(conflict: TrackerConflict): string | null {
  for (const key of ["code", "reason", "last_error"]) {
    const value = conflict.detail[key];
    if (typeof value === "string" && value) return value;
  }
  return null;
}

function ConflictList({ bindingId, round, onResolved }: { bindingId: string; round: number; onResolved: () => void }) {
  const [items, setItems] = useState<TrackerConflict[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(() => {
    trackerApi
      .trackerConflicts({ binding_id: bindingId, state: "open" })
      .then((next) => {
        setItems(next);
        setError(null);
      })
      .catch((err: unknown) => setError(toApiError(err)));
  }, [bindingId]);

  useEffect(load, [load, round]);

  return (
    <div className="tracker-conflicts">
      <h4 className="tracker-step__title">
        Конфликты {items ? <span className="task-section__count">{items.length}</span> : null}
      </h4>
      {error ? (
        <Problem error={error} />
      ) : !items ? (
        <p className="muted">Загружаем конфликты…</p>
      ) : items.length ? (
        <ul className="work-changes tracker-conflicts__list">
          {items.map((conflict) => (
            <ConflictItem key={conflict.id} conflict={conflict} onResolved={onResolved} />
          ))}
        </ul>
      ) : (
        <p className="muted">Открытых конфликтов нет.</p>
      )}
    </div>
  );
}

function ConflictItem({ conflict, onResolved }: { conflict: TrackerConflict; onResolved: () => void }) {
  const id = useId();
  const [busy, setBusy] = useState<TrackerResolveAction | null>(null);
  const [problem, setProblem] = useState<ApiError | null>(null);
  const [linking, setLinking] = useState(false);
  const [remoteId, setRemoteId] = useState("");
  const values = conflict.kind === "field_conflict" ? conflict.values[0] : undefined;
  const code = detailCode(conflict);

  async function resolve(action: TrackerResolveAction, remoteTaskId?: string) {
    setBusy(action);
    setProblem(null);
    try {
      await trackerApi.trackerResolveConflict(conflict.id, remoteTaskId ? { action, remote_task_id: remoteTaskId } : { action });
      onResolved(); // the list is re-read with the status
    } catch (err) {
      setProblem(toApiError(err));
    } finally {
      setBusy(null);
    }
  }

  function link(event: FormEvent) {
    event.preventDefault();
    const value = remoteId.trim();
    if (value) void resolve("link_remote", value);
  }

  return (
    <li className="work-change tracker-conflict" data-conflict-id={conflict.id} data-conflict-kind={conflict.kind}>
      <Icon name="alert" size={14} />
      <div className="work-change__body">
        <p className="work-change__head">
          <strong>{label(CONFLICT_KIND_LABEL, conflict.kind)}</strong>
          {conflict.task_key ? (
            <>
              {" · "}
              <Link to={`/tasks/${encodeURIComponent(conflict.task_key)}`} className="task-mini-list__key">
                {conflict.task_key}
              </Link>
            </>
          ) : null}
          {conflict.task_title ? ` ${conflict.task_title}` : null}
          {conflict.remote_code ? <span className="muted"> ↔ {conflict.remote_code}</span> : null}
        </p>
        {conflict.field ? (
          <p className="work-change__diff">
            <span className="work-change__field">Поле:</span> {conflict.field}
          </p>
        ) : null}
        {values ? (
          <dl className="tracker-conflict__values">
            <div>
              <dt>В SKH</dt>
              <dd>{shown(values.local)}</dd>
            </div>
            <div>
              <dt>В трекере</dt>
              <dd>{shown(values.remote)}</dd>
            </div>
            <div>
              <dt>Было общим</dt>
              <dd>{shown(values.last_common)}</dd>
            </div>
          </dl>
        ) : null}
        {code ? (
          <p className="muted work-change__reason">
            Код: <code>{code}</code>
          </p>
        ) : null}
        {conflict.kind === "schema_changed" ? (
          <p className="muted work-change__reason">Одобрите новую версию профиля — привязка возобновится.</p>
        ) : null}
        {conflict.actions.length ? (
          <div className="button-row tracker-conflict__actions">
            {conflict.actions.map((action) =>
              action === "link_remote" ? (
                <Button key={action} size="sm" onClick={() => setLinking(true)} disabled={busy !== null || linking} aria-expanded={linking}>
                  {RESOLVE_ACTION_LABEL.link_remote}
                </Button>
              ) : (
                <Button key={action} size="sm" onClick={() => void resolve(action)} disabled={busy !== null}>
                  {label(RESOLVE_ACTION_LABEL, action)}
                </Button>
              ),
            )}
          </div>
        ) : null}
        {linking ? (
          <form className="tracker-conflict__link" onSubmit={link}>
            <div className="field">
              <label htmlFor={`${id}-remote`}>Идентификатор задачи в трекере</label>
              <input id={`${id}-remote`} value={remoteId} maxLength={120} onChange={(e) => setRemoteId(e.target.value)} autoComplete="off" />
            </div>
            <div className="button-row">
              <Button type="submit" size="sm" variant="primary" disabled={busy !== null || !remoteId.trim()}>
                Связать
              </Button>
              <Button size="sm" onClick={() => setLinking(false)} disabled={busy !== null}>
                Отмена
              </Button>
            </div>
          </form>
        ) : null}
        {problem ? <Problem error={problem} /> : null}
      </div>
    </li>
  );
}

// --- the task card's labels -------------------------------------------------------------------------------------------

function badgeText(badge: TaskTrackerBadge): string {
  const state = label(SYNC_STATE_LABEL, badge.sync_state);
  return badge.remote_code ? `${badge.adapter_label}: ${badge.remote_code} · ${state}` : `${badge.adapter_label} · ${state}`;
}

/** «Тестовый трекер A: ALPHA-501 · синхронизировано» for every link of the task; nothing while there is none (or the
 *  labels cannot be read — the card works exactly as without the sync). */
export function TaskTrackerBadges({ taskId, version }: { taskId: string; version?: number }) {
  const [loaded, setLoaded] = useState<{ taskId: string; items: TaskTrackerBadge[] } | null>(null);

  useEffect(() => {
    let live = true;
    trackerApi
      .taskTracker(taskId)
      .then((items) => {
        if (live) setLoaded({ taskId, items: Array.isArray(items) ? items : [] });
      })
      .catch(() => {
        if (live) setLoaded({ taskId, items: [] });
      });
    return () => {
      live = false;
    };
  }, [taskId, version]);

  const items = loaded && loaded.taskId === taskId ? loaded.items : [];
  if (!items.length) return null;
  return (
    <ul className="tracker-badges" aria-label="Внешний трекер">
      {items.map((badge, index) => (
        <li key={`${badge.adapter_label}-${badge.remote_code ?? index}`} className={`tracker-badge tracker-badge--${badge.sync_state}`} data-sync-state={badge.sync_state}>
          {badgeText(badge)}
        </li>
      ))}
    </ul>
  );
}
