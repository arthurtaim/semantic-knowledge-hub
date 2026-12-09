"""Shared helpers of the perf audit probes (scratch only; never writes into a worktree)."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

S = Path("<audit-evidence>/perf")
AUDIT = Path("<audit-tree>")
BASE = Path("<base-tree>")
TREES = {"audit": AUDIT, "base": BASE}
PY = str(AUDIT / ".venv" / "bin" / "python")


def bench_module():
    """The audited tree's m14_bench generators, loaded by path (data generators only)."""
    spec = importlib.util.spec_from_file_location("m14_bench_gen", AUDIT / "backend/app/evaluation/m14_bench.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stress_corpus(dest: Path) -> Path:
    if dest.exists():
        return dest
    sys.path.insert(0, str(AUDIT / "backend"))
    mod = bench_module()
    mod.stress_corpus(AUDIT / "fixtures" / "knowledge", dest)
    return dest


def app_env(tree: Path, state: Path, corpus: Path, port: int = 18150, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Allowlisted environment (no inheritance of the whole process env)."""
    state.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR") if k in os.environ}
    env["TMPDIR"] = str(S / "state" / "tmp")
    (S / "state" / "tmp").mkdir(parents=True, exist_ok=True)
    env.update(
        {
            "PYTHONPYCACHEPREFIX": str(S / "pycache"),
            "PYTHONPATH": str(tree / "backend"),
            "APP_ENV": "local",
            "APP_HOST": "127.0.0.1",
            "APP_PORT": str(port),
            "AUTH_MODE": "local_demo",
            "AI_PROVIDER": "mock",
            "LOG_LEVEL": "WARNING",
            "PROJECT_ROOT": str(state / "root"),
            "FIXTURES_DIR": str(corpus),
            "LOCAL_KNOWLEDGE_DIR": str(state / "knowledge"),
            "SEARCH_INDEX_PATH": str(state / "search.sqlite3"),
            "APP_STATE_PATH": str(state / "app_state.sqlite3"),
            "PUBLICATION_STATE_PATH": str(state / "publications.sqlite3"),
            "WORK_STATE_PATH": str(state / "work.sqlite3"),
            "CONFLUENCE_MOCK_STATE_PATH": str(state / "mock_confluence_state.json"),
            "CONFLUENCE_MOCK_PAGES_PATH": str(tree / "fixtures" / "confluence_mock" / "pages.yaml"),
            "TRACKER_FAKE_STATE_DIR": str(state / "tracker-fakes"),
            "M13_ORCHESTRATION_ENABLED": "true",
            "M14_GRAPH_EVIDENCE_ENABLED": "true",
            "ENTITY_GRAPH_ENABLED": "true",
            "M14_SEMANTIC_PROFILES_ENABLED": "false",
        }
    )
    (state / "root").mkdir(parents=True, exist_ok=True)
    env.update(extra or {})
    return env


def fresh_state(name: str) -> Path:
    p = S / "state" / name
    shutil.rmtree(p, ignore_errors=True)
    p.mkdir(parents=True)
    return p
