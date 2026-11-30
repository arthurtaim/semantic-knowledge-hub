import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { lazy } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ExtensionInfo } from "../api/types";
import { ExtensionSlot } from "../extensions/ExtensionSlot";
import { FRONTEND_EXTENSIONS, type FrontendExtension } from "../extensions/registry";
import { loadExtensions, slotFills } from "../extensions/useExtensions";
// Loaded up front, so the slot's lazy import resolves at once (a negative check below is then meaningful).
import "../extensions/tracker_sync";
import { ProjectPage } from "../pages/ProjectPage";
import { mockApi, renderRoutes, type MockRoute, type RecordedCall } from "./helpers";
import { projectRoutes } from "./workFixtures";

/*
 * Optional frontend extensions (src/extensions/): a slot shows an extension only when the build includes it AND
 * GET /api/extensions says the module is installed AND lists the slot. The three backend configurations of the
 * Tracker Sync module — not installed, installed but disabled, enabled — and an older backend without the route.
 */

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

const ROUTES = { "/projects/:key": <ProjectPage /> };
const TASK_URL = "/projects/ARIS?view=list&task=ARIS-5";

function tracker(state: ExtensionInfo["state"]): ExtensionInfo {
  const on = state !== "not_installed";
  return {
    id: "tracker_sync",
    title: "Синхронизация с внешними трекерами",
    installed: on,
    enabled: state === "enabled",
    state,
    version: on ? "0.1.0" : null,
    capabilities: on ? ["project_panel", "task_badges"] : [],
    message: "",
  };
}

const extensions = (...items: ExtensionInfo[]): MockRoute => ({ path: "/api/extensions", body: { items } });

const STATUS_ENABLED = {
  enabled: true,
  mode: "fake",
  fake_only: true,
  real_tracker_connected: false,
  label: "Тестовый трекер (FAKE_ONLY)",
  message: "",
  can_manage: true,
  connections: [],
};
const STATUS_DISABLED = { ...STATUS_ENABLED, enabled: false, mode: "disabled", fake_only: false, can_manage: false };
const BADGE = {
  connection_title: "Тестовый трекер A",
  adapter_label: "Тестовый трекер A",
  fake_only: true,
  remote_code: "ALPHA-501",
  remote_url: null,
  sync_state: "linked",
  last_synced_at: null,
};

/** Any tracker endpoint answers as if the module were there: a wrongly filled slot would show up. */
const TRACKER_ROUTES: MockRoute[] = [
  { path: "/api/tracker/status", body: STATUS_ENABLED },
  { path: /^\/api\/tasks\/[^/]+\/tracker/, body: [BADGE] },
];

const trackerCalls = (calls: RecordedCall[]) => calls.filter((c) => c.url.startsWith("/api/tracker") || /^\/api\/tasks\/[^/]+\/tracker/.test(c.url));

/** The page with the task panel open; settles after GET /api/extensions has been answered. */
async function openProject(calls: RecordedCall[]) {
  renderRoutes(TASK_URL, ROUTES);
  const panel = await screen.findByRole("complementary", { name: "ARIS-5: Загрузчик" });
  await waitFor(() => expect(calls.some((c) => c.url === "/api/extensions")).toBe(true));
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
  return panel;
}

