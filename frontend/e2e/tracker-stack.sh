#!/bin/sh
# M11-A browser E2E stack: an OFFLINE backend with TRACKER_SYNC=fake — only the synthetic «Тестовый трекер A/B»
# (FAKE_ONLY, in-process), synthetic knowledge fixtures, mock AI. No real tracker, no network, no shared stand.
# Every state file lives in workspace/e2e-tracker (recreated on each start), never the developer's ./workspace.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-tracker"
rm -rf "$STATE" && mkdir -p "$STATE"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=8013 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$ROOT/fixtures/knowledge" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=true
export TRACKER_SYNC=fake TRACKER_SYNC_INTERVAL_SECONDS=0 TRACKER_FAKE_STATE_DIR="$STATE/tracker-fakes"
exec ../.venv/bin/python -m app
