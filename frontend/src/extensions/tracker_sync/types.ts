// --- M11: synchronisation with an external task tracker (FAKE_ONLY in M11-A; backend/app/api/tracker.py) -----------
// The optional Tracker Sync extension's own types (moved out of the core `api/types.ts`). Status and the task card's
// badges are readable wherever tasks are; every other route is an operator action and answers 503
// `feature_unavailable` while TRACKER_SYNC=disabled. Without the module installed the routes do not exist (404).
// No real tracker is connected in M11-A.

export type TrackerAdapterId = "fake_a" | "fake_b";
export type TrackerDirection = "bidirectional" | "inbound_only" | "outbound_only";
export type TrackerBindingState = "draft" | "active" | "paused" | "paused_schema_changed" | "disabled";
/** What a person may set through the state endpoints (the first activation goes through the preview). */
export type TrackerStateChange = "active" | "paused" | "disabled";

export interface TrackerProfileRef {
  unit_type_id: string;
  version: number;
  state: string; // draft | approved | superseded
}

export interface TrackerBinding {
  id: string;
  project_id: string;
  project_key: string | null;
  remote_space_id: string;
  direction: TrackerDirection;
  state: TrackerBindingState;
  pause_reason: string | null;
  create_unit_type_id: string;
  auto_export_new: boolean;
  auto_import_new: boolean;
  activated_at: string | null;
  profiles: TrackerProfileRef[];
  /** The number of linked tasks. */
  links: number;
}

export interface TrackerConnection {
  id: string;
  /** Free text set at creation — the UI shows `adapter_label` instead. */
  title: string;
  adapter_id: string;
  adapter_label: string;
  kind: string;
  fake_only: boolean;
  mode: string;
  state: string;
  pause_reason: string | null;
  last_sync_at: string | null;
  queue_depth: number;
  open_conflicts: number;
  /** Unfinished multi-task groups (AI plan, Gantt, change-set, initial export) — checked as a whole first. */
  groups?: TrackerGroup[];
  bindings: TrackerBinding[];
}

export interface TrackerGroup {
  group_key: string;
  total: number;
  completed: number;
  blocked: number;
  waiting: number;
  since: string;
}

export interface TrackerStatus {
  enabled: boolean;
  mode: "disabled" | "fake";
  fake_only: boolean;
  /** Always false in M11-A. */
  real_tracker_connected: boolean;
  label: string;
  message: string;
  can_manage: boolean;
  connections: TrackerConnection[];
}

export interface TrackerConnectionCreate {
  adapter_id: TrackerAdapterId;
  title?: string;
}

export interface TrackerConnectionCreated {
  id: string;
  title: string;
  adapter_id: TrackerAdapterId;
  fake_only: boolean;
}

export interface TrackerRemoteField {
  name: string;
  type: string;
  required_on_create: boolean;
  max_length: number | null;
  values: string[];
  read_only: boolean;
}

export interface TrackerUnitType {
  id: string;
  title: string;
  schema_version: string;
  required_on_create: string[];
  fields: TrackerRemoteField[];
  states: string[];
  initial_state: string;
  actions: { code: string; from: string; to: string; required_fields: string[] }[];
  /** A synthetic FAKE_ONLY mapping profile exists for this unit type. */
  template_available: boolean;
}

export interface TrackerSpace {
  id: string;
  code: string;
  title: string;
  unit_types: TrackerUnitType[];
}

export interface TrackerDiscovery {
  connection_id: string;
  fake_only: boolean;
  capabilities: Record<string, unknown>;
  spaces: TrackerSpace[];
}

export interface TrackerBindingCreate {
  connection_id: string;
  /** The project id or key. */
  project_id: string;
  remote_space_id: string;
  direction?: TrackerDirection;
  create_unit_type_id: string;
  auto_export_new?: boolean;
  auto_import_new?: boolean;
}

export interface TrackerBindingCreated {
  id: string;
  state: "draft";
  project_key: string;
}

export interface TrackerProfileReport {
  ok: boolean;
  errors: string[];
  warnings: string[];
  lossiness: string[];
}

export interface TrackerProfileCreate {
  unit_type_id: string;
  profile?: Record<string, unknown>;
  /** Use the synthetic FAKE_ONLY template of the connection's adapter. */
  template?: boolean;
}

export interface TrackerProfile {
  id: string;
  version: number;
  state: "draft";
  unit_type_id: string;
  report: TrackerProfileReport;
  profile: Record<string, unknown>;
}

export interface TrackerProfileApproved {
  id: string;
  state: "approved";
  binding_state: TrackerBindingState;
  report: TrackerProfileReport;
}

export interface TrackerStateResult {
  id: string;
  state: TrackerStateChange;
}

export type TrackerPreviewAction = "create_local" | "create_remote" | "link_existing" | "skip" | "mapping_required" | "unsupported";

