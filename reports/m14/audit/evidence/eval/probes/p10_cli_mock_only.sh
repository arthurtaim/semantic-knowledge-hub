#!/bin/sh
# Obs 10: the eval CLI accepts only --provider mock (argparse choices); any live provider is rejected before running.
cd <audit-tree>/backend || exit 1
grep -n 'add_argument("--provider"' app/evaluation/m14_eval.py
for p in claude_cli internal_api; do
  PYTHONPATH=. ../.venv/bin/python -m app.evaluation.m14_eval --kb ../fixtures/knowledge \
    --cases ../fixtures/eval/m14_gold_v2/dev.yaml --provider $p --out /nonexistent > <audit-evidence>/eval/probes/.p10tmp 2>&1
  rc=$?; tail -1 <audit-evidence>/eval/probes/.p10tmp; echo "exit=$rc"
done
rm -f <audit-evidence>/eval/probes/.p10tmp
