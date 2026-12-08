import type { DocStatus, DocumentTreeEntry } from "../api/types";
import { compactDate, reviewMark, sectionRank, type ReviewMark, type TreeIndex } from "./docTree";
import { ACTUALITY_LABEL, ACTUALITY_PARAM, ACTUALITY_STATUSES, actualityOf } from "./actuality";
import { hasReviewReason, REVIEW_REASON_FILTERS } from "./freshness";
import { IMPORTANCE_VALUES, importanceLabel, importanceRank, UNDEFINED_IMPORTANCE, UNDEFINED_NAME } from "./importance";
import { STATUS_ORDER } from "./labels";
import { readPreference, writePreference } from "./storage";

/*
 * «Таблица» of «Документы» v2 (docs/ui-v2/documents/specs/DOCUMENTS_V2.md §3, design docs-04): every row is a document
 * of GET /api/documents/tree; filters, sort and grouping are URL keys, so a filtered table can be sent to a colleague
 * and «Назад» walks back through it:
 *
 *   type       Раздел — section keys (document types)
 *   status     Состояние — document statuses (approved, in_review, draft, deprecated)
 *   flag       Состояние — what needs doing: `needs_review` («Требует проверки»: the server's freshness, M12-G1),
 *              `no_owner`
 *   reason     Состояние — why a review is needed (lib/freshness.ts REVIEW_REASON_FILTERS): `overdue`, `never`,
 *              `future`, `importance`, `owner`, `index`; only when the server evaluates freshness
 *   owner      Владелец — owners; `unassigned` is every document without an owner
 *   system     Система — systems the document is about
 *   source     Источник — local, gitlab…
 *   importance Важность — `t1`…`t4` and `none` («Не определён»), a person's level (lib/importance.ts)
 *   actuality  Состояние — the analyst's «Актуальность» (lib/actuality.ts): `unreviewed`, `current`,
 *              `needs_clarification`, `outdated`
 *   tag        Тег — answered by the server (GET /api/documents?tag=), the tree has no tags
 *   q          the toolbar search — answered by the server, the table keeps the matching rows
 *   attention  `1`: only the documents that need attention (the tree's `attention`)
 *   sort       `reviewed` (default, oldest first), `-reviewed`, `title`, `-links`, `importance` (T1 → T4),
 *              `next_review` (the earliest deadline of the review policy first)…
 *   group      `type`, `owner`, `system` (none by default)
 *
 * Values of one key combine with «или», keys with «и»: `status=approved&flag=needs_review` is an approved document
 * whose review is overdue («Перепроверить»). The columns shown are remembered in this browser.
 */

export const TYPE_PARAM = "type";
export const STATUS_PARAM = "status";
export const FLAG_PARAM = "flag";
export const OWNER_PARAM = "owner";
export const SYSTEM_PARAM = "system";
export const SOURCE_PARAM = "source";
export const IMPORTANCE_PARAM = "importance";
export const REASON_PARAM = "reason";
export { ACTUALITY_PARAM };
export const TAG_PARAM = "tag";
export const ATTENTION_PARAM = "attention";
export const SORT_PARAM = "sort";
export const GROUP_PARAM = "group";

/** The filters with several values (comma-separated in the URL). */
export const LIST_FILTERS = [
  TYPE_PARAM,
  STATUS_PARAM,
  FLAG_PARAM,
  REASON_PARAM,
  ACTUALITY_PARAM,
  OWNER_PARAM,
  SYSTEM_PARAM,
  SOURCE_PARAM,
  TAG_PARAM,
  IMPORTANCE_PARAM,
] as const;
export type ListFilter = (typeof LIST_FILTERS)[number];

/** Every key of the table: a link with one of them (and no view) opens «Таблица». */
export const TABLE_KEYS: readonly string[] = [...LIST_FILTERS, ATTENTION_PARAM, SORT_PARAM, GROUP_PARAM];

export type DocFlag = "needs_review" | "no_owner";
export const DOC_FLAGS: readonly DocFlag[] = ["needs_review", "no_owner"];
export const FLAG_LABEL: Record<DocFlag, string> = {
  needs_review: "Требует проверки",
  no_owner: "Без владельца",
};

