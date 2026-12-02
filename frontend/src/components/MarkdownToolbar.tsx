import { useRef, useState, type RefObject } from "react";
import { applyMarkdown, blockInsertion, type MarkdownAction } from "../lib/markdownEdit";
import { emptyTable, findTableAt, serializeTable, type MarkdownTable } from "../lib/markdownTable";
import { TableEditorDialog } from "./TableEditorDialog";

const ACTIONS: { action: MarkdownAction; label: string; hint: string }[] = [
  { action: "heading", label: "Заголовок", hint: "Сделать строку заголовком раздела (##)" },
  { action: "bullets", label: "Список", hint: "Маркированный список" },
  { action: "numbers", label: "Нумерация", hint: "Нумерованный список" },
  { action: "table", label: "Таблица", hint: "Вставить таблицу или изменить ту, в которой курсор" },
  { action: "link", label: "Ссылка", hint: "Вставить ссылку" },
  { action: "code", label: "Код", hint: "Блок кода" },
];

interface Props {
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}

interface TableEdit {
  table: MarkdownTable;
  /** The table under the caret (its range and source text), or null for a new table. */
  existing: { start: number; end: number; source: string } | null;
  selection: [number, number];
}

/**
 * Replaces `from…to` of the textarea with `insert`. Through the browser's edit command where it works, so Ctrl+Z
 * undoes it like typing; otherwise (or if the result differs) the new text goes through `onChange`.
 */
function replaceRange(
  el: HTMLTextAreaElement | null,
  value: string,
  from: number,
  to: number,
  insert: string,
  onChange: (value: string) => void,
) {
  const expected = value.slice(0, from) + insert + value.slice(to);
  if (el && el.getClientRects().length > 0) {
    el.focus();
    el.setSelectionRange(from, to);
    let inserted = false;
    try {
      inserted = typeof document.execCommand === "function" && document.execCommand("insertText", false, insert);
    } catch {
      inserted = false;
    }
    if (inserted && el.value === expected) return;
  }
  onChange(expected);
}

/**
 * Inserts Markdown at the cursor of the editor textarea and returns focus to it. «Таблица» opens the table editor:
 * for the table under the caret, or for a new one inserted at the caret.
 */
export function MarkdownToolbar({ textareaRef, value, onChange, disabled = false }: Props) {
  const [tableEdit, setTableEdit] = useState<TableEdit | null>(null);
  // Where the caret goes when the table editor closes: after the table, or back where it was.
  const caretAfter = useRef<[number, number] | null>(null);

  function apply(action: MarkdownAction) {
    const el = textareaRef.current;
    const start = el?.selectionStart ?? value.length;
    const end = el?.selectionEnd ?? value.length;
    if (action === "table") {
      openTable(start, end);
      return;
    }
    const result = applyMarkdown(action, value, start, end);
    onChange(result.text);
    requestAnimationFrame(() => {
      if (!el) return;
      el.focus();
      el.setSelectionRange(result.selectionStart, result.selectionEnd);
    });
  }

  function openTable(start: number, end: number) {
    const found = findTableAt(value, Math.min(start, end));
    caretAfter.current = [start, end];
    setTableEdit({
      table: found?.table ?? emptyTable(),
      existing: found ? { start: found.start, end: found.end, source: value.slice(found.start, found.end) } : null,
      selection: [start, end],
    });
  }

  function applyTable(table: MarkdownTable) {
    const edit = tableEdit;
    setTableEdit(null);
    if (!edit) return;
    const block = serializeTable(table);
    const el = textareaRef.current;
    const { existing } = edit;
    if (existing && value.slice(existing.start, existing.end) === existing.source) {
      replaceRange(el, value, existing.start, existing.end, block, onChange);
      const caret = existing.start + block.length;
      caretAfter.current = [caret, caret];
      return;
    }
    const insertion = blockInsertion(value, edit.selection[0], edit.selection[1], block);
    replaceRange(el, value, insertion.at, insertion.at, insertion.insert, onChange);
    caretAfter.current = [insertion.caret, insertion.caret];
  }

  function restoreFocus() {
    const el = textareaRef.current;
    const caret = caretAfter.current;
    if (!el) return;
    el.focus();
    if (caret) el.setSelectionRange(caret[0], caret[1]);
  }

  return (
    <>
      <div className="md-toolbar" role="group" aria-label="Форматирование Markdown">
        {ACTIONS.map((item) => (
          <button
            key={item.action}
            type="button"
            className="md-toolbar__button"
            title={item.hint}
            disabled={disabled}
            aria-haspopup={item.action === "table" ? "dialog" : undefined}
            onClick={() => apply(item.action)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {tableEdit ? (
        <TableEditorDialog
          initial={tableEdit.table}
          existing={tableEdit.existing !== null}
          onApply={applyTable}
          onCancel={() => setTableEdit(null)}
          onRestoreFocus={restoreFocus}
        />
      ) : null}
    </>
  );
}
