#!/bin/sh
# Voice dictation browser E2E stack (docs/SPEECH_TO_TEXT.md): an OFFLINE backend with STT_ADAPTER=web_speech (on-device
# only, STT_ALLOW_CLOUD=false) and mock AI over the synthetic demo base (fixtures/knowledge, `synthetic: true`). The
# browser's SpeechRecognition is replaced by a scripted fake in e2e/dictation.spec.ts. Every state file lives in
# workspace/e2e-dictation-* (recreated on each start), never the developer's ./workspace.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-dictation-$$"
mkdir -p "$STATE"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 APP_PORT=8015 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$ROOT/fixtures/knowledge" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=false
export STT_ADAPTER=web_speech STT_ALLOW_CLOUD=false
exec ../.venv/bin/python -m app
