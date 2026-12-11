#!/bin/sh
# M14.1 TS-10 browser E2E stack «off» (port 8018): the twin of e2e/m14-stack.sh — the same corpora
# (e2e/support/m14-prepare.sh), mock AI, no network — with every M14 flag off, so the same graph question must keep the
# M13 answer. Every state file lives in workspace/e2e-m14-off (recreated on each start), never the developer's
# ./workspace. Selected only with E2E_M14=1 (playwright.config.ts «m14» / «m14-mobile»).
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-m14-off"
sh "$ROOT/frontend/e2e/support/m14-prepare.sh" "$ROOT" "$STATE"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=8018 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$STATE/fixtures" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=false
export GITLAB_PROPOSALS_ENABLED=false STT_ADAPTER=web_speech STT_ALLOW_CLOUD=false
export M13_ORCHESTRATION_ENABLED=true ENTITY_GRAPH_ENABLED=true
export M14_GRAPH_EVIDENCE_ENABLED=false M14_SEMANTIC_PROFILES_ENABLED=false
exec ../.venv/bin/python -m app
