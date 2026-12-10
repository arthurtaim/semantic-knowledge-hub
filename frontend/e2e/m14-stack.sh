#!/bin/sh
# M14.1 TS-10 browser E2E stack: an OFFLINE backend over the same synthetic corpora as the M14 evaluation
# (fixtures/knowledge + fixtures/m14/knowledge + fixtures/m14/evidence) plus the M13 corpus and one E2E-only document
# (every document `synthetic: true`), mock AI,
# no network, no shared stand. `on` (port 8017): M13 + M14 graph evidence + semantic profiles (with the synthetic
# scopes file fixtures/m14/profile_scopes.yaml) + voice dictation (web_speech, on-device only); `off` (port 8018): the
# same stack with every M14 flag off. Every state file lives in workspace/e2e-m14-<mode> (recreated on each start),
# never the developer's ./workspace. Selected only with E2E_M14=1 (playwright.config.ts «m14» / «m14-mobile»).
set -eu
MODE="${1:-on}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$ROOT/workspace/e2e-m14-$MODE"
rm -rf "$STATE" && mkdir -p "$STATE/fixtures"
for corpus in fixtures/knowledge fixtures/m14/knowledge fixtures/m14/evidence; do
  cp -R "$ROOT/$corpus/." "$STATE/fixtures/"
done
# the synthetic M13 corpus (a two-sided conflict the mock provider reaches), without its restricted-document double
cp "$ROOT"/fixtures/m13/knowledge/*.md "$STATE/fixtures/"
rm -f "$STATE/fixtures/PRIVATE-SYS-999.md"
# one E2E-only synthetic document (four parallel flows → more shortest paths than are shown); never in an eval corpus
cp "$ROOT/frontend/e2e/support/m14-corpus/"*.md "$STATE/fixtures/"
cd "$ROOT/backend"
export APP_ENV=test APP_HOST=127.0.0.1 AUTH_MODE=local_demo AI_PROVIDER=mock
export KNOWLEDGE_BACKEND=local LOCAL_KNOWLEDGE_DIR="$STATE/knowledge" FIXTURES_DIR="$STATE/fixtures" SEED_FIXTURES=true
export SEARCH_INDEX_PATH="$STATE/search.sqlite3" APP_STATE_PATH="$STATE/app_state.sqlite3"
export PUBLICATION_STATE_PATH="$STATE/publications.sqlite3" WORK_STATE_PATH="$STATE/work.sqlite3"
export CONFLUENCE_CONNECTOR=disabled CONFLUENCE_MOCK_STATE_PATH="$STATE/mock_confluence_state.json" WORK_SEED_DEMO=false
export GITLAB_PROPOSALS_ENABLED=false STT_ADAPTER=web_speech STT_ALLOW_CLOUD=false
export M13_ORCHESTRATION_ENABLED=true ENTITY_GRAPH_ENABLED=true
if [ "$MODE" = "on" ]; then
  export APP_PORT=8017 M14_GRAPH_EVIDENCE_ENABLED=true M14_SEMANTIC_PROFILES_ENABLED=true
  export M14_SEMANTIC_PROFILE_SCOPES_FILE="$ROOT/fixtures/m14/profile_scopes.yaml"
else
  export APP_PORT=8018 M14_GRAPH_EVIDENCE_ENABLED=false M14_SEMANTIC_PROFILES_ENABLED=false
fi
exec ../.venv/bin/python -m app
