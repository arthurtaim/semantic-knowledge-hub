/**
 * Where a spec writes its screenshots (M13.1 R6.4). By default, the spec's own folder — for the M12 and tiers specs a
 * folder of their report. With E2E_SHOTS_DIR set, a separate artifact folder: the same relative path under that root,
 * so a later regression run never overwrites the screenshots of an earlier report.
 */
export function shotsDir(folder: string): string {
  const root = process.env.E2E_SHOTS_DIR;
  if (!root) return folder;
  return `${root.replace(/\/+$/, "")}/${folder.replace(/^(?:\.\.\/)?(?:reports|test-results)\//, "")}`;
}
