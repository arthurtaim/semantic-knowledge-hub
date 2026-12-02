import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from "react";
import {
  clampRatio,
  NARROW_EDITOR_QUERY,
  readLayout,
  SPLIT_DEFAULT,
  SPLIT_MAX,
  SPLIT_MIN,
  SPLIT_STEP,
  visibleMode,
  WIDE_EDITOR_QUERY,
  writeLayout,
  type EditorMode,
} from "../lib/editorLayout";
import { useMediaQuery } from "../lib/useMediaQuery";
import { buttonClass } from "./ui/Button";
import { Icon } from "./ui/Icon";
import { SegmentedControl, type SegmentOption } from "./ui/SegmentedControl";

/*
 * The Markdown workspace of the editors: three views of the document editor («Текст», «Текст и просмотр»,
 * «Просмотр») with a draggable border between the panes, and «Развернуть редактор» — the same workspace over the
 * whole window. Every view keeps the textarea mounted (hidden with CSS), so switching never loses the text, the
 * selection or the browser's undo history; expanding is a CSS mode of the same element, not a copy.
 */

const MODE_LABEL: Record<EditorMode, string> = {
  edit: "Текст",
  split: "Текст и просмотр",
  preview: "Просмотр",
};

export interface EditorLayoutState {
  /** What is shown now (a stored «Текст и просмотр» is «Текст» on a narrow screen). */
  mode: EditorMode;
  ratio: number;
  narrow: boolean;
  /** The author's choice: shown and remembered. */
  chooseMode: (mode: EditorMode) => void;
  /** A ratio while dragging (`remember` false) or a final one (true). */
  setRatio: (ratio: number, remember: boolean) => void;
  /** Shows the text pane without changing the remembered choice (e.g. to focus an empty required text). */
  showText: () => void;
}

/** The workspace view and split ratio, remembered in this browser (lib/editorLayout.ts). */
export function useEditorLayout(): EditorLayoutState {
  const narrow = useMediaQuery(NARROW_EDITOR_QUERY);
  const wide = useMediaQuery(WIDE_EDITOR_QUERY);
  const [stored] = useState(readLayout);
  const [chosen, setChosen] = useState<EditorMode | null>(stored.mode ?? null);
  const [ratio, setRatioState] = useState(stored.ratio ?? SPLIT_DEFAULT);
  const mode = visibleMode(chosen ?? (wide ? "split" : "edit"), narrow);

  const chooseMode = (next: EditorMode) => {
    setChosen(next);
    writeLayout({ mode: next, ratio });
  };
  const setRatio = (next: number, remember: boolean) => {
    const value = clampRatio(next);
    setRatioState(value);
    if (remember) writeLayout({ mode: chosen ?? mode, ratio: value });
  };
  const showText = () => {
    if (mode === "preview") setChosen("edit");
  };
  return { mode, ratio, narrow, chooseMode, setRatio, showText };
}

/** «Текст» / «Текст и просмотр» / «Просмотр»; the split is not offered on a narrow screen. */
export function EditorModeControl({ layout, describedBy }: { layout: EditorLayoutState; describedBy?: string }) {
  const modes: EditorMode[] = layout.narrow ? ["edit", "preview"] : ["edit", "split", "preview"];
  const options: SegmentOption<EditorMode>[] = modes.map((value) => ({ value, label: MODE_LABEL[value] }));
  return (
    <SegmentedControl
      label="Вид редактора"
      options={options}
      value={layout.mode}
      onChange={layout.chooseMode}
      describedBy={describedBy}
      className="md-workspace__modes"
    />
  );
}

// --- the splitter -------------------------------------------------------------------------------------------

interface SplitterProps {
  ratio: number;
  onRatio: (ratio: number, remember: boolean) => void;
  /** The element whose width the ratio divides (the panes). */
  container: RefObject<HTMLElement | null>;
  /** The id of the text pane it resizes. */
  controls: string;
  onDragging?: (dragging: boolean) => void;
}

/**
 * The border between the text and the preview (WAI-ARIA APG «Window Splitter»): a focusable separator with its
 * value in percent of the text pane. Drag it (pointer capture keeps the drag when the pointer leaves it), ← / →
 * move it by 5 %, Home / End to the limits, a double click returns to 50 %. Always within 20–80 %.
 */
