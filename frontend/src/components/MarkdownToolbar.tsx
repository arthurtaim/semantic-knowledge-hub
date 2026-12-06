import { useRef, useState, type RefObject } from "react";
import { applyMarkdown, blockInsertion, type MarkdownAction } from "../lib/markdownEdit";
import { emptyTable, findTableAt, serializeTable, type MarkdownTable } from "../lib/markdownTable";
import { useSession } from "../lib/session";
import {
  blockSource,
  findStructuredBlockAt,
  fromMarkdownTable,
  parseStructuredTable,
  structuredBlock,
  type StructuredBlockLocation,
  type StructuredTable,
} from "../lib/structuredTable";
import { StructuredTableDialog } from "./StructuredTableDialog";
import { TableEditorDialog } from "./TableEditorDialog";
import { buttonClass } from "./ui/Button";
import { Dialog } from "./ui/Dialog";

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

/** M12-G4: a ```skh-table block under the caret, a GFM table being converted, or a new structured table. */
interface StructuredEdit {
  table: StructuredTable;
  /** The range the result replaces (a structured block or the converted GFM table) and its source, or null. */
  existing: { start: number; end: number; source: string } | null;
  /** The block being edited: its fence, info string and indentation are kept. */
  block: StructuredBlockLocation | null;
  /** Converting a GFM table: what it was. */
  conversion: { before: string } | null;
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
 * for the table under the caret, or for a new one inserted at the caret. With merged cells enabled
 * (STRUCTURED_TABLES_ENABLED, docs/ADR_M12_STRUCTURED_TABLES.md) a ```skh-table block under the caret opens the
 * structured-table editor, and the GFM editor offers the explicit conversion; every other text is never touched.
 */
export function MarkdownToolbar({ textareaRef, value, onChange, disabled = false }: Props) {
  const [tableEdit, setTableEdit] = useState<TableEdit | null>(null);
  const [structuredEdit, setStructuredEdit] = useState<StructuredEdit | null>(null);
  const [brokenBlock, setBrokenBlock] = useState<string | null>(null);
  // M12-G4: merged cells only when the stand enables them (absent flag = off, for older backends).
  const structuredTables = useSession()?.features.structured_tables === true;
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
    caretAfter.current = [start, end];
    if (structuredTables) {
      const block = findStructuredBlockAt(value, Math.min(start, end));
      if (block) {
        const parsed = parseStructuredTable(block.content);
        if (!parsed.ok) {
          setBrokenBlock(parsed.message);
          return;
        }
        setStructuredEdit({
          table: parsed.table,
          existing: { start: block.start, end: block.end, source: value.slice(block.start, block.end) },
          block,
          conversion: null,
          selection: [start, end],
        });
        return;
      }
    }
    const found = findTableAt(value, Math.min(start, end));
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

  function convertTable(table: MarkdownTable) {
    const edit = tableEdit;
    const converted = fromMarkdownTable(table);
    if (!edit || !converted.ok) return;
    setTableEdit(null);
    setStructuredEdit({
      table: converted.table,
      existing: edit.existing,
      block: null,
      conversion: { before: edit.existing?.source ?? serializeTable(table) },
      selection: edit.selection,
    });
  }

  function applyStructured(table: StructuredTable) {
    const edit = structuredEdit;
    setStructuredEdit(null);
    if (!edit) return;
    const el = textareaRef.current;
    const { existing } = edit;
    if (existing && value.slice(existing.start, existing.end) === existing.source) {
      const block = edit.block ? blockSource(edit.block, table) : structuredBlock(table);
      replaceRange(el, value, existing.start, existing.end, block, onChange);
      const caret = existing.start + block.length;
      caretAfter.current = [caret, caret];
      return;
    }
    const insertion = blockInsertion(value, edit.selection[0], edit.selection[1], structuredBlock(table));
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
          onConvert={structuredTables ? convertTable : undefined}
        />
      ) : null}
      {structuredEdit ? (
        <StructuredTableDialog
          initial={structuredEdit.table}
          existing={structuredEdit.existing !== null}
          conversion={structuredEdit.conversion}
          onApply={applyStructured}
          onCancel={() => setStructuredEdit(null)}
          onRestoreFocus={restoreFocus}
        />
      ) : null}
      {brokenBlock !== null ? (
        <Dialog
          title="Таблицу нельзя открыть в редакторе"
          onClose={() => setBrokenBlock(null)}
          onRestoreFocus={restoreFocus}
          footer={
            <button type="button" className={buttonClass("primary")} onClick={() => setBrokenBlock(null)}>
              Закрыть
            </button>
          }
        >
          <p>
            Блок <code>skh-table</code> под курсором с ошибкой: {brokenBlock} Исправьте его в тексте — редактор не
            открывает таблицу, которую не может прочитать без потерь.
          </p>
        </Dialog>
      ) : null}
    </>
  );
}
