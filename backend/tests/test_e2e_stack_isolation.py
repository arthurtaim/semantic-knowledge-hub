"""The GitLab-mock E2E stack (`frontend/e2e/gitlab-stack.sh`, started by `make e2e`) must keep EVERY state file in its
own throw-away directory. A state path it leaves unset falls back to the default `./workspace/…` — the developer's own
local demo state (AGENTS.md: test fixtures never overwrite a developer workspace). The work database is opened,
migrated and seeded with demo projects at start-up, so a missing WORK_STATE_PATH wrote into `workspace/work.sqlite3`."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.config import Settings
from tests.conftest import PROJECT_ROOT

GITLAB_STACK = PROJECT_ROOT / "frontend" / "e2e" / "gitlab-stack.sh"
TRACKER_STACK = (
    PROJECT_ROOT / "frontend" / "e2e" / "tracker-stack.sh"
)  # M11-A browser E2E (TRACKER_SYNC=fake)
E2E_DIR = PROJECT_ROOT / "frontend" / "e2e"
PLAYWRIGHT_CONFIG = PROJECT_ROOT / "frontend" / "playwright.config.ts"
# Every stack Playwright starts by itself (M13.1 release integration: the dictation stack of main and the M13.1 offline
# stack both took :8015 / :5179).
STACKS = sorted(E2E_DIR.glob("*-stack.sh"))
# The developer's own stacks: `make up` (:8000 / :5173), the Docker mock stack (:5174), the personal Claude test stack
# (:5180). An E2E stack never binds them, so a test never reaches a developer's or another project's server.
DEVELOPER_PORTS = {8000, 5173, 5174, 5180}


def _exported(script: Path = GITLAB_STACK) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in script.read_text(encoding="utf-8").splitlines():
        if not line.startswith("export "):
            continue
        for name, value in re.findall(r"([A-Z][A-Z0-9_]*)=(\"[^\"]*\"|'[^']*'|\S+)", line):
            values[name] = value.strip("\"'")
    return values


@pytest.mark.parametrize("script", STACKS, ids=[path.stem for path in STACKS])
def test_gitlab_e2e_stack_keeps_every_state_file_in_its_own_directory(script: Path) -> None:
    exported = _exported(script)
    state_settings = sorted(
        name.upper()
        for name in Settings.model_fields
        if name.endswith("_state_path") or name == "search_index_path"
    )
    assert "WORK_STATE_PATH" in state_settings
    for name in state_settings:
        assert name in exported, (
            f"{name} is not set in {script.name}: it would use the developer's ./workspace"
        )
        assert exported[name].startswith("$STATE/"), (
            f"{name}={exported[name]} is outside the E2E state directory"
        )
    if script == TRACKER_STACK:  # the synthetic trackers' own state too
        assert exported["TRACKER_FAKE_STATE_DIR"].startswith("$STATE/")
        assert exported["TRACKER_SYNC"] == "fake" and exported["APP_HOST"] == "127.0.0.1"


def _web_servers() -> list[dict[str, str]]:
    """The `webServer` entries of the Playwright config: command, health / page URL, the Vite proxy target and port."""
    text = PLAYWRIGHT_CONFIG.read_text(encoding="utf-8")
    body = text[text.index("webServer: [") : text.index("projects: [")]
    entries = []
    for block in re.split(r"\n\s*\{\n", body)[1:]:
        entry = {
            key: value
            for key, value in re.findall(r'(command|url|SKH_BACKEND_URL|FRONTEND_PORT): "([^"]*)"', block)
        }
        reuse = re.search(r"reuseExistingServer: (\w+)", block)
        entry["reuse"] = reuse.group(1) if reuse else "missing"
        entries.append(entry)
    return entries


def test_every_e2e_stack_has_its_own_ports_and_never_reuses_a_running_server() -> None:
    """M13.1 release integration: two stacks on one port would answer each other's tests, and a stack that reused a
    running server would test whatever listens there — a developer's stand or another project."""
    assert len(STACKS) >= 5, [path.name for path in STACKS]
    backend_port = {path.name: int(_exported(path)["APP_PORT"]) for path in STACKS}
    assert len(set(backend_port.values())) == len(backend_port), backend_port
    servers = _web_servers()
    assert servers and all(server["reuse"] == "false" for server in servers), servers
    started = {}
    for index, server in enumerate(servers):
        script = re.fullmatch(r"sh e2e/([a-z0-9-]+\.sh)", server.get("command", ""))
        if script is None:
            continue
        port = backend_port[script.group(1)]
        assert server["url"] == f"http://127.0.0.1:{port}/api/health", (script.group(1), server)
        vite = servers[index + 1]  # the Vite dev server of the same stack proxies /api to THAT backend
        assert vite["command"] == "npx vite" and vite["SKH_BACKEND_URL"] == f"http://127.0.0.1:{port}", vite
        assert vite["url"] == f"http://127.0.0.1:{vite['FRONTEND_PORT']}", vite
        started[script.group(1)] = (port, int(vite["FRONTEND_PORT"]))
    ports = [port for pair in started.values() for port in pair]
    assert len(ports) == len(set(ports)), started
    assert not set(ports) & DEVELOPER_PORTS, started
    assert set(started) == set(backend_port), started  # every stack script is started by the config
