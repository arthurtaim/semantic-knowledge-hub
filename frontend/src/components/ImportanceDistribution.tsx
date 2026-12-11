import { IMPORTANCE_LEVELS, IMPORTANCE_VALUES } from "../lib/importance";

/** Counts per level T1–T4 and «без уровня» (`none`) — a batch's distribution, never a score. */
export function ImportanceDistribution({ counts }: { counts: Record<string, number> }) {
  return (
    <span className="batch-distribution">
      {IMPORTANCE_VALUES.map((level) => (
        <span key={level}>
          {IMPORTANCE_LEVELS[level].code}: <strong>{counts[level] ?? 0}</strong>
        </span>
      ))}
      <span>
        без уровня: <strong>{counts.none ?? 0}</strong>
      </span>
    </span>
  );
}