export interface TrackerIssue {
  code: string;
  field: string | null;
  detail: Record<string, unknown>;
}

/** One row of the initial-sync preview: a remote task (`side: remote`), a local task (`local`) or an explicit pair. */
export interface TrackerPreviewRow {
  side: "remote" | "local" | "link";
  action: TrackerPreviewAction;
  reason: string | null;
  /** Only such rows may be chosen; nothing is chosen by default. */
  selectable?: boolean;
  remote_task_id?: string;
  remote_code?: string;
  unit_type_id?: string;
  title?: string;
  /** A hint only: a task with the same title exists — never linked by title. */
  same_title_as?: string;
  task_id?: string;
  task_key?: string;
  demo?: boolean;
  issues?: TrackerIssue[];
  differing_fields?: string[];
}

export interface TrackerLinkPair {
  task_id: string;
  remote_task_id: string;
}

export interface TrackerPreviewRequest {
  link_pairs?: TrackerLinkPair[];
}

export interface TrackerPreview {
  preview_id: string;
  fingerprint: string;
  counts: Partial<Record<TrackerPreviewAction, number>>;
  rows: TrackerPreviewRow[];
  note: string;
}

export interface TrackerApplyRequest {
  preview_id: string;
  fingerprint: string;
  /** remote_task_id of the chosen remote rows. */
  create_local?: string[];
  /** task_id of the chosen local rows. */
  create_remote?: string[];
  link?: TrackerLinkPair[];
}

export interface TrackerApplyResult {
  binding_id: string;
  state: "active";
  create_remote: number;
  create_local: number;
  link_existing: number;
  ignored_remote: number;
}

export type TrackerSyncState =
  | "linked"
  | "conflict"
  | "create_pending"
  | "needs_reconciliation"
  | "external_missing"
  | "remote_moved"
  | "local_archived"
  | "detached"
  | "blocked";

export interface TrackerLink {
  id: string;
  task_id: string;
  task_key: string | null;
  title: string | null;
  remote_task_id: string;
  remote_code: string | null;
  origin: string;
  sync_state: TrackerSyncState;
  last_synced_at: string | null;
}

export type TrackerConflictKind =
  | "field_conflict"
  | "workflow_blocked"
  | "mapping_required"
  | "loss_requires_decision"
  | "validation_error"
  | "remote_create_uncertain"
  | "external_missing"
  | "remote_moved"
  | "local_archived"
  | "local_schedule_conflict"
  | "permission_denied"
  | "dead_letter"
  | "schema_changed";

export type TrackerResolveAction = "keep_local" | "keep_remote" | "retry" | "dismiss" | "detach" | "link_remote" | "confirm_not_created";

/** The three sides of a field conflict (`local` / `remote` are the current values, `last_common` the shared one). */
export interface TrackerFieldValues {
  field: string;
  last_common: unknown;
  local: unknown;
  remote: unknown;
  remote_as_local: unknown;
}

export interface TrackerConflict {
  id: string;
  kind: TrackerConflictKind | string;
  state: "open" | "resolved" | "dismissed";
  field: string | null;
  values: TrackerFieldValues[];
  detail: Record<string, unknown>;
  task_id: string | null;
  task_key: string | null;
  task_title: string | null;
  remote_task_id: string | null;
  remote_code: string | null;
  binding_id: string;
  connection_id: string;
  created_at: string;
  resolved_by: string | null;
  resolved_at: string | null;
  resolution: Record<string, unknown> | null;
  /** The decisions the server accepts for this conflict (empty for `schema_changed`: approve a new profile). */
  actions: TrackerResolveAction[];
}

export interface TrackerResolveRequest {
  action: TrackerResolveAction;
  /** Only for `link_remote`. */
  remote_task_id?: string;
}

export interface TrackerResolveResult {
  id: string;
  state: "resolved" | "dismissed";
  action: TrackerResolveAction;
}

/** POST /api/tracker/connections/{id}/sync — one tick of the sync engine. */
export interface TrackerTickReport {
  connection_id: string;
  /** False when another worker holds the lease (nothing was done). */
  acquired: boolean;
  stopped: string | null;
  outbound: Record<string, number>;
  inbound: Record<string, number>;
}

/** GET /api/tasks/{id}/tracker — the task card's external labels; `[]` while the sync is off. */
export interface TaskTrackerBadge {
  connection_title: string;
  adapter_label: string;
  fake_only: boolean;
  remote_code: string | null;
  remote_url: string | null;
  sync_state: TrackerSyncState;
  last_synced_at: string | null;
  /** Only for someone who may manage the sync. */
  open_conflicts?: number;
  remote_state?: string | null;
  remote_fields?: Record<string, string | number | null>;
}

export interface TrackerHistoryEvent {
  at: string;
  actor_id: string;
  operation: string;
  outcome: string;
  details: Record<string, unknown>;
}