/** The owner filter's «не назначен»: every document without an owner, whatever placeholder it carries. */
export const UNASSIGNED_OWNER = "unassigned";
export const UNASSIGNED_LABEL = "не назначен";

/**
 * «Требует проверки»: the server's `freshness.needs_review` (the human review date is due, missing or in the future —
 * M12-G1); an older backend without freshness: the review is overdue or the document was never reviewed.
 */
export function needsReview(entry: Pick<DocumentTreeEntry, "review_state" | "freshness">): boolean {
  if (entry.freshness) return entry.freshness.needs_review;
  return entry.review_state === "stale" || entry.review_state === "never_reviewed";
}

export function hasFlag(entry: Pick<DocumentTreeEntry, "review_state" | "owner_missing" | "freshness">, flag: DocFlag): boolean {
  return flag === "needs_review" ? needsReview(entry) : entry.owner_missing;
}

// --- links into the table ----------------------------------------------------------------------------------------

/** A link into «Таблица» with these filters. */
export interface TableLink {
  type?: string[];
  status?: string[];
  flag?: DocFlag[];
  attention?: boolean;
}

export function tableHref(link: TableLink = {}): string {
  const params = new URLSearchParams({ view: "table" });
  if (link.type?.length) params.set(TYPE_PARAM, link.type.join(","));
  if (link.status?.length) params.set(STATUS_PARAM, link.status.join(","));
  if (link.flag?.length) params.set(FLAG_PARAM, link.flag.join(","));
  if (link.attention) params.set(ATTENTION_PARAM, "1");
  return `/documents?${params.toString()}`;
}

// --- filters ------------------------------------------------------------------------------------------------------

export function listValues(params: URLSearchParams, key: string): string[] {
  return (params.get(key) ?? "")
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
}

export type TableFilters = Record<ListFilter, string[]> & { attention: boolean };

export function readFilters(params: URLSearchParams): TableFilters {
  const lists = Object.fromEntries(LIST_FILTERS.map((key) => [key, listValues(params, key)])) as Record<ListFilter, string[]>;
  return { ...lists, attention: params.get(ATTENTION_PARAM) === "1" };
}

/** How many filter values are chosen (the phone's «Фильтры (N)»). */
export function filterCount(filters: TableFilters): number {
  return LIST_FILTERS.reduce((n, key) => n + filters[key].length, 0) + (filters.attention ? 1 : 0);
}

/** Whether a document passes every filter the tree can answer (tags and the search are the server's). */
export function matchesFilters(entry: DocumentTreeEntry, filters: TableFilters): boolean {
  if (filters.type.length && !filters.type.includes(entry.type)) return false;
  if (filters.status.length && !filters.status.includes(entry.status)) return false;
  if (filters.flag.length && !filters.flag.some((flag) => (DOC_FLAGS as readonly string[]).includes(flag) && hasFlag(entry, flag as DocFlag))) {
    return false;
  }
  if (filters.reason.length && !filters.reason.some((value) => hasReviewReason(entry.freshness, value))) return false;
  if (filters.actuality.length && !filters.actuality.includes(actualityOf(entry))) return false;
  if (filters.owner.length && !filters.owner.some((owner) => (owner === UNASSIGNED_OWNER ? entry.owner_missing : entry.owner === owner))) {
    return false;
  }
  if (filters.system.length && !filters.system.some((system) => entry.systems.includes(system))) return false;
  if (filters.source.length && !filters.source.includes(entry.source)) return false;
  if (filters.importance.length && !filters.importance.includes(entry.importance ?? UNDEFINED_IMPORTANCE)) return false;
  if (filters.attention && !entry.attention) return false;
  return true;
}

/** Adds the value to the list, or removes it if it is there; null when the list becomes empty. */
export function toggled(values: string[], value: string): string | null {
  const next = values.includes(value) ? values.filter((v) => v !== value) : [...values, value];
  return next.length > 0 ? next.join(",") : null;
}

// --- sort ---------------------------------------------------------------------------------------------------------

