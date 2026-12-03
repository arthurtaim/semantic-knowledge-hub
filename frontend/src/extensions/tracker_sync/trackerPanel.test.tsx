import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ExtensionInfo } from "../../api/types";
import { mockApi, renderAt, renderRoutes, type MockRoute } from "../../__tests__/helpers";
import { projectRoutes } from "../../__tests__/workFixtures";
import { ProjectPage } from "../../pages/ProjectPage";
import { TrackerPanel } from "./TrackerPanel";
import type {
  TaskTrackerBadge,
  TrackerBinding,
  TrackerConflict,
  TrackerConnection,
  TrackerDiscovery,
  TrackerPreview,
  TrackerStatus,
  TrackerUnitType,
} from "./types";

/* M11-A «Внешний трекер» (FAKE_ONLY): the sheet of the project page, the connect steps, the first-sync preview where
 * nothing is chosen by default, conflict decisions and the task card's labels. Synthetic data only. */

afterEach(() => {
  vi.restoreAllMocks();
});

const PROJECT = { id: "p1", key: "ARIS" };

/** GET /api/extensions: the Tracker Sync module installed (TRACKER_SYNC=fake → enabled, disabled → disabled). */
function installed(state: "enabled" | "disabled"): MockRoute {
  const item: ExtensionInfo = {
    id: "tracker_sync",
    title: "Синхронизация с внешними трекерами",
    installed: true,
    enabled: state === "enabled",
    state,
    version: "0.1.0",
    capabilities: ["project_panel", "task_badges"],
    message: "",
  };
  return { path: "/api/extensions", body: { items: [item] } };
}
const ROUTES = { "/projects/:key": <ProjectPage /> };

const DISABLED: TrackerStatus = {
  enabled: false,
  mode: "disabled",
  fake_only: false,
  real_tracker_connected: false,
  label: "Синхронизация выключена",
  message: "Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled). Реальный трекер не подключён.",
  can_manage: false,
  connections: [],
};

function binding(overrides: Partial<TrackerBinding> = {}): TrackerBinding {
  return {
    id: "b1",
    project_id: "p1",
    project_key: "ARIS",
    remote_space_id: "sp-alpha",
    direction: "bidirectional",
    state: "active",
    pause_reason: null,
    create_unit_type_id: "Task",
    auto_export_new: true,
    auto_import_new: true,
    activated_at: "2026-11-30T10:00:00Z",
    profiles: [{ unit_type_id: "Task", version: 1, state: "approved" }],
    links: 2,
    ...overrides,
  };
}

function connection(bindings: TrackerBinding[], overrides: Partial<TrackerConnection> = {}): TrackerConnection {
  return {
    id: "c1",
    title: "Тестовый трекер A",
    adapter_id: "fake_a",
    adapter_label: "Тестовый трекер A",
    kind: "fake",
    fake_only: true,
    mode: "fake_write",
    state: "active",
    pause_reason: null,
    last_sync_at: null,
    queue_depth: 3,
    open_conflicts: 2,
    bindings,
    ...overrides,
  };
}

function status(connections: TrackerConnection[], overrides: Partial<TrackerStatus> = {}): TrackerStatus {
  return {
    enabled: true,
    mode: "fake",
    fake_only: true,
    label: "Тестовый трекер (FAKE_ONLY)",
    real_tracker_connected: false,
    message: "Синхронизация проверяется на тестовых трекерах; реальный внешний трекер не подключён.",
    can_manage: true,
    connections,
    ...overrides,
  };
}

function unitType(id: string, template: boolean): TrackerUnitType {
  return {
    id,
    title: id,
    schema_version: "1",
    required_on_create: ["summary"],
    fields: [],
    states: ["NEW", "DONE"],
    initial_state: "NEW",
    actions: [],
    template_available: template,
  };
}

