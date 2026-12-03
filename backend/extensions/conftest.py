"""Optional modules' test suites run only where the module package is installed: in a core-only environment their
directories are not collected at all (a plain `pytest` there runs the core suite)."""

import importlib.util

collect_ignore_glob = [] if importlib.util.find_spec("skh_tracker_sync") is not None else ["tracker_sync/*"]