export type SortKey = "title" | "type" | "status" | "owner" | "reviewed" | "links" | "importance" | "next_review";
export type SortDir = "asc" | "desc";
export interface TableSort {
  key: SortKey;
  dir: SortDir;
}

/** «Проверен ↑»: the oldest review first. */
export const DEFAULT_SORT: TableSort = { key: "reviewed", dir: "asc" };
const SORT_KEYS: readonly SortKey[] = ["title", "type", "status", "owner", "reviewed", "links", "importance", "next_review"];

/** `reviewed`, `-links`…; an unknown value (the old catalog's `updated`) is the default. */
export function parseSort(value: string | null): TableSort {
  if (!value) return DEFAULT_SORT;
  const desc = value.startsWith("-");
  const key = desc ? value.slice(1) : value;
  return (SORT_KEYS as readonly string[]).includes(key) ? { key: key as SortKey, dir: desc ? "desc" : "asc" } : DEFAULT_SORT;
}

/** The URL value of a sort; null for the default (the key is left out). */
export function sortValue(sort: TableSort): string | null {
  if (sort.key === DEFAULT_SORT.key && sort.dir === DEFAULT_SORT.dir) return null;
  return sort.dir === "desc" ? `-${sort.key}` : sort.key;
}

/** A click on a header: the sorted column turns around, another column sorts ascending. */
export function nextSort(current: TableSort, key: SortKey): TableSort {
  return current.key === key ? { key, dir: current.dir === "asc" ? "desc" : "asc" } : { key, dir: "asc" };
}

const byTitle = (a: DocumentTreeEntry, b: DocumentTreeEntry) => a.title.localeCompare(b.title, "ru", { sensitivity: "base" });

/** «не требуется»: no review is expected (a draft, a deprecated document without a review date). */
export function noReviewNeeded(entry: Pick<DocumentTreeEntry, "review_state" | "reviewed_at">): boolean {
  return entry.review_state !== "never_reviewed" && !entry.reviewed_at;
}

/**
 * «Проверен» ascending: never reviewed first (older than any date), then the oldest review. «не требуется» is not on
 * this scale — `sortIdsBy` puts it last in either direction.
 */
function reviewOrder(entry: DocumentTreeEntry): string {
  if (entry.review_state === "never_reviewed") return "0";
  return `1${entry.reviewed_at ?? ""}`;
}

function compareBy(key: SortKey, a: DocumentTreeEntry, b: DocumentTreeEntry): number {
  switch (key) {
    case "title":
      return byTitle(a, b);
    case "type":
      return sectionRank(a.type) - sectionRank(b.type) || a.type.localeCompare(b.type);
    case "status":
      return STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status);
    case "owner":
      // «не назначен» after every owner
      return Number(a.owner_missing) - Number(b.owner_missing) || (a.owner_missing ? 0 : a.owner.localeCompare(b.owner, "ru"));
    case "reviewed":
      return reviewOrder(a).localeCompare(reviewOrder(b));
    case "links":
      return a.link_count - b.link_count;
    case "importance":
      return importanceRank(a.importance) - importanceRank(b.importance);
    case "next_review":
      return (a.freshness?.next_review_at ?? "").localeCompare(b.freshness?.next_review_at ?? "");
    default:
      return 0;
  }
}

/**
 * The documents in the table's order; ties by title, then ID (stable whichever the direction). By «Проверен»,
 * «не требуется» comes last in both directions (the owner's decision): ascending — «не проверялся», the oldest
 * review … the newest, then «не требуется»; descending — the newest … the oldest, «не проверялся», then «не требуется».
 * By «Важность» («По важности»): T1 → T2 → T3 → T4, descending T4 → T1, «Не определён» last in both directions.
 * By «Следующая проверка»: the earliest deadline first; a document without a deadline (no level, never reviewed, outside
 * the review cycle, or freshness off) last in both directions.
 */
