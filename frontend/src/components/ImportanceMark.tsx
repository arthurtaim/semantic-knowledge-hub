import type { DocumentImportance } from "../api/types";
import { IMPORTANCE_LEVELS, importanceMeaning, importanceShort } from "../lib/importance";

interface ImportanceMarkProps {
  value: DocumentImportance | null | undefined;
  /** Dense rows (the tree, search results, links): only the code («T2»), and nothing at all without a level. */
  compact?: boolean;
  /** The text of «no level» where «Важность не определена» is too long (a table cell). */
  undefinedText?: string;
  className?: string;
}

/**
 * A document's importance as ONE quiet neutral label — «T2 · Значимый», «Важность не определена» — with the meaning
 * of the level on hover. Deliberately apart from the status: no colour of its own, no status shape; importance is a
 * person's judgement, not the review state and not confidence (lib/importance.ts).
 */
export function ImportanceMark({ value, compact = false, undefinedText, className }: ImportanceMarkProps) {
  if (compact && !value) return null;
  const classes = ["importance-mark", value ? "" : "importance-mark--none", compact ? "importance-mark--compact" : "", className ?? ""]
    .filter(Boolean)
    .join(" ");
  return (
    <span className={classes} title={importanceMeaning(value)} data-importance={value ?? "none"}>
      {compact && value ? (
        <>
          <span aria-hidden="true">{IMPORTANCE_LEVELS[value].code}</span>
          <span className="visually-hidden">Важность: {importanceShort(value)}</span>
        </>
      ) : value ? (
        importanceShort(value)
      ) : (
        (undefinedText ?? importanceShort(value))
      )}
    </span>
  );
}
