import { query, request, seg } from "../../api/client";
import type {
  TaskTrackerBadge,
  TrackerApplyRequest,
  TrackerApplyResult,
  TrackerBindingCreate,
  TrackerBindingCreated,
  TrackerConflict,
  TrackerConnectionCreate,
  TrackerConnectionCreated,
  TrackerDiscovery,
  TrackerHistoryEvent,
  TrackerLink,
  TrackerPreview,
  TrackerPreviewRequest,
  TrackerProfile,
  TrackerProfileApproved,
  TrackerProfileCreate,
  TrackerResolveRequest,
  TrackerResolveResult,
  TrackerStateChange,
  TrackerStateResult,
  TrackerStatus,
  TrackerTickReport,
} from "./types";

const json = (value: unknown): string => JSON.stringify(value);

/*
 * M11: external task-tracker sync (FAKE_ONLY in M11-A) — the optional Tracker Sync extension's routes, called through
 * the core request helper. The core never calls them: only this extension's components do, and only when
 * GET /api/extensions says the module is installed. Status and task badges are readable wherever tasks are; the rest
 * are operator actions (403 forbidden otherwise) and answer 503 feature_unavailable while TRACKER_SYNC=disabled.
 * Errors: 409 conflict|stale_preview|stale_profile (details.reason), 422 invalid_space|invalid_unit_type|no_template|
 * invalid_profile|profile_invalid (details.errors)|invalid_selection|invalid_action, 502 tracker_error (the synthetic
 * tracker refused; details.code).
 */
export const trackerApi = {
  /** `{enabled: false, mode: "disabled", …}` while the sync is off (never an error). */
  trackerStatus: () => request<TrackerStatus>("/tracker/status"),
  trackerCreateConnection: (payload: TrackerConnectionCreate) =>
    request<TrackerConnectionCreated>("/tracker/connections", { method: "POST", body: json(payload) }),
  /** Spaces, unit types, schemas and workflows of the (synthetic) tracker; writes nothing. */
  trackerDiscovery: (connectionId: string) => request<TrackerDiscovery>(`/tracker/connections/${seg(connectionId)}/discovery`),
  trackerSetConnectionState: (connectionId: string, state: TrackerStateChange) =>
    request<TrackerStateResult>(`/tracker/connections/${seg(connectionId)}/state`, { method: "POST", body: json({ state }) }),
  /** One sync tick now (outbound and inbound); `acquired: false` when another worker holds the lease. */
  trackerSyncNow: (connectionId: string) =>
    request<TrackerTickReport>(`/tracker/connections/${seg(connectionId)}/sync`, { method: "POST", timeoutMs: 120_000 }),
  /** A new binding is a `draft`: it syncs nothing until a profile is approved and the initial sync is confirmed. */
  trackerCreateBinding: (payload: TrackerBindingCreate) =>
    request<TrackerBindingCreated>("/tracker/bindings", { method: "POST", body: json(payload) }),
  /** Pause / resume (only an operator-paused binding resumes here) / disable. */
  trackerSetBindingState: (bindingId: string, state: TrackerStateChange) =>
    request<TrackerStateResult>(`/tracker/bindings/${seg(bindingId)}/state`, { method: "POST", body: json({ state }) }),
  /** A DRAFT profile version with its validation report (errors, warnings, lossiness). */
  trackerProposeProfile: (bindingId: string, payload: TrackerProfileCreate) =>
    request<TrackerProfile>(`/tracker/bindings/${seg(bindingId)}/profiles`, { method: "POST", body: json(payload) }),
  /** Re-validated against the CURRENT remote schema; 409 stale_profile when it changed since the draft. */
  trackerApproveProfile: (profileId: string) =>
    request<TrackerProfileApproved>(`/tracker/profiles/${seg(profileId)}/approve`, { method: "POST" }),
  /** What the first sync would do; writes nothing but the stored preview. */
  trackerPreviewInitialSync: (bindingId: string, payload: TrackerPreviewRequest = {}) =>
    request<TrackerPreview>(`/tracker/bindings/${seg(bindingId)}/initial-sync/preview`, { method: "POST", body: json(payload) }),
  /** Only the explicitly chosen rows; everything else stays outside the sync. 409 stale_preview → preview again. */
  trackerApplyInitialSync: (bindingId: string, payload: TrackerApplyRequest) =>
    request<TrackerApplyResult>(`/tracker/bindings/${seg(bindingId)}/initial-sync/apply`, { method: "POST", body: json(payload) }),
  trackerBindingLinks: (bindingId: string) => request<TrackerLink[]>(`/tracker/bindings/${seg(bindingId)}/links`),
  trackerConflicts: (params: { binding_id?: string; state?: "open" | "resolved" | "dismissed" } = {}) =>
    request<TrackerConflict[]>(`/tracker/conflicts${query({ binding_id: params.binding_id, state: params.state })}`),
  trackerResolveConflict: (conflictId: string, payload: TrackerResolveRequest) =>
    request<TrackerResolveResult>(`/tracker/conflicts/${seg(conflictId)}/resolve`, { method: "POST", body: json(payload) }),
  /** The task card's external labels; `[]` while the sync is off. */
  taskTracker: (taskId: string) => request<TaskTrackerBadge[]>(`/tasks/${seg(taskId)}/tracker`),
  taskTrackerHistory: (taskId: string) => request<TrackerHistoryEvent[]>(`/tasks/${seg(taskId)}/tracker/history`),
};
