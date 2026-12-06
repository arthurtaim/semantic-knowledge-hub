"""M13 release: `M13_ORCHESTRATION_ENABLED` must reach the backend container of every compose stack.

`docker compose --env-file` only substitutes variables; a key the compose files do not list under
`services.backend.environment` never reaches the app (the INTEGRATION_PROFILE gap fixed in 3ce4cdd). The flag is off
unless the stand's env file says otherwise, no overlay hard-codes it, and the 45 s wall budget of a workflow stays the
code default — it is deliberately not configurable through compose (owner: the budget is fixed)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "docker-compose.yml"
OVERLAYS = tuple(sorted(path for path in ROOT.glob("docker-compose.*.yml")))
CLAUDE_TEST_ENV_EXAMPLE = ROOT / "deploy" / "claude-test" / "claude-test.env.example"


def _backend_environment(path: Path) -> dict[str, str]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    backend = (data.get("services") or {}).get("backend") or {}
    env = backend.get("environment") or {}
    if isinstance(env, dict):
        return {str(key): str(value) for key, value in env.items()}
    pairs = (str(item).partition("=") for item in env)
    return {key: value for key, _, value in pairs}


def test_the_m13_flag_reaches_the_backend_and_is_off_by_default() -> None:
    assert (
        _backend_environment(BASE).get("M13_ORCHESTRATION_ENABLED") == "${M13_ORCHESTRATION_ENABLED:-false}"
    )


def test_no_overlay_hard_codes_the_m13_flag() -> None:
    assert OVERLAYS, "the compose overlays are expected next to docker-compose.yml"
    for overlay in OVERLAYS:
        assert "M13_ORCHESTRATION_ENABLED" not in _backend_environment(overlay), overlay.name


def test_the_workflow_budget_is_not_configurable_through_compose() -> None:
    for path in (BASE, *OVERLAYS):
        assert "M13_ORCHESTRATION_WALL_SECONDS" not in _backend_environment(path), path.name


def test_the_claude_test_env_example_documents_the_flag_off() -> None:
    text = CLAUDE_TEST_ENV_EXAMPLE.read_text(encoding="utf-8")
    assert re.search(r"^M13_ORCHESTRATION_ENABLED=false$", text, flags=re.M)
