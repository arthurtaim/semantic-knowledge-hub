import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import {
  insertColumn,
  insertRow,
  removeColumn,
  removeRow,
  setCell,
  setColumnAlign,
  type ColumnAlign,
  type MarkdownTable,
} from "../lib/markdownTable";
import { fromMarkdownTable } from "../lib/structuredTable";
import { buttonClass } from "./ui/Button";
import { Dialog } from "./ui/Dialog";

/** A table wider than this is not widened further from the dialog. */
export const MAX_TABLE_COLUMNS = 20;

const ALIGNS: { value: Exclude<ColumnAlign, null>; label: string }[] = [
  { value: "left", label: "По левому краю" },
  { value: "center", label: "По центру" },
  { value: "right", label: "По правому краю" },
];

/** The cell being edited; `row` -1 is the header row. */
interface Cell {
  row: number;
  column: number;
}

interface TableEditorDialogProps {
  initial: MarkdownTable;
  /** True: an existing table of the text («Обновить таблицу»); false: a new one («Вставить таблицу»). */
  existing: boolean;
  onApply: (table: MarkdownTable) => void;
  onCancel: () => void;
  /** Where focus goes when the dialog closes (the editor, with the caret after the table). */
  onRestoreFocus: () => void;
  /**
   * M12-G4 (only when STRUCTURED_TABLES_ENABLED): «Преобразовать в таблицу с объединением…» hands the table to the
   * structured-table editor (before/after first; nothing changes in the text until the person applies it there).
   */
  onConvert?: (table: MarkdownTable) => void;
}

/**
 * A GFM table as a grid of fields: the header row first (shown apart), then the body rows. The buttons act on the
 * current cell — the field that has (or last had) the focus: rows above / below, columns left / right, deleting its
 * row or column, the alignment of its column. Cell text is ordinary inline Markdown, kept as typed. «Вставить
 * таблицу» / «Обновить таблицу» writes it into the text, «Отмена» changes nothing. Merged cells do not exist in GFM:
 * without `onConvert` the dialog offers none (docs/DOCUMENT_TABLES.md); with it (STRUCTURED_TABLES_ENABLED) it offers
 * the explicit conversion to a ```skh-table block (docs/ADR_M12_STRUCTURED_TABLES.md).
 */
