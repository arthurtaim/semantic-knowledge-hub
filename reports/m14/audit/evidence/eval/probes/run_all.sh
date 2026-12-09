#!/bin/sh
# Re-runs every negative example against the audited tree (b16b88b). Read-only on the worktree; no bytecode written.
P=$(cd "$(dirname "$0")" && pwd)
cd <audit-tree>/backend || exit 1
for f in p01_unlisted_is_irrelevant p02_relevance_by_document p03_recall_from_fragments p04_errors_leave_denominators \
         p05_path_met_any_direction_any_predicate p06_path_validity_edges_not_sequence p07_flow_valid_ignores_status \
         p08_scope_sample_and_citation_only p09_claim_mapping_not_support p13_relation_correctness_scope \
         p14_abstention_regex p15_warning_markers_from_quotes p16_partial_quote_covers_fact; do
  echo "### $f"
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:$P ../.venv/bin/python "$P/$f.py"
done
echo "### p10_cli_mock_only"; sh "$P/p10_cli_mock_only.sh"