const DISCOVERY: TrackerDiscovery = {
  connection_id: "c2",
  fake_only: true,
  capabilities: {},
  spaces: [
    { id: "qa-space-01", code: "QAX", title: "Synthetic QA space", unit_types: [unitType("ChangeRequest", true), unitType("Incident", false)] },
    { id: "qa-space-02", code: "QAY", title: "Synthetic QA 2", unit_types: [unitType("ChangeRequest", true)] },
  ],
};

const PREVIEW: TrackerPreview = {
  preview_id: "pv1",
  fingerprint: "fp1",
  counts: { create_local: 1, mapping_required: 1, create_remote: 2, skip: 1 },
  rows: [
    { side: "remote", remote_task_id: "r1", remote_code: "ALPHA-501", unit_type_id: "Task", title: "Загрузчик", same_title_as: "ARIS-5", action: "create_local", reason: null, selectable: true },
    { side: "remote", remote_task_id: "r2", remote_code: "ALPHA-502", unit_type_id: "Bug", title: "Ошибка выгрузки", action: "mapping_required", reason: "unknown_unit_type" },
    { side: "local", task_id: "t1", task_key: "ARIS-1", title: "Задача из демо-сида", demo: true, action: "create_remote", reason: "demo_task", selectable: true },
    { side: "local", task_id: "t2", task_key: "ARIS-2", title: "Новая задача", demo: false, action: "create_remote", reason: null, selectable: true },
    { side: "local", task_id: "t3", task_key: "ARIS-3", title: "Уже связана", demo: false, action: "skip", reason: "already_linked" },
  ],
  note: "Ничего не копируется без явного выбора строк и подтверждения.",
};

function conflict(overrides: Partial<TrackerConflict> & { id: string; kind: string }): TrackerConflict {
  return {
    state: "open",
    field: null,
    values: [],
    detail: {},
    task_id: "t5",
    task_key: "ARIS-5",
    task_title: "Загрузчик",
    remote_task_id: "501",
    remote_code: "ALPHA-501",
    binding_id: "b1",
    connection_id: "c1",
    created_at: "2026-11-30T10:00:00Z",
    resolved_by: null,
    resolved_at: null,
    resolution: null,
    actions: [],
    ...overrides,
  };
}

const CONFLICTS: TrackerConflict[] = [
  conflict({
    id: "k1",
    kind: "field_conflict",
    field: "priority",
    values: [{ field: "priority", last_common: "medium", local: "high", remote: "L", remote_as_local: "low" }],
    detail: { reason: "manual_link_no_common_history" },
    actions: ["keep_local", "keep_remote", "dismiss"],
  }),
  conflict({ id: "k2", kind: "remote_create_uncertain", detail: { code: "timeout" }, actions: ["link_remote", "confirm_not_created"] }),
];

/** A draft binding with an approved profile: the panel offers the first-sync preview. */
async function openPreview(onApply?: () => void) {
  let current = status([connection([binding({ state: "draft", activated_at: null, links: 0 })], { open_conflicts: 0, queue_depth: 0 })]);
  const calls = mockApi([
    { path: "/api/tracker/status", body: () => current },
    { path: /^\/api\/tracker\/conflicts\?/, body: [] },
    { method: "POST", path: "/api/tracker/bindings/b1/initial-sync/preview", body: PREVIEW },
    {
      method: "POST",
      path: "/api/tracker/bindings/b1/initial-sync/apply",
      body: () => {
        current = status([connection([binding()], { queue_depth: 1, open_conflicts: 0 })]);
        onApply?.();
        return { binding_id: "b1", state: "active", create_remote: 1, create_local: 1, link_existing: 0, ignored_remote: 1 };
      },
    },
  ]);
  const user = userEvent.setup();
  renderAt("/projects/ARIS", "/projects/:key", <TrackerPanel project={PROJECT} />);
  await user.click(await screen.findByRole("button", { name: "Предпросмотр первой синхронизации" }));
  await screen.findByRole("table", { name: "Предпросмотр первой синхронизации" });
  return { calls, user };
}