export function TableEditorDialog({ initial, existing, onApply, onCancel, onRestoreFocus, onConvert }: TableEditorDialogProps) {
  const [table, setTable] = useState(initial);
  const [current, setCurrent] = useState<Cell>({ row: -1, column: 0 });
  // A structural change moves the focus to the cell it concerns once the grid has re-rendered.
  const [focusTarget, setFocusTarget] = useState<Cell | null>(null);
  const grid = useRef<HTMLTableElement>(null);
  const firstCell = useRef<HTMLInputElement>(null);
  const noteId = useId();
  const convertNoteId = useId();

  useEffect(() => {
    if (!focusTarget) return;
    grid.current?.querySelector<HTMLInputElement>(`[data-cell="${focusTarget.row}:${focusTarget.column}"]`)?.focus();
    setFocusTarget(null);
  }, [focusTarget]);

  const columns = table.header.length;
  const onHeader = current.row < 0;
  const column = Math.min(current.column, columns - 1);
  const align = table.align[column] ?? null;

  function moveTo(cell: Cell) {
    setCurrent(cell);
    setFocusTarget(cell);
  }

  const actions = {
    rowAbove: () => {
      setTable((t) => insertRow(t, current.row));
      moveTo({ row: current.row, column });
    },
    rowBelow: () => {
      setTable((t) => insertRow(t, current.row + 1));
      moveTo({ row: current.row + 1, column });
    },
    columnLeft: () => {
      setTable((t) => insertColumn(t, column));
      moveTo({ row: current.row, column });
    },
    columnRight: () => {
      setTable((t) => insertColumn(t, column + 1));
      moveTo({ row: current.row, column: column + 1 });
    },
    deleteRow: () => {
      const remaining = table.rows.length - 1;
      setTable((t) => removeRow(t, current.row));
      moveTo({ row: Math.min(current.row, remaining - 1), column });
    },
    deleteColumn: () => {
      setTable((t) => removeColumn(t, column));
      moveTo({ row: current.row, column: Math.min(column, columns - 2) });
    },
  };

  function onCellKeyDown(event: KeyboardEvent<HTMLInputElement>, cell: Cell) {
    // Enter moves down a row (as in a spreadsheet); it never submits anything.
    if (event.key !== "Enter") return;
    event.preventDefault();
    const below = cell.row + 1;
    if (below < table.rows.length) moveTo({ row: below, column: cell.column });
  }

  const cellInput = (cell: Cell, value: string) => {
    const isCurrent = cell.row === current.row && cell.column === column;
    const name = cell.row < 0 ? `Заголовок, столбец ${cell.column + 1}` : `Строка ${cell.row + 1}, столбец ${cell.column + 1}`;
    return (
      <input
        type="text"
        ref={cell.row < 0 && cell.column === 0 ? firstCell : undefined}
        data-cell={`${cell.row}:${cell.column}`}
        className={`table-editor__cell${isCurrent ? " is-current" : ""}`}
        data-align={table.align[cell.column] ?? undefined}
        aria-label={name}
        value={value}
        onChange={(event) => setTable((t) => setCell(t, cell.row, cell.column, event.target.value))}
        onFocus={() => setCurrent(cell)}
        onKeyDown={(event) => onCellKeyDown(event, cell)}
        spellCheck={false}
      />
    );
  };

  return (
    <Dialog
      title={existing ? "Редактирование таблицы" : "Новая таблица"}
      onClose={onCancel}
      onRestoreFocus={onRestoreFocus}
      initialFocus={firstCell}
      describedBy={noteId}
      className="table-editor"
      footer={
        <>
          <button type="button" className={buttonClass("secondary")} onClick={onCancel}>
            Отмена
          </button>
          <button type="button" className={buttonClass("primary")} onClick={() => onApply(table)}>
            {existing ? "Обновить таблицу" : "Вставить таблицу"}
          </button>
        </>
      }
    >
      <p className="table-editor__intro muted">
        Первая строка — заголовок таблицы. Кнопки действуют на текущую ячейку: строка {onHeader ? "заголовка" : current.row + 1},
        столбец {column + 1}. В ячейках работает обычный Markdown: **жирный**, `код`, ссылки.
      </p>
      <div className="table-editor__actions">
        <div role="group" aria-label="Строки" className="table-editor__group">
          <button type="button" className={buttonClass("secondary", "sm")} disabled={onHeader} onClick={actions.rowAbove}>
            Строка выше
          </button>
          <button type="button" className={buttonClass("secondary", "sm")} onClick={actions.rowBelow}>
            Строка ниже
          </button>
          <button type="button" className={buttonClass("secondary", "sm")} disabled={onHeader} onClick={actions.deleteRow}>
            Удалить строку
          </button>
        </div>
        <div role="group" aria-label="Столбцы" className="table-editor__group">
          <button
            type="button"
            className={buttonClass("secondary", "sm")}
            disabled={columns >= MAX_TABLE_COLUMNS}
            onClick={actions.columnLeft}
          >
            Столбец слева
          </button>
          <button
            type="button"
            className={buttonClass("secondary", "sm")}
            disabled={columns >= MAX_TABLE_COLUMNS}
            onClick={actions.columnRight}
          >
            Столбец справа
          </button>
          <button type="button" className={buttonClass("secondary", "sm")} disabled={columns <= 1} onClick={actions.deleteColumn}>
            Удалить столбец
          </button>
        </div>
        <div role="group" aria-label={`Выравнивание столбца ${column + 1}`} className="table-editor__group">
          {ALIGNS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={buttonClass("secondary", "sm", "table-editor__align")}
              aria-pressed={align === option.value}
              onClick={() => setTable((t) => setColumnAlign(t, column, align === option.value ? null : option.value))}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>
      <div className="table-editor__scroll">
        <table ref={grid} className="table-editor__grid">
          <tbody>
            <tr className="table-editor__head-row">
              <th scope="row" className="table-editor__row-label">
                Заголовок
              </th>
              {table.header.map((value, c) => (
                <td key={c}>{cellInput({ row: -1, column: c }, value)}</td>
              ))}
            </tr>
            {table.rows.map((cells, r) => (
              <tr key={r}>
                <th scope="row" className="table-editor__row-label">
                  {r + 1}
                </th>
                {cells.map((value, c) => (
                  <td key={c}>{cellInput({ row: r, column: c }, value)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {onConvert ? (
        <ConvertOffer table={table} noteId={noteId} convertNoteId={convertNoteId} onConvert={onConvert} />
      ) : (
        <p id={noteId} className="table-editor__note muted">
          Объединять ячейки нельзя: документы SKH хранятся в Markdown (GFM), а он объединение не поддерживает. Подробнее —
          docs/DOCUMENT_TABLES.md.
        </p>
      )}
    </Dialog>
  );
}

/** M12-G4: the way from a GFM table to a table with merged cells — or the reason it cannot be converted without loss. */
function ConvertOffer({
  table,
  noteId,
  convertNoteId,
  onConvert,
}: {
  table: MarkdownTable;
  noteId: string;
  convertNoteId: string;
  onConvert: (table: MarkdownTable) => void;
}) {
  const conversion = fromMarkdownTable(table);
  return (
    <div className="table-editor__convert">
      <p id={noteId} className="table-editor__note muted">
        В таблице Markdown (GFM) ячейки не объединяются. Чтобы объединить, преобразуйте её в таблицу с объединением
        (блок skh-table): сначала будет показано «было / станет», отменить можно до вставки.
      </p>
      <button
        type="button"
        className={buttonClass("secondary", "sm")}
        disabled={!conversion.ok}
        aria-describedby={conversion.ok ? noteId : convertNoteId}
        onClick={() => onConvert(table)}
      >
        Преобразовать в таблицу с объединением…
      </button>
      {conversion.ok ? null : (
        <p id={convertNoteId} className="table-editor__note">
          Преобразовать нельзя: {conversion.message}
        </p>
      )}
    </div>
  );
}
