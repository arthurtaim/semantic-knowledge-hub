#!/usr/bin/env bash
# `docker compose` for the PERSONAL TEST stack only (project semantic-kb-claude-test). Examples:
#   deploy/claude-test/stack.sh ps
#   deploy/claude-test/stack.sh logs -f claude-worker
#   deploy/claude-test/stack.sh exec -T claude-worker python -m claude_worker check
#   deploy/claude-test/stack.sh restart claude-worker
# With SKH_PUBLIC_ACCESS=true in the env file the public gateway (docker-compose.claude-public.yml) is included.
set -euo pipefail
cd "$(dirname "$0")/../.."
ENV_FILE=${CLAUDE_TEST_ENV:-deploy/claude-test/claude-test.env}
FILES=(-f docker-compose.yml -f docker-compose.claude-test.yml)
if grep -qE '^SKH_PUBLIC_ACCESS=true' "$ENV_FILE" 2>/dev/null; then
  FILES+=(-f docker-compose.claude-public.yml)
fi
# Server-local compose overlays that must survive deploy.sh (never in git), colon-separated absolute paths, e.g. the
# read-only GitLab link:  SKH_EXTRA_COMPOSE_FILES=/opt/skh-gitlab-link/gitlab-link.override.yml
# A listed overlay that is missing stops the command (fail closed) instead of silently falling back to local knowledge.
EXTRA=$(grep -E '^SKH_EXTRA_COMPOSE_FILES=' "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- || true)
IFS=':' read -r -a EXTRA_FILES <<< "$EXTRA"
for f in "${EXTRA_FILES[@]+"${EXTRA_FILES[@]}"}"; do
  [ -n "$f" ] || continue
  case "$f" in /*) ;; *) echo "SKH_EXTRA_COMPOSE_FILES: absolute paths only: $f" >&2; exit 2;; esac
  [ -r "$f" ] || { echo "SKH_EXTRA_COMPOSE_FILES: missing overlay $f — refusing to run without it" >&2; exit 2; }
  FILES+=(-f "$f")
done
exec docker compose -p semantic-kb-claude-test --env-file "$ENV_FILE" "${FILES[@]}" "$@"