describe("«Внешний трекер» (M11-A, FAKE_ONLY)", () => {
  it("is reached from the project toolbar; while TRACKER_SYNC=disabled it says so and nothing else", async () => {
    const user = userEvent.setup();
    mockApi([installed("disabled"), { path: "/api/tracker/status", body: DISABLED }, ...projectRoutes()]);
    renderRoutes("/projects/ARIS?view=list", ROUTES);
    await user.click(await screen.findByRole("button", { name: "Внешний трекер" }));
    const sheet = await screen.findByRole("dialog", { name: "Внешний трекер" });
    expect(await within(sheet).findByText("Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled).")).toBeInTheDocument();
    expect(within(sheet).queryByText(/FAKE_ONLY/)).not.toBeInTheDocument();
    expect(within(sheet).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Закрыть: Внешний трекер"]);
  });

  it("shows the FAKE_ONLY banner and connects a test tracker: connection → discovery → binding → synthetic profile → approve", async () => {
    const user = userEvent.setup();
    const draft = binding({ id: "b2", remote_space_id: "qa-space-01", create_unit_type_id: "ChangeRequest", state: "draft", profiles: [], links: 0, activated_at: null });
    const fakeB = { id: "c2", adapter_id: "fake_b", adapter_label: "Тестовый трекер B", open_conflicts: 0, queue_depth: 0 };
    let current = status([]);
    const calls = mockApi([
      { path: "/api/tracker/status", body: () => current },
      { path: /^\/api\/tracker\/conflicts\?/, body: [] },
      { method: "POST", path: "/api/tracker/connections", status: 201, body: { id: "c2", title: "Тестовый трекер B", adapter_id: "fake_b", fake_only: true } },
      { path: "/api/tracker/connections/c2/discovery", body: DISCOVERY },
      {
        method: "POST",
        path: "/api/tracker/bindings",
        status: 201,
        body: () => {
          current = status([connection([draft], fakeB)]);
          return { id: "b2", state: "draft", project_key: "ARIS" };
        },
      },
      {
        method: "POST",
        path: "/api/tracker/bindings/b2/profiles",
        status: 201,
        body: {
          id: "pr1",
          version: 1,
          state: "draft",
          unit_type_id: "ChangeRequest",
          report: { ok: true, errors: [], warnings: ["assignee: исполнитель не сопоставлен"], lossiness: ["status: QUEUED, BACKLOG → todo (обратное направление неоднозначно)"] },
          profile: {},
        },
      },
      {
        method: "POST",
        path: "/api/tracker/profiles/pr1/approve",
        body: () => {
          current = status([connection([{ ...draft, profiles: [{ unit_type_id: "ChangeRequest", version: 1, state: "approved" }] }], fakeB)]);
          return { id: "pr1", state: "approved", binding_state: "draft", report: { ok: true, errors: [], warnings: [], lossiness: [] } };
        },
      },
    ]);
    renderAt("/projects/ARIS", "/projects/:key", <TrackerPanel project={PROJECT} />);

    const banner = await screen.findByText("Тестовый трекер (FAKE_ONLY). Реальный внешний трекер не подключён.");
    expect(banner).toHaveTextContent("FAKE_ONLY");
    expect(banner).toHaveTextContent("не подключён");
    expect(screen.getByRole("heading", { name: "Подключить тестовый трекер" })).toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: "Тестовый трекер B" }));
    await user.click(screen.getByRole("button", { name: "Создать подключение" }));
    expect(calls.find((c) => c.method === "POST" && c.url === "/api/tracker/connections")?.body).toEqual({ adapter_id: "fake_b" });
    expect(await screen.findByLabelText("Пространство трекера")).toHaveValue("qa-space-01");
    expect(screen.getByLabelText("Тип задач для новых задач")).toHaveValue("ChangeRequest");
    expect(screen.getByRole("option", { name: "Incident — нет синтетического профиля" })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText("Направление"), "outbound_only");
    await user.click(screen.getByRole("button", { name: "Создать привязку" }));
    expect(calls.find((c) => c.method === "POST" && c.url === "/api/tracker/bindings")?.body).toEqual({
      connection_id: "c2",
      project_id: "p1",
      remote_space_id: "qa-space-01",
      create_unit_type_id: "ChangeRequest",
      direction: "outbound_only",
    });

    await user.click(await screen.findByRole("button", { name: "Использовать синтетический профиль" }));
    expect(calls.find((c) => c.url === "/api/tracker/bindings/b2/profiles")?.body).toEqual({ unit_type_id: "ChangeRequest", template: true });
    expect(await screen.findByText("assignee: исполнитель не сопоставлен")).toBeInTheDocument();
    expect(screen.getByText("status: QUEUED, BACKLOG → todo (обратное направление неоднозначно)")).toBeInTheDocument();
    expect(screen.getByText("Ошибок нет.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Одобрить профиль" }));
    expect(await screen.findByRole("button", { name: "Предпросмотр первой синхронизации" })).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/tracker/profiles/pr1/approve")).toBe(true);
    expect(screen.getByText("черновик")).toBeInTheDocument();
    expect(screen.getByText("версия 1 (ChangeRequest)")).toBeInTheDocument();
  });

  it("the preview starts with nothing chosen; demo rows are labelled, mapping_required rows are disabled with the reason", async () => {
    await openPreview();
    expect(screen.getByTestId("tracker-preview-counts")).toHaveTextContent("Создать в трекере: 2 · Создать в SKH: 1 · Нужно сопоставление: 1 · Пропустить: 1");
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(5);
    for (const box of boxes) expect(box).not.toBeChecked();

    const demo = screen.getByRole("checkbox", { name: "Выбрать: ARIS-1 Задача из демо-сида" });
    expect(demo).toBeEnabled();
    expect(demo.closest("tr")).toHaveTextContent("демо-задача");
    const unmapped = screen.getByRole("checkbox", { name: "Выбрать: ALPHA-502 Ошибка выгрузки" });
    expect(unmapped).toBeDisabled();
    expect(unmapped.closest("tr")).toHaveTextContent("Нужно сопоставление");
    expect(unmapped.closest("tr")).toHaveTextContent("unknown_unit_type");
    expect(screen.getByRole("checkbox", { name: "Выбрать: ARIS-3 Уже связана" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Выбрать: ALPHA-501 Загрузчик" }).closest("tr")).toHaveTextContent(
      "совпадает название с ARIS-5 — связь только вручную",
    );
  });

  it("confirming sends the preview id, its fingerprint and ONLY the checked rows", async () => {
    const { calls, user } = await openPreview();
    await user.click(screen.getByRole("checkbox", { name: "Выбрать: ARIS-2 Новая задача" }));
    await user.click(screen.getByRole("checkbox", { name: "Выбрать: ALPHA-501 Загрузчик" }));
    await user.click(screen.getByRole("checkbox", { name: "Выбрать: ARIS-1 Задача из демо-сида" }));
    await user.click(screen.getByRole("checkbox", { name: "Выбрать: ARIS-1 Задача из демо-сида" })); // unchecked again
    await user.click(screen.getByRole("button", { name: "Подтвердить первую синхронизацию" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/tracker/bindings/b1/initial-sync/apply")).toBe(true));
    expect(calls.find((c) => c.url === "/api/tracker/bindings/b1/initial-sync/apply")?.body).toEqual({
      preview_id: "pv1",
      fingerprint: "fp1",
      create_remote: ["t2"],
      create_local: ["r1"],
    });
    expect(await screen.findByText(/Первая синхронизация подтверждена/)).toBeInTheDocument();
    expect(await screen.findByText("работает")).toBeInTheDocument();
  });

  it("shows an active binding and its conflicts; every decision button posts its action (link_remote asks for the id)", async () => {
    const user = userEvent.setup();
    const calls = mockApi([
      { path: "/api/tracker/status", body: status([connection([binding()])]) },
      { path: "/api/tracker/conflicts?binding_id=b1&state=open", body: CONFLICTS },
      { method: "POST", path: "/api/tracker/conflicts/k1/resolve", body: { id: "k1", state: "resolved", action: "keep_remote" } },
      { method: "POST", path: "/api/tracker/conflicts/k2/resolve", body: { id: "k2", state: "resolved", action: "link_remote" } },
    ]);
    renderAt("/projects/ARIS", "/projects/:key", <TrackerPanel project={PROJECT} />);

    const card = (await screen.findByRole("heading", { name: "Тестовый трекер A · пространство sp-alpha" })).closest("section") as HTMLElement;
    expect(within(card).getByText("работает")).toBeInTheDocument();
    expect(within(card).getByText("в обе стороны")).toBeInTheDocument();
    expect(within(card).getByText("версия 1 (Task)")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Синхронизировать сейчас" })).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Приостановить" })).toBeInTheDocument();

    const field = (await screen.findByText("Изменено с обеих сторон")).closest("li") as HTMLElement;
    expect(field).toHaveTextContent("ARIS-5");
    expect(field).toHaveTextContent("Поле: priority");
    const values = within(field).getByText("В SKH").closest("dl") as HTMLElement;
    expect(values).toHaveTextContent("В SKHhigh");
    expect(values).toHaveTextContent("В трекереL");
    expect(values).toHaveTextContent("Было общимmedium");
    expect(within(field).getAllByRole("button").map((b) => b.textContent)).toEqual(["Оставить значение SKH", "Взять значение трекера", "Оставить как есть"]);
    await user.click(within(field).getByRole("button", { name: "Взять значение трекера" }));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/tracker/conflicts/k1/resolve")?.body).toEqual({ action: "keep_remote" }));

    const uncertain = screen.getByText("Неизвестен результат создания").closest("li") as HTMLElement;
    expect(within(uncertain).getByRole("button", { name: "Подтвердить: не создано" })).toBeInTheDocument();
    await user.click(within(uncertain).getByRole("button", { name: "Связать с задачей трекера…" }));
    await user.type(within(uncertain).getByLabelText("Идентификатор задачи в трекере"), "777");
    await user.click(within(uncertain).getByRole("button", { name: "Связать" }));
    await waitFor(() =>
      expect(calls.find((c) => c.url === "/api/tracker/conflicts/k2/resolve")?.body).toEqual({ action: "link_remote", remote_task_id: "777" }),
    );
    expect(document.body.textContent).not.toMatch(/SberTrack/i);
  });
});

describe("the task card's tracker label", () => {
  const BADGE: TaskTrackerBadge = {
    connection_title: "Тестовый трекер A",
    adapter_label: "Тестовый трекер A",
    fake_only: true,
    remote_code: "ALPHA-501",
    remote_url: null,
    sync_state: "linked",
    last_synced_at: "2026-11-30T10:00:00Z",
  };

  async function openTask(badges: TaskTrackerBadge[]) {
    const calls = mockApi([installed("enabled"), { path: "/api/tasks/t5/tracker", body: badges }, ...projectRoutes()]);
    renderRoutes("/projects/ARIS?view=list&task=ARIS-5", ROUTES);
    const panel = await screen.findByRole("complementary", { name: "ARIS-5: Загрузчик" });
    await waitFor(() => expect(calls.some((c) => c.url === "/api/tasks/t5/tracker")).toBe(true));
    return panel;
  }

  it("shows the adapter label, the remote code and the sync state", async () => {
    const panel = await openTask([BADGE, { ...BADGE, remote_code: "ALPHA-502", sync_state: "conflict" }]);
    expect(await within(panel).findByText("Тестовый трекер A: ALPHA-501 · синхронизировано")).toBeInTheDocument();
    expect(within(panel).getByText("Тестовый трекер A: ALPHA-502 · конфликт")).toBeInTheDocument();
    expect(panel.textContent).not.toMatch(/SberTrack/i);
  });

  it("renders nothing for an empty list", async () => {
    const panel = await openTask([]);
    await act(async () => Promise.resolve());
    expect(within(panel).queryByRole("list", { name: "Внешний трекер" })).not.toBeInTheDocument();
    expect(panel.textContent).not.toMatch(/Тестовый трекер/);
  });
});
