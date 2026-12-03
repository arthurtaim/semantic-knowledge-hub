import { readPreference, writePreference } from "./storage";

/**
 * The Markdown workspace of the document editor: «Текст» (the editor at full width), «Текст и просмотр» (side by
 * side, a draggable border) and «Просмотр» (the preview at full width). The choice and the split ratio are a
 * per-browser preference under one key; without storage (private mode, blocked site data) the defaults apply.
 */
export type EditorMode = "edit" | "split" | "preview";

export interface EditorLayout {
  mode: EditorMode;
  /** The text pane's share of the width in «Текст и просмотр», in percent (SPLIT_MIN … SPLIT_MAX). */
  ratio: number;
}

export const LAYOUT_KEY = "skh.documentEditor.layout";
export const SPLIT_MIN = 20;
export const SPLIT_MAX = 80;
export const SPLIT_DEFAULT = 50;
/** ← / → on the splitter. */
export const SPLIT_STEP = 5;

/** Below this width «Текст и просмотр» is not offered (two panes would be too narrow). */
export const NARROW_EDITOR_QUERY = "(max-width: 959.98px)";
/** From this width a first visit opens side by side; narrower screens start with «Текст». */
export const WIDE_EDITOR_QUERY = "(min-width: 1280px)";

const MODES: readonly EditorMode[] = ["edit", "split", "preview"];

export function clampRatio(ratio: number): number {
  if (!Number.isFinite(ratio)) return SPLIT_DEFAULT;
  return Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, Math.round(ratio * 10) / 10));
}

/** The stored layout, field by field; anything missing or invalid is left out (the caller's default applies). */
export function readLayout(): Partial<EditorLayout> {
  const raw = readPreference(LAYOUT_KEY);
  if (!raw) return {};
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return {};
    const { mode, ratio } = parsed as Record<string, unknown>;
    const layout: Partial<EditorLayout> = {};
    if (typeof mode === "string" && (MODES as readonly string[]).includes(mode)) layout.mode = mode as EditorMode;
    if (typeof ratio === "number" && Number.isFinite(ratio)) layout.ratio = clampRatio(ratio);
    return layout;
  } catch {
    return {};
  }
}

export function writeLayout(layout: EditorLayout): void {
  writePreference(LAYOUT_KEY, JSON.stringify({ mode: layout.mode, ratio: clampRatio(layout.ratio) }));
}

/** What is shown: a stored «Текст и просмотр» falls back to «Текст» on a narrow screen. */
export function visibleMode(mode: EditorMode, narrow: boolean): EditorMode {
  return narrow && mode === "split" ? "edit" : mode;
}
