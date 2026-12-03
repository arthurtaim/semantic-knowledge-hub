import { lazy, type ComponentType, type LazyExoticComponent } from "react";
import type { WorkProject } from "../api/types";
import type { IconName } from "../components/ui/Icon";

/*
 * Optional frontend extensions: a static allowlist of the extensions this build knows, each with lazily loaded
 * components for the core's slots. A slot shows an extension's component only when the build includes the extension
 * AND GET /api/extensions says the backend module is installed AND lists that slot in its `capabilities`
 * (src/extensions/useExtensions.ts). Otherwise nothing renders and nothing of the extension is requested.
 *
 * Build profile: every extension is registered behind a literal `import.meta.env.VITE_SKH_EXT_<ID>` condition that
 * Vite replaces at build time; with the value "off" the branch is dead, Rollup drops it together with its dynamic
 * import, and the extension's chunk (code, strings and CSS) is not emitted at all.
 */

/** The props each core slot hands to an extension's component — the whole contract between the core and an extension. */
export interface ExtensionSlotProps {
  /** A sheet on the project page, opened from the extension's own toolbar button (`label`, `icon`). */
  project_panel: { project: Pick<WorkProject, "id" | "key">; onClose: () => void; onChanged?: () => void };
  /** Labels in the header of the task card (panel and task page). */
  task_badges: { taskId: string; version?: number };
}

export type ExtensionSlotName = keyof ExtensionSlotProps;

export interface SlotComponent<S extends ExtensionSlotName> {
  Component: LazyExoticComponent<ComponentType<ExtensionSlotProps[S]>>;
}

export interface PanelSlotComponent extends SlotComponent<"project_panel"> {
  /** The toolbar button that opens the panel (the core draws it like its own buttons). */
  label: string;
  icon: IconName;
}

export interface ExtensionSlots {
  project_panel?: PanelSlotComponent;
  task_badges?: SlotComponent<"task_badges">;
}

export interface FrontendExtension {
  /** The module id in GET /api/extensions. */
  id: string;
  slots: ExtensionSlots;
}

const extensions: FrontendExtension[] = [];

// Tracker Sync (M11-A «Внешний трекер», FAKE_ONLY). Leave it out with VITE_SKH_EXT_TRACKER_SYNC=off at build time.
if (import.meta.env.VITE_SKH_EXT_TRACKER_SYNC !== "off") {
  extensions.push({
    id: "tracker_sync",
    slots: {
      project_panel: {
        label: "Внешний трекер",
        icon: "integrations",
        Component: lazy(() => import("./tracker_sync").then((module) => ({ default: module.ProjectPanel }))),
      },
      task_badges: {
        Component: lazy(() => import("./tracker_sync").then((module) => ({ default: module.TaskBadges }))),
      },
    },
  });
}

/** The extensions included in this build. */
export const FRONTEND_EXTENSIONS: readonly FrontendExtension[] = extensions;
