#!/bin/zsh
# usage: run.sh <tree-dir> <test-dir> [pytest args...]   — runs auditor tests against the given checkout
HARNESS="${0:A:h}/harness"
TREE="${1:A}"; TD="${2:A}"; shift 2
cd "$TD" && PYTHONPATH="$TD:$HARNESS:$TREE/backend" "$TREE/.venv/bin/python" -m pytest -p no:cacheprovider -p no:randomly --rootdir=. -c /dev/null -q -rfEXxs "$@"
