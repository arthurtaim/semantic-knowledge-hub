"""Every key of deploy/integration/integration.env.example must reach the backend container.

`docker compose --env-file` only substitutes variables; a key the compose files do not list under
`services.backend.environment` silently never reaches the app (the INTEGRATION_PROFILE gap fixed in 3ce4cdd
ran the backend in the offline profile). Commented examples count: they are switched on by uncommenting."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "deploy" / "integration" / "integration.env.example"
COMPOSE_FILES = (ROOT / "docker-compose.yml", ROOT / "docker-compose.integration.yml")
# Consumed by docker compose itself (port binding / project), not by the backend process.
COMPOSE_ONLY = {"FRONTEND_PORT", "BIND_ADDRESS", "SKH_SECRETS_DIR"}


def _example_keys() -> set[str]:
    text = EXAMPLE.read_text(encoding="utf-8")
    return set(re.findall(r"^\s*#?\s*([A-Z][A-Z0-9_]+)=", text, flags=re.M)) - COMPOSE_ONLY


def _backend_environment_keys() -> set[str]:
    keys: set[str] = set()
    for path in COMPOSE_FILES:
        data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        env = data["services"]["backend"].get("environment") or {}
        keys |= set(env) if isinstance(env, dict) else {str(item).split("=", 1)[0] for item in env}
    return keys


def test_every_integration_env_key_reaches_the_backend() -> None:
    keys = _example_keys()
    assert {"INTEGRATION_PROFILE", "GITLAB_URL", "GITLAB_WRITE_ALLOWED_PROJECT_IDS"} <= keys
    missing = sorted(keys - _backend_environment_keys())
    assert missing == [], f"not passed to services.backend.environment: {missing}"
