/*
 * The optional Tracker Sync extension (M11-A «Внешний трекер», FAKE_ONLY): the components it serves for the core's
 * slots. Loaded only through the dynamic import in src/extensions/registry.ts — the core never imports this folder
 * statically, so a build with VITE_SKH_EXT_TRACKER_SYNC=off has none of it.
 */
export { TrackerSheet as ProjectPanel, TaskTrackerBadges as TaskBadges } from "./TrackerPanel";
