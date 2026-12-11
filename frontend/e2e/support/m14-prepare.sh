#!/bin/sh
# M14.1 TS-10: the synthetic corpora of both M14 E2E stacks (e2e/m14-stack.sh «on», e2e/m14-off-stack.sh «off»), copied into
# the stack's own state directory, which is recreated on each start: the same corpora as the M14 evaluation
# (fixtures/knowledge + fixtures/m14/knowledge + fixtures/m14/evidence), the M13 corpus without its restricted-document
# double and one E2E-only document. Every document is `synthetic: true`.
# usage: m14-prepare.sh <repository root> <state directory>
set -eu
ROOT="$1"
STATE="$2"
rm -rf "$STATE" && mkdir -p "$STATE/fixtures"
for corpus in fixtures/knowledge fixtures/m14/knowledge fixtures/m14/evidence; do
  cp -R "$ROOT/$corpus/." "$STATE/fixtures/"
done
# the synthetic M13 corpus (a two-sided conflict the mock provider reaches), without its restricted-document double
cp "$ROOT"/fixtures/m13/knowledge/*.md "$STATE/fixtures/"
rm -f "$STATE/fixtures/PRIVATE-SYS-999.md"
# one E2E-only synthetic document (four parallel flows → more shortest paths than are shown); never in an eval corpus
cp "$ROOT/frontend/e2e/support/m14-corpus/"*.md "$STATE/fixtures/"
