#!/bin/sh
# Auditor's offline M14 stack (mock AI, M13 + M14 + profiles on), state only in scratch.
set -eu
STATE="<audit-evidence>/tests/e2e-state"
cd "<audit-evidence>/tests/e2e/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=18200 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$STATE/fixtures" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=false
export GITLAB_PROPOSALS_ENABLED=false STT_ADAPTER=disabled
export M13_ORCHESTRATION_ENABLED=true M14_GRAPH_EVIDENCE_ENABLED=true M14_SEMANTIC_PROFILES_ENABLED=true ENTITY_GRAPH_ENABLED=true
export PYTHONDONTWRITEBYTECODE=1
exec ../.venv/bin/python -m app