export function Splitter({ ratio, onRatio, container, controls, onDragging }: SplitterProps) {
  const drag = useRef<number | null>(null);
  const latest = useRef(ratio);
  latest.current = ratio;

  function ratioAt(clientX: number, handle: HTMLElement): number {
    const box = container.current?.getBoundingClientRect();
    const own = handle.offsetWidth;
    if (!box || box.width - own <= 0) return latest.current;
    return clampRatio(((clientX - box.left - own / 2) / (box.width - own)) * 100);
  }

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.preventDefault(); // no text selection while dragging
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    drag.current = event.pointerId;
    onDragging?.(true);
  }

  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (drag.current === null || drag.current !== event.pointerId) return;
    const next = ratioAt(event.clientX, event.currentTarget);
    latest.current = next;
    onRatio(next, false);
  }

  function endDrag(event: ReactPointerEvent<HTMLDivElement>) {
    if (drag.current === null || drag.current !== event.pointerId) return;
    drag.current = null;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    onDragging?.(false);
    onRatio(latest.current, true);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    let next: number | null = null;
    if (event.key === "ArrowLeft" || event.key === "ArrowDown") next = ratio - SPLIT_STEP;
    else if (event.key === "ArrowRight" || event.key === "ArrowUp") next = ratio + SPLIT_STEP;
    else if (event.key === "Home") next = SPLIT_MIN;
    else if (event.key === "End") next = SPLIT_MAX;
    if (next === null) return;
    event.preventDefault();
    onRatio(next, true);
  }

  const now = Math.round(ratio);
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Граница между текстом и просмотром"
      aria-controls={controls}
      aria-valuenow={now}
      aria-valuemin={SPLIT_MIN}
      aria-valuemax={SPLIT_MAX}
      aria-valuetext={`Текст ${now} %, просмотр ${100 - now} %`}
      tabIndex={0}
      className="md-splitter"
      title="Перетащите, чтобы изменить ширину. Двойной щелчок — поровну"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onLostPointerCapture={endDrag}
      onDoubleClick={() => onRatio(SPLIT_DEFAULT, true)}
      onKeyDown={onKeyDown}
    />
  );
}

// --- «Развернуть редактор» ----------------------------------------------------------------------------------

const LOCK_CLASS = "is-editor-expanded";
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface ExpandedEditor {
  expanded: boolean;
  setExpanded: (expanded: boolean) => void;
  /** On the workspace element: while expanded, Tab stays inside and the page's shortcuts wait. */
  onKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => void;
}

/**
 * The workspace over the whole window (above the sidebar and the page toolbar), the page behind it does not scroll;
 * Esc or «Свернуть» returns it to the page. The element stays the same, so nothing is remounted or lost.
 */
export function useExpandedEditor(workspace: RefObject<HTMLElement | null>): ExpandedEditor {
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    if (!expanded) return undefined;
    const root = document.documentElement;
    root.classList.add(LOCK_CLASS);
    // Esc anywhere — unless something inside (the `[[` suggestions, a dialog) already used it.
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      setExpanded(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      root.classList.remove(LOCK_CLASS);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [expanded]);

  const onKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLElement>) => {
      if (!expanded || event.key === "Escape") return;
      // ⌘K, «/», ⌘\ would open layers under the expanded editor.
      event.stopPropagation();
      if (event.key !== "Tab") return;
      const items = Array.from(workspace.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []).filter(
        (el) => el.getClientRects().length > 0 && !(el instanceof HTMLInputElement && el.type === "radio" && !el.checked),
      );
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    },
    [expanded, workspace],
  );

  return { expanded, setExpanded, onKeyDown };
}

/** «Развернуть редактор» / «Свернуть» (with the Esc hint while expanded). */
export function ExpandEditorButton({ editor }: { editor: ExpandedEditor }) {
  const { expanded, setExpanded } = editor;
  return (
    <span className="md-workspace__expand">
      {expanded ? (
        <span className="md-workspace__hint" aria-hidden="true">
          Esc — свернуть
        </span>
      ) : null}
      <button
        type="button"
        className={buttonClass("secondary", "sm")}
        aria-label={expanded ? "Свернуть редактор" : "Развернуть редактор"}
        onClick={() => setExpanded(!expanded)}
      >
        <Icon name={expanded ? "collapse" : "fit"} size={14} />
        {expanded ? "Свернуть" : "Развернуть редактор"}
      </button>
    </span>
  );
}
