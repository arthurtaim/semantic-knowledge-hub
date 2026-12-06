#!/bin/sh
# M13-A6 browser E2E stack: an OFFLINE backend with M13_ORCHESTRATION_ENABLED=true over the synthetic M13 corpus
# (fixtures/m13/knowledge, `synthetic: true`), mock AI, no network, no shared stand. The restricted test document
# PRIVATE-SYS-999 is left out (its ACL double lives in the evaluation harness only). Every state file lives in
# workspace/e2e-m13 (recreated on each start), never the developer's ./workspace.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-m13-$$"
mkdir -p "$STATE/fixtures"
cp "$ROOT"/fixtures/m13/knowledge/*.md "$STATE/fixtures/"
rm -f "$STATE/fixtures/PRIVATE-SYS-999.md"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=8014 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$STATE/fixtures" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=false
export M13_ORCHESTRATION_ENABLED=true
exec ../.venv/bin/python -m app