describe("extension slots on the project page and the task card", () => {
  it("(a) the module is not installed: no «Внешний трекер» button, no badges, no tracker request", async () => {
    const calls = mockApi([extensions(tracker("not_installed")), ...TRACKER_ROUTES, ...projectRoutes()]);
    const panel = await openProject(calls);
    expect(screen.getByRole("button", { name: "Задача" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Внешний трекер" })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("list", { name: "Внешний трекер" })).not.toBeInTheDocument();
    expect(trackerCalls(calls)).toEqual([]);
  });

  it("(b) installed but disabled: the button opens the sheet with the module's own «выключена» state", async () => {
    const user = userEvent.setup();
    const calls = mockApi([
      extensions(tracker("disabled")),
      { path: "/api/tracker/status", body: STATUS_DISABLED },
      { path: /^\/api\/tasks\/[^/]+\/tracker/, status: 503, body: { code: "feature_unavailable", message: "Синхронизация выключена.", request_id: "t" } },
      ...projectRoutes(),
    ]);
    const panel = await openProject(calls);
    await user.click(await screen.findByRole("button", { name: "Внешний трекер" }));
    const sheet = await screen.findByRole("dialog", { name: "Внешний трекер" });
    expect(await within(sheet).findByText("Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled).")).toBeInTheDocument();
    expect(within(sheet).queryByText(/FAKE_ONLY/)).not.toBeInTheDocument();
    // the card asked for its labels (the module serves `task_badges`), got 503 and shows none
    expect(within(panel).queryByRole("list", { name: "Внешний трекер" })).not.toBeInTheDocument();
    expect(within(panel).getByRole("heading", { name: "ARIS-5: Загрузчик" })).toBeInTheDocument();
  });

  it("(c) installed and enabled: the button, the FAKE_ONLY sheet and the card's labels as before; one extensions request", async () => {
    const user = userEvent.setup();
    const calls = mockApi([extensions(tracker("enabled")), ...TRACKER_ROUTES, { path: /^\/api\/tracker\/conflicts/, body: [] }, ...projectRoutes()]);
    renderRoutes(TASK_URL, ROUTES);
    const panel = await screen.findByRole("complementary", { name: "ARIS-5: Загрузчик" });
    expect(await within(panel).findByText("Тестовый трекер A: ALPHA-501 · синхронизировано")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Внешний трекер" }));
    const sheet = await screen.findByRole("dialog", { name: "Внешний трекер" });
    expect(await within(sheet).findByText("Тестовый трекер (FAKE_ONLY). Реальный внешний трекер не подключён.")).toBeInTheDocument();
    expect(within(sheet).getByRole("heading", { name: "Подключить тестовый трекер" })).toBeInTheDocument();
    expect(sheet).toHaveAttribute("id", "tracker-panel");
    expect(calls.filter((c) => c.url === "/api/extensions")).toHaveLength(1);
  });

  it("(d) an older backend without GET /api/extensions (404): treated as not installed, the page works", async () => {
    // `/api/extensions` is not mocked: the test API answers 404.
    const calls = mockApi([...TRACKER_ROUTES, ...projectRoutes()]);
    const panel = await openProject(calls);
    expect(within(panel).getByRole("heading", { name: "ARIS-5: Загрузчик" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Внешний трекер" })).not.toBeInTheDocument();
    expect(trackerCalls(calls)).toEqual([]);
  });

  it("(d) a failed request (network) is treated as no extensions; the page works and a later slot asks again", async () => {
    const calls = mockApi([
      { path: "/api/extensions", respond: () => Promise.reject(new TypeError("Failed to fetch")) },
      ...TRACKER_ROUTES,
      ...projectRoutes(),
    ]);
    const panel = await openProject(calls);
    expect(within(panel).getByRole("heading", { name: "ARIS-5: Загрузчик" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Задача" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Внешний трекер" })).not.toBeInTheDocument();
    expect(trackerCalls(calls)).toEqual([]);
    const asked = calls.filter((c) => c.url === "/api/extensions").length;
    await expect(loadExtensions()).resolves.toEqual([]);
    expect(calls.filter((c) => c.url === "/api/extensions").length).toBe(asked + 1); // not remembered
  });
});

describe("the extension registry", () => {
  it("fills a slot only for an installed module that lists the slot", () => {
    expect(slotFills("task_badges", [tracker("enabled")]).map((f) => f.id)).toEqual(["tracker_sync"]);
    expect(slotFills("project_panel", [tracker("disabled")]).map((f) => [f.id, f.label])).toEqual([["tracker_sync", "Внешний трекер"]]);
    expect(slotFills("project_panel", [{ ...tracker("error") }]).map((f) => f.id)).toEqual(["tracker_sync"]);
    expect(slotFills("task_badges", [tracker("not_installed")])).toEqual([]);
    expect(slotFills("task_badges", [{ ...tracker("enabled"), capabilities: ["project_panel"] }])).toEqual([]);
    expect(slotFills("task_badges", [{ ...tracker("enabled"), id: "unknown_module" }])).toEqual([]);
    expect(slotFills("task_badges", [])).toEqual([]);
  });

  it("a 404 is remembered (no second request); malformed items are ignored", async () => {
    const calls = mockApi([]);
    await expect(loadExtensions()).resolves.toEqual([]);
    await expect(loadExtensions()).resolves.toEqual([]);
    expect(calls.filter((c) => c.url === "/api/extensions")).toHaveLength(1);
  });

  it("includes Tracker Sync by default and leaves it out with VITE_SKH_EXT_TRACKER_SYNC=off", async () => {
    expect(FRONTEND_EXTENSIONS.map((e) => e.id)).toEqual(["tracker_sync"]);
    vi.stubEnv("VITE_SKH_EXT_TRACKER_SYNC", "off");
    vi.resetModules();
    const { FRONTEND_EXTENSIONS: withoutTracker } = await import("../extensions/registry");
    expect(withoutTracker).toEqual([]);
  });

  it("a fill that fails to load is hidden and reported; the rest of the page stays", async () => {
    const broken: FrontendExtension = {
      id: "broken_module",
      slots: { task_badges: { Component: lazy(() => Promise.reject(new Error("chunk failed"))) } },
    };
    (FRONTEND_EXTENSIONS as FrontendExtension[]).push(broken);
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      mockApi([extensions({ ...tracker("enabled"), id: "broken_module", capabilities: ["task_badges"] })]);
      const onError = vi.fn();
      render(
        <div>
          <p>Карточка задачи</p>
          <ExtensionSlot name="task_badges" props={{ taskId: "t5" }} onError={onError} />
        </div>,
      );
      await waitFor(() => expect(onError).toHaveBeenCalledWith("broken_module"));
      expect(screen.getByText("Карточка задачи")).toBeInTheDocument();
    } finally {
      (FRONTEND_EXTENSIONS as FrontendExtension[]).splice(FRONTEND_EXTENSIONS.indexOf(broken), 1);
    }
  });
});
