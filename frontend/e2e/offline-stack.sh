#!/bin/sh
# M13.1 R6.4: the «desktop» / «mobile» projects without a manually started stand. The same OFFLINE configuration as
# `make up` (docker-compose.yml defaults: mock AI, Confluence and GitLab off, M13 flag off — the old assistant path),
# synthetic fixtures/knowledge, no network, no Docker. Selected only with E2E_OFFLINE_STACK=1; every state file lives
# in workspace/e2e-offline (recreated on each start), never the developer's ./workspace or a shared stand.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-offline"
rm -rf "$STATE" && mkdir -p "$STATE"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=8016 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$ROOT/fixtures/knowledge" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json"
export GITLAB_PROPOSALS_ENABLED=false M13_ORCHESTRATION_ENABLED=false
exec ../.venv/bin/python -m app
