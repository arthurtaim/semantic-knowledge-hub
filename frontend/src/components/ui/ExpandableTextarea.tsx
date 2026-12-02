import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type Ref,
  type TextareaHTMLAttributes,
} from "react";
import { buttonClass } from "./Button";
import { Dialog } from "./Dialog";
import { Icon } from "./Icon";

type NativeProps = Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "value" | "defaultValue" | "onChange" | "rows" | "children">;

export interface ExpandableTextareaProps extends NativeProps {
  id: string;
  value: string;
  onValueChange: (value: string) => void;
  /** The field's name, as in its `<label>`: it names the «Развернуть» button and titles the dialog. */
  label: string;
  /** Height of the empty field, in lines (3). */
  minRows?: number;
  /** The field grows while typing up to this many lines (12), then scrolls inside itself. */
  maxRows?: number;
  ref?: Ref<HTMLTextAreaElement>;
}

interface Selection {
  start: number;
  end: number;
  direction: "forward" | "backward" | "none";
}

function px(value: string): number {
  const n = parseFloat(value);
  return Number.isFinite(n) ? n : 0;
}

/** The line height in px; `normal` or an unknown value falls back to 1.5 × the font size. */
function lineHeightOf(style: CSSStyleDeclaration): number {
  const fontSize = px(style.fontSize) || 14;
  const value = style.lineHeight;
  if (value.endsWith("px")) return px(value) || fontSize * 1.5;
  const factor = Number(value);
  return value && Number.isFinite(factor) && factor > 0 ? factor * fontSize : fontSize * 1.5;
}

function assignRef<T>(ref: Ref<T> | undefined, value: T | null) {
  if (typeof ref === "function") ref(value);
  else if (ref) ref.current = value;
}

function selectionOf(el: HTMLTextAreaElement): Selection {
  return { start: el.selectionStart, end: el.selectionEnd, direction: el.selectionDirection ?? "none" };
}

/**
 * A multi-line form field for prose (a description, the reason of a change): starts at `minRows`, grows with the
 * text up to `maxRows`, then scrolls inside itself; the author can drag its height (`resize: vertical` — from then
 * on the field keeps the chosen height). «Развернуть» opens the same text in a large dialog: edits are live, the
 * caret and selection travel both ways, and focus comes back to the field. With `maxLength` a counter shows
 * how much is left. Enter is a line break, never a form submit.
 */