export function sortIdsBy(ids: string[], documents: Record<string, DocumentTreeEntry>, sort: TableSort): string[] {
  const sign = sort.dir === "asc" ? 1 : -1;
  return ids
    .filter((id) => documents[id])
    .sort((x, y) => {
      const a = documents[x] as DocumentTreeEntry;
      const b = documents[y] as DocumentTreeEntry;
      const last =
        sort.key === "reviewed"
          ? Number(noReviewNeeded(a)) - Number(noReviewNeeded(b))
          : sort.key === "importance"
            ? Number(!a.importance) - Number(!b.importance)
            : sort.key === "next_review"
              ? Number(!a.freshness?.next_review_at) - Number(!b.freshness?.next_review_at)
              : 0;
      return last || sign * compareBy(sort.key, a, b) || byTitle(a, b) || x.localeCompare(y);
    });
}

// --- grouping -----------------------------------------------------------------------------------------------------

export type TableGroup = "none" | "type" | "owner" | "system";
export const TABLE_GROUPS: readonly TableGroup[] = ["none", "type", "owner", "system"];
export const GROUP_LABEL: Record<TableGroup, string> = { none: "нет", type: "Раздел", owner: "Владелец", system: "Система" };
export const NO_SYSTEM_LABEL = "Без системы";

export function parseGroup(value: string | null): TableGroup {
  return value && (TABLE_GROUPS as readonly string[]).includes(value) ? (value as TableGroup) : "none";
}

export interface RowGroup {
  key: string;
  label: string;
  ids: string[];
}

const NONE = "\u0000none";

/**
 * The sorted rows in groups, keeping their order inside a group. Sections in the tree's order; owners alphabetically
 * with «не назначен» last; systems by the document's first system (the one its tree group is named after),
 * alphabetically, «Без системы» last. `none` is one unnamed group.
 */
export function groupIds(ids: string[], index: TreeIndex, group: TableGroup): RowGroup[] {
  if (group === "none") return [{ key: "all", label: "", ids }];
  const documents = index.tree.documents;
  const groups = new Map<string, string[]>();
  for (const id of ids) {
    const entry = documents[id];
    if (!entry) continue;
    const key = group === "type" ? entry.type : group === "owner" ? (entry.owner_missing ? NONE : entry.owner) : (entry.systems[0] ?? NONE);
    const list = groups.get(key);
    if (list) list.push(id);
    else groups.set(key, [id]);
  }
  const keys = [...groups.keys()].sort((a, b) => {
    if (group === "type") return sectionRank(a) - sectionRank(b) || a.localeCompare(b);
    if (a === NONE) return 1;
    if (b === NONE) return -1;
    return a.localeCompare(b, "ru");
  });
  return keys.map((key) => ({
    key,
    label:
      group === "type"
        ? (index.nodes.get(key)?.label ?? key)
        : key === NONE
          ? group === "owner"
            ? UNASSIGNED_LABEL
            : NO_SYSTEM_LABEL
          : key,
    ids: groups.get(key) ?? [],
  }));
}

// --- columns ------------------------------------------------------------------------------------------------------

export type ColumnKey = "title" | "type" | "status" | "owner" | "importance" | "systems" | "reviewed" | "next_review" | "links";

export interface TableColumn {
  key: ColumnKey;
  label: string;
  /** The sort of a header click; null: not sortable («Системы»). */
  sort: SortKey | null;
  /** «Название» always stays. */
  hideable: boolean;
}

export const TABLE_COLUMNS: readonly TableColumn[] = [
  { key: "title", label: "Название", sort: "title", hideable: false },
  { key: "type", label: "Раздел", sort: "type", hideable: true },
  { key: "status", label: "Состояние", sort: "status", hideable: true },
  { key: "owner", label: "Владелец", sort: "owner", hideable: true },
  { key: "importance", label: "Важность", sort: "importance", hideable: true },
  { key: "systems", label: "Системы", sort: null, hideable: true },
  { key: "reviewed", label: "Проверен", sort: "reviewed", hideable: true },
  { key: "next_review", label: "Следующая проверка", sort: "next_review", hideable: true },
  { key: "links", label: "Связи", sort: "links", hideable: true },
];

export const COLUMNS_KEY = "skh.documents.columns";

/**
 * Below 1440 px «Системы» starts hidden (eight columns with «Важность» leave «Название» too narrow); «Колонки» shows it
 * again.
 */
export const NARROW_HIDDEN: readonly ColumnKey[] = ["systems"];

