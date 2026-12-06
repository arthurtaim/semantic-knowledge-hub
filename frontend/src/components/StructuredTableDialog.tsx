import { useEffect, useId, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import {
  appendColumn,
  appendRow,
  blockProblem,
  mergeCells,
  mergedTextEdited,
  ownerAt,
  position,
  selectionOf,
  setCellText,
  structuredBlock,
  unmergeCell,
  type OperationResult,
  type StructuredTable,
  type TableCell,
} from "../lib/structuredTable";
import { buttonClass } from "./ui/Button";
import { Dialog } from "./ui/Dialog";

interface Position {
  r: number;
  c: number;
}

/** The dialog's own undo history; consecutive typing into one cell is one step. */
interface History {
  past: StructuredTable[];
  present: StructuredTable;
  future: StructuredTable[];
  /** The cell whose typing is still being collected into the current step. */
  typing: string | null;
}

interface StructuredTableDialogProps {
  initial: StructuredTable;
  /** True: a ```skh-table block of the text or a GFM table being converted («Обновить таблицу»). */
  existing: boolean;
  /** Converting a GFM table: its source («Было»). The dialog opens on the before/after step. */
  conversion?: { before: string } | null;
  onApply: (table: StructuredTable) => void;
  onCancel: () => void;
  onRestoreFocus: () => void;
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function quoted(texts: string[]): string {
  return texts.map((text) => `«${text || "пусто"}»`).join(", ");
}

function cellsWord(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return "ячейка";
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return "ячейки";
  return "ячеек";
}

function size(cell: TableCell): string {
  return `${cell.rowspan} × ${cell.colspan}`;
}

function cellLabel(cell: TableCell): string {
  const parts = [position(cell.r, cell.c)];
  if (cell.header) parts.push("заголовок");
  if (cell.rowspan > 1 || cell.colspan > 1) parts.push(`объединена ${size(cell)}`);
  return `${capitalize(parts.join(", "))}: ${cell.text || "пусто"}`;
}

/** A read-only picture of a table (the «Станет» side of a conversion). */
function StructuredPreview({ table }: { table: StructuredTable }) {
  const rows = Array.from({ length: table.rows }, (_, r) => table.cells.filter((cell) => cell.r === r));
  return (
    <table className="structured-editor__preview">
      <tbody>
        {rows.map((cells, r) => (
          <tr key={r}>
            {cells.map((cell) => {
              const Tag = cell.header ? "th" : "td";
              return (
                <Tag key={cell.id} rowSpan={cell.rowspan} colSpan={cell.colspan} data-align={cell.align ?? undefined}>
                  {cell.text}
                </Tag>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * The editor of a table with merged cells (docs/ADR_M12_STRUCTURED_TABLES.md). The grid is for selecting: a click or
 * the arrow keys choose a cell, Shift + click or Shift + arrows select a rectangle of adjacent cells (a merged cell
 * is never cut — the selection grows to hold it). «Объединить» merges the selection, «Разъединить» splits the current
 * merged cell; each is disabled with the reason when it cannot be done, and the summary says the resulting size and
 * what happens to the text. The text of the current cell is edited in the field under the grid. «Отменить» /
 * «Повторить» (Ctrl+Z / Ctrl+Shift+Z) step through the dialog's history; «Отмена» leaves the document untouched.
 */
export function StructuredTableDialog({ initial, existing, conversion = null, onApply, onCancel, onRestoreFocus }: StructuredTableDialogProps) {
  const [history, setHistory] = useState<History>({ past: [], present: initial, future: [], typing: null });
  const [step, setStep] = useState<"convert" | "edit">(conversion ? "convert" : "edit");
  const [anchor, setAnchor] = useState<Position>({ r: 0, c: 0 });
  const [focus, setFocus] = useState<Position>({ r: 0, c: 0 });
  const [focusCell, setFocusCell] = useState<string | null>(null);
  const grid = useRef<HTMLTableElement>(null);
  const convertButton = useRef<HTMLButtonElement>(null);
  const currentCell = useRef<HTMLTableCellElement>(null);
  const textId = useId();
  const noteId = useId();
  const applyHintId = useId();
  const sizeHintId = useId();
  const mergeHintId = useId();
  const unmergeHintId = useId();

  const table = history.present;
  const clampedFocus = { r: Math.min(focus.r, table.rows - 1), c: Math.min(focus.c, table.columns - 1) };
  const clampedAnchor = { r: Math.min(anchor.r, table.rows - 1), c: Math.min(anchor.c, table.columns - 1) };
  const active = ownerAt(table, clampedFocus.r, clampedFocus.c) as TableCell;
  const selection = selectionOf(table, clampedAnchor, clampedFocus);
  const merge: OperationResult =
    selection.cells.length >= 2
      ? mergeCells(
          table,
          selection.cells.map((cell) => cell.id),
        )
      : { ok: false, code: "need_two", message: "" };
  const single = selection.cells.length === 1;
  const isMerged = active.rowspan > 1 || active.colspan > 1;
  const canUnmerge = single && isMerged;
  const edited = canUnmerge && mergedTextEdited(active);
  // the editor never writes a block the server would refuse (64 KB, 1000 characters per cell, …): each is checked first
  const problem = blockProblem(table);
  const addRow = appendRow(table);
  const addColumn = appendColumn(table);
  const sizeHint = [
    addRow.ok ? "" : `Добавить строку нельзя: ${addRow.message}`,
    addColumn.ok ? "" : `Добавить столбец нельзя: ${addColumn.message}`,
  ]
    .filter(Boolean)
    .join(" ");

  useEffect(() => {
    if (!focusCell) return;
    grid.current?.querySelector<HTMLElement>(`[data-cell-id="${focusCell}"]`)?.focus();
    setFocusCell(null);
  }, [focusCell]);

  function commit(next: StructuredTable, typing: string | null = null) {
    setHistory((h) => {
      if (typing !== null && h.typing === typing) return { ...h, present: next };
      return { past: [...h.past, h.present], present: next, future: [], typing };
    });
  }

  function run(result: OperationResult, select: Position) {
    if (!result.ok) return;
    commit(result.table);
    setAnchor(select);
    setFocus(select);
    const owner = ownerAt(result.table, select.r, select.c);
    if (owner) setFocusCell(owner.id);
  }

  function undo() {
    setHistory((h) => {
      const previous = h.past[h.past.length - 1];
      if (!previous) return h;
      return { past: h.past.slice(0, -1), present: previous, future: [h.present, ...h.future], typing: null };
    });
  }

  function redo() {
    setHistory((h) => {
      const next = h.future[0];
      if (!next) return h;
      return { past: [...h.past, h.present], present: next, future: h.future.slice(1), typing: null };
    });
  }

  function select(cell: TableCell, extend: boolean) {
    const at = { r: cell.r, c: cell.c };
    if (!extend) setAnchor(at);
    setFocus(at);
    setHistory((h) => (h.typing ? { ...h, typing: null } : h));
  }

  function onCellClick(event: MouseEvent<HTMLTableCellElement>, cell: TableCell) {
    select(cell, event.shiftKey);
  }

  function neighbour(key: string): Position | null {
    const owner = active;
    switch (key) {
      case "ArrowRight":
        return owner.c + owner.colspan < table.columns ? { r: clampedFocus.r, c: owner.c + owner.colspan } : null;
      case "ArrowLeft":
        return owner.c > 0 ? { r: clampedFocus.r, c: owner.c - 1 } : null;
      case "ArrowDown":
        return owner.r + owner.rowspan < table.rows ? { r: owner.r + owner.rowspan, c: clampedFocus.c } : null;
      case "ArrowUp":
        return owner.r > 0 ? { r: owner.r - 1, c: clampedFocus.c } : null;
      default:
        return null;
    }
  }

  function onCellKeyDown(event: KeyboardEvent<HTMLTableCellElement>) {
    if (event.key === "Enter" || event.key === "F2") {
      event.preventDefault();
      document.getElementById(textId)?.focus();
      return;
    }
    const next = neighbour(event.key);
    if (!event.key.startsWith("Arrow")) return;
    event.preventDefault();
    if (!next) return;
    const owner = ownerAt(table, next.r, next.c);
    if (!owner) return;
    if (!event.shiftKey) setAnchor(next);
    setFocus(next);
    setFocusCell(owner.id);
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (step !== "edit" || !(event.ctrlKey || event.metaKey)) return;
    const key = event.key.toLowerCase();
    if (key === "z" && !event.shiftKey) {
      event.preventDefault();
      undo();
    } else if ((key === "z" && event.shiftKey) || key === "y") {
      event.preventDefault();
      redo();
    }
  }

  function startEditing() {
    setStep("edit");
    setFocusCell(ownerAt(table, 0, 0)?.id ?? null);
  }

  const mergeHint = merge.ok
    ? (() => {
        const cell = merge.table.cells.find((c) => c.r === selection.rect.top && c.c === selection.rect.left) as TableCell;
        return `Объединить ${selection.cells.length} ${cellsWord(selection.cells.length)} в одну ячейку ${size(cell)} (строк × столбцов). Текст станет: «${cell.text || "пусто"}». Исходные тексты сохранятся и вернутся при «Разъединить».`;
      })()
    : single
      ? "Чтобы объединить, выделите соседние ячейки: Shift + стрелки или Shift + щелчок."
      : `Объединить нельзя: ${merge.message}`;

  let unmergeHint = "Разъединить можно объединённую ячейку: выберите её одну.";
  if (canUnmerge && active.mergedFrom.length > 0) {
    unmergeHint = edited
      ? `Текст ячейки изменён после объединения. «Разъединить» вернёт ${active.mergedFrom.length} ${cellsWord(active.mergedFrom.length)} с исходными текстами (${quoted(active.mergedFrom.map((o) => o.text))}) — новый текст пропадёт. «Разъединить, оставив текст» оставит новый текст в первой ячейке, остальные будут пустыми.`
      : `«Разъединить» вернёт ${active.mergedFrom.length} ${cellsWord(active.mergedFrom.length)} с исходными текстами: ${quoted(active.mergedFrom.map((o) => o.text))}.`;
  } else if (canUnmerge) {
    const count = active.rowspan * active.colspan;
    unmergeHint = `Ячейка объединена без сохранённых исходных ячеек: «Разъединить» разделит её на ${count} ${cellsWord(count)}, текст останется в первой, остальные будут пустыми.`;
  }

  const rows = Array.from({ length: table.rows }, (_, r) => table.cells.filter((cell) => cell.r === r));
  const selectedIds = new Set(selection.cells.map((cell) => cell.id));
  const title = conversion ? "Преобразование таблицы" : existing ? "Таблица с объединением ячеек" : "Новая таблица с объединением ячеек";
  const applyLabel = existing ? "Обновить таблицу" : "Вставить таблицу";

  return (
    <Dialog
      title={title}
      onClose={onCancel}
      onRestoreFocus={onRestoreFocus}
      initialFocus={step === "convert" ? convertButton : currentCell}
      describedBy={noteId}
      className="table-editor structured-editor"
      footer={
        <>
          <button type="button" className={buttonClass("secondary")} onClick={onCancel}>
            Отмена
          </button>
          {step === "convert" ? (
            <button ref={convertButton} type="button" className={buttonClass("primary")} onClick={startEditing}>
              Преобразовать
            </button>
          ) : (
            <button
              type="button"
              className={buttonClass("primary")}
              disabled={problem !== null}
              aria-describedby={problem ? applyHintId : undefined}
              onClick={() => onApply(table)}
            >
              {applyLabel}
            </button>
          )}
        </>
      }
    >
      <div className="structured-editor__body" onKeyDown={onKeyDown}>
        {step === "convert" ? (
          <section className="structured-editor__convert" aria-label="Было и станет">
            <p className="table-editor__intro">
              Таблица станет блоком <code>skh-table</code>: тексты ячеек, строка заголовка и выравнивание столбцов
              сохранятся, после этого ячейки можно объединять. Пока вы не нажмёте «{applyLabel}», текст документа не
              меняется; «Отмена» оставит таблицу как есть.
            </p>
            <div className="structured-editor__compare">
              <figure>
                <figcaption>Было: таблица Markdown</figcaption>
                <pre>{conversion?.before}</pre>
              </figure>
              <figure>
                <figcaption>Станет: блок skh-table</figcaption>
                <StructuredPreview table={table} />
                <pre>{structuredBlock(table)}</pre>
              </figure>
            </div>
          </section>
        ) : (
          <>
            <p className="table-editor__intro muted">
              Щелчок или стрелки выбирают ячейку, Shift + щелчок или Shift + стрелки выделяют соседние. Enter — к
              тексту ячейки. Ctrl+Z / Ctrl+Shift+Z — отменить и повторить.
            </p>
            <div className="table-editor__actions">
              <div role="group" aria-label="Объединение" className="table-editor__group">
                <button
                  type="button"
                  className={buttonClass("secondary", "sm")}
                  disabled={!merge.ok}
                  aria-describedby={mergeHintId}
                  onClick={() => run(merge, { r: selection.rect.top, c: selection.rect.left })}
                >
                  Объединить
                </button>
                <button
                  type="button"
                  className={buttonClass("secondary", "sm")}
                  disabled={!canUnmerge}
                  aria-describedby={unmergeHintId}
                  onClick={() => run(unmergeCell(table, active.id), { r: active.r, c: active.c })}
                >
                  Разъединить
                </button>
                {edited ? (
                  <button
                    type="button"
                    className={buttonClass("secondary", "sm")}
                    aria-describedby={unmergeHintId}
                    onClick={() => run(unmergeCell(table, active.id, true), { r: active.r, c: active.c })}
                  >
                    Разъединить, оставив текст
                  </button>
                ) : null}
              </div>
              <div role="group" aria-label="История" className="table-editor__group">
                <button type="button" className={buttonClass("secondary", "sm")} disabled={history.past.length === 0} onClick={undo}>
                  Отменить
                </button>
                <button type="button" className={buttonClass("secondary", "sm")} disabled={history.future.length === 0} onClick={redo}>
                  Повторить
                </button>
              </div>
              <div role="group" aria-label="Размер" className="table-editor__group">
                <button
                  type="button"
                  className={buttonClass("secondary", "sm")}
                  disabled={!addRow.ok}
                  aria-describedby={addRow.ok ? undefined : sizeHintId}
                  onClick={() => run(addRow, { r: table.rows, c: clampedFocus.c })}
                >
                  Строка в конец
                </button>
                <button
                  type="button"
                  className={buttonClass("secondary", "sm")}
                  disabled={!addColumn.ok}
                  aria-describedby={addColumn.ok ? undefined : sizeHintId}
                  onClick={() => run(addColumn, { r: clampedFocus.r, c: table.columns })}
                >
                  Столбец в конец
                </button>
              </div>
            </div>
            <div className="structured-editor__hints" aria-live="polite">
              <p id={mergeHintId} className={merge.ok ? "structured-editor__hint" : "structured-editor__hint muted"}>
                {mergeHint}
              </p>
              {sizeHint ? (
                <p id={sizeHintId} className="structured-editor__hint muted">
                  {sizeHint}
                </p>
              ) : null}
              {problem ? (
                <p id={applyHintId} className="structured-editor__hint structured-editor__hint--warning">
                  «{applyLabel}» недоступно: {problem} Исправьте таблицу или отмените последнее действие.
                </p>
              ) : null}
              <p
                id={unmergeHintId}
                className={edited ? "structured-editor__hint structured-editor__hint--warning" : canUnmerge ? "structured-editor__hint" : "structured-editor__hint muted"}
              >
                {unmergeHint}
              </p>
            </div>
            <div className="table-editor__scroll">
              <table ref={grid} role="grid" aria-label="Ячейки таблицы" aria-multiselectable="true" className="table-editor__grid structured-editor__grid">
                <tbody>
                  {rows.map((cells, r) => (
                    <tr key={r}>
                      {cells.map((cell) => {
                        const selected = selectedIds.has(cell.id);
                        const current = cell.id === active.id;
                        const classes = ["structured-editor__cell"];
                        if (cell.header) classes.push("structured-editor__cell--header");
                        if (cell.rowspan > 1 || cell.colspan > 1) classes.push("structured-editor__cell--merged");
                        if (selected) classes.push("is-selected");
                        if (current) classes.push("is-current");
                        return (
                          <td
                            key={cell.id}
                            ref={current ? currentCell : undefined}
                            role="gridcell"
                            data-cell-id={cell.id}
                            data-align={cell.align ?? undefined}
                            rowSpan={cell.rowspan}
                            colSpan={cell.colspan}
                            tabIndex={current ? 0 : -1}
                            aria-selected={selected}
                            aria-label={cellLabel(cell)}
                            className={classes.join(" ")}
                            onClick={(event) => onCellClick(event, cell)}
                            onKeyDown={onCellKeyDown}
                          >
                            {cell.text || <span className="structured-editor__empty">пусто</span>}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="field structured-editor__text">
              <label htmlFor={textId}>
                Текст ячейки — {position(active.r, active.c)}
                {isMerged ? `, объединена ${size(active)}` : ""}
                {active.header ? ", заголовок" : ""}
              </label>
              <input
                id={textId}
                type="text"
                value={active.text}
                spellCheck={false}
                onChange={(event) => commit(setCellText(table, active.id, event.target.value), active.id)}
                onKeyDown={(event) => {
                  if (event.key !== "Enter") return;
                  event.preventDefault();
                  setFocusCell(active.id);
                }}
              />
            </div>
          </>
        )}
        <p id={noteId} className="table-editor__note muted">
          Таблица хранится в тексте документа как блок <code>skh-table</code> (JSON). SKH и Confluence показывают её
          таблицей, GitLab — как код. Подробнее — docs/ADR_M12_STRUCTURED_TABLES.md.
        </p>
      </div>
    </Dialog>
  );
}