export function ExpandableTextarea({
  id,
  value,
  onValueChange,
  label,
  minRows = 3,
  maxRows = 12,
  ref,
  className,
  maxLength,
  disabled,
  readOnly,
  placeholder,
  ...rest
}: ExpandableTextareaProps) {
  const inner = useRef<HTMLTextAreaElement | null>(null);
  const [expanded, setExpanded] = useState<Selection | null>(null);
  const returnSelection = useRef<Selection | null>(null);
  // The height this component set last; a different inline height means the author dragged the field.
  const autoHeight = useRef<string | null>(null);
  const manual = useRef(false);
  const width = useRef(0);

  const setRef = useCallback(
    (node: HTMLTextAreaElement | null) => {
      inner.current = node;
      assignRef(ref, node);
    },
    [ref],
  );

  const fit = useCallback(() => {
    const el = inner.current;
    if (!el) return;
    if (autoHeight.current !== null && el.style.height !== autoHeight.current) manual.current = true;
    const style = window.getComputedStyle(el);
    const line = lineHeightOf(style);
    const box = px(style.paddingTop) + px(style.paddingBottom);
    const border = px(style.borderTopWidth) + px(style.borderBottomWidth);
    const min = Math.ceil(minRows * line + box + border);
    const max = Math.ceil(maxRows * line + box + border);
    el.style.minHeight = `${min}px`;
    if (manual.current) {
      el.style.overflowY = "auto";
      return;
    }
    // Measuring needs the field at its smallest; the page must not jump while it does.
    const scroller = document.scrollingElement;
    const top = scroller ? scroller.scrollTop : 0;
    el.style.height = `${min}px`;
    const content = el.scrollHeight + border;
    const next = `${Math.min(Math.max(content, min), max)}px`;
    el.style.height = next;
    el.style.overflowY = content > max ? "auto" : "hidden";
    autoHeight.current = next;
    if (scroller && scroller.scrollTop !== top) scroller.scrollTop = top;
  }, [minRows, maxRows]);

  // Every change of the text, typed here or in the dialog.
  useLayoutEffect(() => fit(), [value, fit]);

  // Wrapping changes with the width (a resized window, a field shown after being hidden).
  useEffect(() => {
    const el = inner.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver((entries) => {
      const next = entries[0]?.contentRect.width ?? 0;
      if (Math.abs(next - width.current) < 1) return;
      width.current = next;
      fit();
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [fit]);

  function open() {
    const el = inner.current;
    const selection = el ? selectionOf(el) : { start: value.length, end: value.length, direction: "none" as const };
    returnSelection.current = selection;
    setExpanded(selection);
  }

  function close(selection: Selection) {
    returnSelection.current = selection;
    setExpanded(null);
  }

  /** Back in the field, at the place the author left the dialog. */
  function restoreFocus() {
    const el = inner.current;
    const selection = returnSelection.current;
    if (!el) return;
    el.focus();
    if (selection) el.setSelectionRange(selection.start, selection.end, selection.direction);
  }

  const counter = maxLength !== undefined ? <Counter id={`${id}-count`} length={value.length} max={maxLength} /> : null;

  return (
    <div className="expandable">
      <textarea
        {...rest}
        id={id}
        ref={setRef}
        className={["expandable__field", className ?? ""].filter(Boolean).join(" ")}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        rows={minRows}
        maxLength={maxLength}
        disabled={disabled}
        readOnly={readOnly}
        placeholder={placeholder}
      />
      <div className="expandable__bar">
        {counter}
        <button
          type="button"
          className={buttonClass("quiet", "sm", "expandable__expand")}
          aria-label={`Развернуть поле «${label}»`}
          aria-haspopup="dialog"
          disabled={disabled}
          onClick={open}
        >
          <Icon name="fit" size={14} />
          Развернуть
        </button>
      </div>
      {expanded ? (
        <ExpandedField
          id={`${id}-expanded`}
          label={label}
          value={value}
          onValueChange={onValueChange}
          maxLength={maxLength}
          readOnly={readOnly}
          placeholder={placeholder}
          selection={expanded}
          onClose={close}
          onRestoreFocus={restoreFocus}
        />
      ) : null}
    </div>
  );
}

function Counter({ id, length, max }: { id: string; length: number; max: number }) {
  const near = length >= max * 0.9;
  return (
    <span id={id} className={`expandable__count${near ? " expandable__count--near" : ""}`}>
      {length} / {max}
      <span className="visually-hidden"> символов</span>
    </span>
  );
}

interface ExpandedFieldProps {
  id: string;
  label: string;
  value: string;
  onValueChange: (value: string) => void;
  maxLength?: number;
  readOnly?: boolean;
  placeholder?: string;
  selection: Selection;
  onClose: (selection: Selection) => void;
  onRestoreFocus: () => void;
}

/** The large editor of one field: the same value (edits are live), opened at the field's caret. */
function ExpandedField({
  id,
  label,
  value,
  onValueChange,
  maxLength,
  readOnly,
  placeholder,
  selection,
  onClose,
  onRestoreFocus,
}: ExpandedFieldProps) {
  const field = useRef<HTMLTextAreaElement>(null);

  // Runs after the dialog's own focus handling: the caret and selection of the inline field, scrolled into view.
  useEffect(() => {
    const el = field.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(selection.start, selection.end, selection.direction);
    // The selection is the one the dialog opened with.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const close = () => onClose(field.current ? selectionOf(field.current) : selection);

  return (
    <Dialog
      title={label}
      size="large"
      onClose={close}
      onRestoreFocus={onRestoreFocus}
      initialFocus={field}
      dismissOnScrim
      footer={
        <>
          {maxLength !== undefined ? <Counter id={`${id}-count`} length={value.length} max={maxLength} /> : <span />}
          <button type="button" className={buttonClass("primary")} onClick={close}>
            Готово
          </button>
        </>
      }
    >
      <label htmlFor={id} className="visually-hidden">
        {label}
      </label>
      <textarea
        id={id}
        ref={field}
        className="expandable-dialog__field"
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        maxLength={maxLength}
        readOnly={readOnly}
        placeholder={placeholder}
      />
    </Dialog>
  );
}