/**
 * «Следующая проверка» (M12-G1) starts hidden at every width (the table keeps its eight columns); «Колонки» shows it, and
 * a link sorted by it (`sort=next_review`) shows it by itself. Without freshness on the server it is never offered.
 */
export const DEFAULT_HIDDEN: readonly ColumnKey[] = ["next_review"];

/**
 * The deadline view (sorted by «Следующая проверка», the reader never chose columns): «Раздел» and «Системы» step aside so
 * «Название» keeps its room with nine possible columns.
 */
export const DEADLINE_HIDDEN: readonly ColumnKey[] = ["type", "systems"];

/**
 * The widest `col` widths of styles/app.css (rem, ≥ 1280 px) — only for the table's minimum width while «Следующая
 * проверка» is shown (the layouts without it are unchanged): «Название» never gets less than TITLE_MIN_REM, the table
 * scrolls sideways instead. Keep in step with `.docs-table__col-*`.
 */
export const COLUMN_REM: Record<Exclude<ColumnKey, "title">, number> = {
  type: 10.25,
  status: 8,
  owner: 11.5,
  importance: 7.5,
  systems: 9,
  reviewed: 9,
  next_review: 10,
  links: 4.5,
};
export const TITLE_MIN_REM = 16;
const TABLE_MIN_REM = 46; // `.docs-table { min-width }`

/** The table's minimum width for these columns (rem). */
export function tableMinRem(columns: readonly ColumnKey[]): number {
  const fixed = columns.reduce((sum, key) => sum + (key === "title" ? 0 : COLUMN_REM[key]), 0);
  return Math.max(TABLE_MIN_REM, fixed + TITLE_MIN_REM);
}

/**
 * The columns the reader hid in this browser; null when they never chose (the width decides then). Storage may be
 * unavailable: then nothing was chosen.
 */
export function readHiddenColumns(): Set<ColumnKey> | null {
  try {
    const raw = readPreference(COLUMNS_KEY);
    if (raw === null) return null;
    const stored = JSON.parse(raw) as unknown;
    const values = Array.isArray(stored) ? stored.filter((v): v is string => typeof v === "string") : [];
    const hideable = TABLE_COLUMNS.filter((c) => c.hideable).map((c) => c.key as string);
    const hidden = new Set(values.filter((v) => hideable.includes(v)) as ColumnKey[]);
    // A column hidden by default stays hidden unless the reader showed it (`+key`): a choice made before the column
    // existed does not show it.
    for (const key of DEFAULT_HIDDEN) if (!values.includes(`+${key}`)) hidden.add(key);
    return hidden;
  } catch {
    return null;
  }
}

/** Remembers the reader's choice, an empty one too (every column shown, whatever the width). */
export function rememberHiddenColumns(hidden: Set<ColumnKey>): void {
  const kept = [...hidden].filter((key) => !DEFAULT_HIDDEN.includes(key));
  const shown = DEFAULT_HIDDEN.filter((key) => !hidden.has(key)).map((key) => `+${key}`);
  writePreference(COLUMNS_KEY, JSON.stringify([...kept, ...shown]));
}

// --- cells --------------------------------------------------------------------------------------------------------

const fullDateFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", year: "numeric" });

