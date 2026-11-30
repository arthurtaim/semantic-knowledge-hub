#!/bin/sh
# SKH core WITHOUT the optional Tracker Sync package (docs/OPTIONAL_MODULES.md): a separate virtualenv gets the core's
# pinned dependencies and the backend only — never backend/extensions/tracker_sync. Then: the package must be
# unimportable, the app must start and serve tasks, and the core test suite (backend/tests) must pass there.
# Usage (repo root): make core-only-check   ·   CORE_ONLY_VENV=<dir> to reuse a venv (default: a fresh temp dir).
set -eu
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
VENV=${CORE_ONLY_VENV:-$(mktemp -d "${TMPDIR:-/tmp}/skh-core-only.XXXXXX")/venv}
PYTHON=${PYTHON:-python3.12}
echo "core-only venv: $VENV"
[ -x "$VENV/bin/python" ] || "$PYTHON" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --disable-pip-version-check -r "$ROOT/backend/requirements-dev.lock"
"$VENV/bin/python" -m pip install -q --disable-pip-version-check --no-deps -e "$ROOT/backend"
cd "$ROOT/backend"
"$VENV/bin/python" - <<'PY'
import importlib.util, sys
assert importlib.util.find_spec("skh_tracker_sync") is None, "the Tracker Sync package is importable here"
print("skh_tracker_sync: not installed (as required)")
PY
"$VENV/bin/python" -m pytest tests -p no:cacheprovider -o addopts="" -q
