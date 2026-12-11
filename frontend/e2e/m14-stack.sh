#!/bin/sh
# M14.1 TS-10 browser E2E stack «on» (port 8017): an OFFLINE backend over the corpora of e2e/support/m14-prepare.sh, mock
# AI, no network, no shared stand; M13 + M14 graph evidence + semantic profiles (with the synthetic scopes file
# fixtures/m14/profile_scopes.yaml) + voice dictation (web_speech, on-device only). Its twin with every M14 flag off is
# e2e/m14-off-stack.sh. Every state file lives in workspace/e2e-m14-on (recreated on each start), never the developer's
# ./workspace. Selected only with E2E_M14=1 (playwright.config.ts «m14» / «m14-mobile»).
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-m14-on"
sh "$ROOT/frontend/e2e/support/m14-prepare.sh" "$ROOT" "$STATE"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=8017 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$STATE/fixtures" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=false
export GITLAB_PROPOSALS_ENABLED=false STT_ADAPTER=web_speech STT_ALLOW_CLOUD=false
export M13_ORCHESTRATION_ENABLED=true ENTITY_GRAPH_ENABLED=true
export M14_GRAPH_EVIDENCE_ENABLED=true M14_SEMANTIC_PROFILES_ENABLED=true
export M14_SEMANTIC_PROFILE_SCOPES_FILE="$ROOT/fixtures/m14/profile_scopes.yaml"
exec ../.venv/bin/python -m app