/** «15 янв. 2025»: the table always says the year (a column of dates to compare). */
export function fullDate(value: string): string {
  const date = new Date(`${value.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(date.getTime())) return value;
  return fullDateFormat.format(date).replace(/\s*г\.$/, "");
}

/** «Проверен» of the table: like the list's (lib/docTree.ts reviewMark), with the year. */
export function tableReviewMark(entry: Pick<DocumentTreeEntry, "review_state" | "reviewed_at">): ReviewMark {
  const mark = reviewMark(entry);
  if (!entry.reviewed_at || entry.review_state === "never_reviewed") return mark;
  const text = fullDate(entry.reviewed_at);
  return { ...mark, text, description: mark.description.replace(compactDate(entry.reviewed_at), text) };
}

/** The values a filter menu offers, with the number of documents of each (from the tree). */
export interface FilterOption {
  value: string;
  label: string;
  count: number;
}

function counted(entries: DocumentTreeEntry[], values: (entry: DocumentTreeEntry) => string[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const entry of entries) for (const value of values(entry)) counts.set(value, (counts.get(value) ?? 0) + 1);
  return counts;
}

export function sectionOptions(index: TreeIndex): FilterOption[] {
  return index.sections.map((section) => ({ value: section.key, label: section.label, count: section.count }));
}

export function statusOptions(index: TreeIndex, label: Record<DocStatus, string>): FilterOption[] {
  const counts = counted(Object.values(index.tree.documents), (entry) => [entry.status]);
  return STATUS_ORDER.filter((status) => counts.has(status)).map((status) => ({ value: status, label: label[status], count: counts.get(status) ?? 0 }));
}

export function flagOptions(index: TreeIndex): FilterOption[] {
  const entries = Object.values(index.tree.documents);
  return DOC_FLAGS.map((flag) => ({ value: flag, label: FLAG_LABEL[flag], count: entries.filter((entry) => hasFlag(entry, flag)).length }));
}

export function ownerOptions(index: TreeIndex): FilterOption[] {
  const entries = Object.values(index.tree.documents);
  const counts = counted(entries, (entry) => (entry.owner_missing ? [] : [entry.owner]));
  const owners = [...counts.keys()].sort((a, b) => a.localeCompare(b, "ru")).map((owner) => ({ value: owner, label: owner, count: counts.get(owner) ?? 0 }));
  const missing = entries.filter((entry) => entry.owner_missing).length;
  return missing > 0 ? [...owners, { value: UNASSIGNED_OWNER, label: UNASSIGNED_LABEL, count: missing }] : owners;
}

export function systemOptions(index: TreeIndex): FilterOption[] {
  const counts = counted(Object.values(index.tree.documents), (entry) => entry.systems);
  return [...counts.keys()].sort((a, b) => a.localeCompare(b, "ru")).map((system) => ({ value: system, label: system, count: counts.get(system) ?? 0 }));
}

/**
 * «Важность»: T1…T4, then «Не определён», each with its number of documents in the tree (the reader's visible base —
 * a count never includes a document the reader cannot see). A level nobody uses is still offered (count 0).
 */
/**
 * «Почему нужна проверка» (M12-G1): the pack's reasons with the number of documents of each in the reader's tree. Empty
 * when the server does not evaluate freshness (an older backend or FRESHNESS_ENABLED=false): nothing to filter by.
 */
export function reasonOptions(index: TreeIndex): FilterOption[] {
  const entries = Object.values(index.tree.documents);
  if (!entries.some((entry) => entry.freshness)) return [];
  return REVIEW_REASON_FILTERS.map((filter) => ({
    value: filter.value,
    label: filter.label,
    count: entries.filter((entry) => hasReviewReason(entry.freshness, filter.value)).length,
  }));
}

/** «Актуальность»: the analyst's four assessments with their number of documents in the reader's tree. */
export function actualityOptions(index: TreeIndex): FilterOption[] {
  const counts = counted(Object.values(index.tree.documents), (entry) => [actualityOf(entry)]);
  return ACTUALITY_STATUSES.map((value) => ({ value, label: ACTUALITY_LABEL[value], count: counts.get(value) ?? 0 }));
}

export function importanceOptions(index: TreeIndex): FilterOption[] {
  const counts = counted(Object.values(index.tree.documents), (entry) => [entry.importance ?? UNDEFINED_IMPORTANCE]);
  return [
    ...IMPORTANCE_VALUES.map((value) => ({ value, label: importanceLabel(value), count: counts.get(value) ?? 0 })),
    { value: UNDEFINED_IMPORTANCE, label: UNDEFINED_NAME, count: counts.get(UNDEFINED_IMPORTANCE) ?? 0 },
  ];
}

export function sourceOptions(index: TreeIndex, label: (source: string) => string): FilterOption[] {
  const counts = counted(Object.values(index.tree.documents), (entry) => [entry.source]);
  return [...counts.keys()].sort().map((source) => ({ value: source, label: label(source), count: counts.get(source) ?? 0 }));
}
