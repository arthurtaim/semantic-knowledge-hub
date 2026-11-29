import type { OnboardingBatch, OnboardingItem, OnboardingItemDetail } from "../api/types";
import { KnowledgeOnboardingPage } from "../pages/KnowledgeOnboardingPage";
import css from "../styles/app.css?raw";
import type { MockRoute } from "./helpers";

/* Synthetic fixtures of the M8 «Массовый импорт» usability tests (audit M8–M10: DEF-10…DEF-15, DEF-51). */

export const BATCH = "0123456789abcdef0123456789abcdef";
export const ROUTES = { "/documents/onboarding": <KnowledgeOnboardingPage /> };
export const URL_BATCH = `/documents/onboarding?batch=${BATCH}`;

export function item(overrides: Partial<OnboardingItem>): OnboardingItem {
  return {
    item_id: "aaaaaaaaaaaaaaaa",
    path: "profile.md",
    display_name: "profile.md",
    size: 120,
    media_type: "text/markdown",
    parser: "markdown",
    parse_status: "parsed",
    status: "parsed",
    proposed_operation: "create",
    document_id: null,
    title: "Synthetic dataset profile",
    template_id: "dataset",
    doc_type: "dataset",
    existing_doc: null,
    duplicates: [],
    errors: 0,
    warnings: 0,
    links: 0,
    needs_review: true,
    excluded: false,
    ai_state: "none",
    revision: 1,
    outcome: null,
    ...overrides,
  };
}

export function batch(items: OnboardingItem[], overrides: Partial<OnboardingBatch> = {}): OnboardingBatch {
  return {
    batch_id: BATCH,
    state: "parsed",
    source_kind: "zip",
    created_at: "2026-11-28T10:00:00Z",
    expires_at: "2026-12-01T10:00:00Z",
    file_count: items.length,
    bytes_total: 500,
    revision: 1,
    counts: { total: items.length, parsed: items.length, invalid: 0, unsupported: 0, duplicate: 0, conflict: 0, updates: 0, excluded: 0, draft_created: 0, draft_failed: 0 },
    items,
    ai_available: false,
    index_unchanged: true,
    ...overrides,
  };
}

export function detail(overrides: Partial<OnboardingItemDetail> = {}): OnboardingItemDetail {
  return {
    ...item({}),
    checksum_sha256: "x",
    diagnostics: [],
    fields: [{ field: "title", value: "Synthetic dataset profile", origin: "parser", confidence: null, evidence: [], needs_review: true, note: "" }],
    candidate_links: [],
    decisions: { excluded: false, operation: null, fields: {}, selected_links: null, reviewed: false },
    body_preview: "Синтетический текст.",
    preview_html: "<p>Синтетический текст.</p>",
    diff: null,
    diff_stats: null,
    ai_note: null,
    ...overrides,
  };
}

export const base: MockRoute[] = [
  { path: /\/api\/onboarding\/capabilities$/, body: { formats: [".md", ".zip"], parsers: {}, upload_mb: 20, expanded_mb: 100, max_files: 200, file_mb: 10, ttl_hours: 72, ai_available: false, ai_items_per_batch: 20 } },
  { path: /\/api\/onboarding\/batches$/, body: [] },
  { path: /\/api\/authoring\/templates/, body: [{ id: "dataset", title: "Датасет" }, { id: "glossary", title: "Глоссарий" }] },
];
export const batchRoute = (body: unknown): MockRoute => ({ path: new RegExp(`/api/onboarding/batches/${BATCH}$`), body });

/** The declarations of one CSS rule of `app.css`, by its exact selector. */
export function cssRule(selector: string): string {
  const start = css.indexOf(`\n${selector} {`);
  if (start < 0) throw new Error(`no rule ${selector}`);
  return css.slice(start, css.indexOf("}", start));
}
