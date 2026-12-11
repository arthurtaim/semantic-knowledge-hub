#!/bin/sh
# M14 final: ONE live diagnostic series — the twelve pre-fixed scenarios (scenarios_12.json) × A/B × 1.
# Same isolation as the M14.1 series: a one-off container of the EXISTING backend image on the stand host, the branch
# tree mounted read-only, the AI network only (the existing claude-worker), no public port, no stand volume,
# unprivileged uid 10001, output in a workspace subdirectory owned by 10001 (never a host system directory).
# Hard limit: 80 physical model calls for the whole series (both configurations, retries included).
# usage: run_series.sh <workdir> <provider> <label> <case ids...>
set -eu
WORK="$1"; PROVIDER="$2"; LABEL="$3"; shift 3
exec docker run --rm --name "skh-m14final-series-$LABEL" --network semantic-kb-claude-test_ai --memory 1g --cpus 1 \
  --user 10001:10001 \
  -v "$WORK/repo:/repo:ro" -v "$WORK/out:/out" -w /repo/backend \
  -e PYTHONPATH=/repo/backend -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp \
  -e SKH_LIVE_EVAL=1 -e INTEGRATION_PROFILE=live_read_only -e AUTH_MODE=local_demo \
  -e CLAUDE_CLI_WORKER_URL=http://claude-worker:8090 -e CLAUDE_CLI_PERSONAL_USE_ACK=true \
  --entrypoint python semantic-kb-claude-test-backend:latest -m app.evaluation.m14_eval_v2 run \
  --kb ../fixtures/knowledge --kb ../fixtures/m14/knowledge --kb ../fixtures/m14/evidence \
  --cases ../fixtures/eval/m14_gold_v2/dev.yaml --cases ../fixtures/eval/m14_1/dev.yaml \
  --cases ../fixtures/eval/m14_final/scenarios.yaml \
  --errata ../fixtures/eval/m14_1/gold_v2_errata.yaml \
  --configs A,B --provider "$PROVIDER" --label "$LABEL" --out "/out/$LABEL" \
  --manifest ../reports/m14.1/final/MANIFEST.final.json \
  --max-calls 80 --stop-after-errors 3 --resume --only "$@"
