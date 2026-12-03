"""SKH core without, beside and with an optional module (docs/OPTIONAL_MODULES.md, ADR M11-A4).

Core only: nothing here imports the module package. A core-only installation is exercised two ways — in-process with
`not_installed()` (the registry reports every allowlisted module absent) and in a subprocess where importing
`skh_tracker_sync` is impossible, which proves the core never imports it on its own. The truly separate environment
(a virtualenv without the package) is `make core-only-check`."""

from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import InsecureConfigurationError, Settings
from app.extensions.registry import KNOWN_EXTENSIONS, Discovered, KnownExtension, discover, not_installed
from app.main import create_app
from tests.conftest import CLIENT_HEADERS
from tests.test_work_schema_history import make_legacy_v5

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def core_factory(settings_factory: Callable[..., Settings]) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def factory(extensions: list[Discovered] | None = None, **overrides: Any) -> TestClient:
        app = create_app(
            settings_factory(**overrides), extensions=not_installed() if extensions is None else extensions
        )
        client = TestClient(app, base_url="http://localhost", headers=CLIENT_HEADERS)
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def _tables(client: TestClient) -> set[str]:
    with client.app.state.container.work.db.read() as conn:  # type: ignore[attr-defined]
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_core_only_runs_every_core_feature_and_has_no_trace_of_the_module(
    core_factory: Callable[..., TestClient],
) -> None:
    client = core_factory()
    container = client.app.state.container  # type: ignore[attr-defined]
    assert container.work.observer is None and container.extensions.runtime("tracker_sync") is None
    assert not {t for t in _tables(client) if t.startswith(("tracker_", "work_sync_", "work_extension_"))}
    project = client.post("/api/projects", json={"key": "CORE", "title": "Только ядро"}).json()
    task = client.post(f"/api/projects/{project['key']}/tasks", json={"title": "Как раньше"})
    assert task.status_code == 201
    edited = client.patch(
        f"/api/tasks/{task.json()['id']}",
        json={"expected_version": task.json()["version"], "status": "in_progress"},
    )
    assert edited.status_code == 200
    assert client.get("/api/tracker/status").status_code == 404  # the module's API is simply absent
    assert client.get(f"/api/tasks/{task.json()['id']}/tracker").status_code == 404
    assert not [
        r
        for r in client.app.routes
        if getattr(r, "endpoint", None) and "skh_tracker_sync" in r.endpoint.__module__
    ]
    items = client.get("/api/extensions").json()["items"]
    assert [(i["id"], i["installed"], i["enabled"], i["state"], i["capabilities"]) for i in items] == [
        ("tracker_sync", False, False, "not_installed", [])
    ]
    names = [i["name"] for i in client.get("/api/integrations/status").json()["items"]]
    assert "task_tracker_sync" not in names and "task_system" in names
    assert client.get("/api/health").status_code == 200


def test_core_only_refuses_to_enable_a_module_that_is_not_installed(
    settings_factory: Callable[..., Settings],
) -> None:
    with pytest.raises(InsecureConfigurationError, match="не установлен"):
        create_app(settings_factory(tracker_sync="fake"), extensions=not_installed())


def test_core_only_opens_a_legacy_v5_database_and_never_touches_its_sync_tables(
    core_factory: Callable[..., TestClient], settings_factory: Callable[..., Settings]
) -> None:
    path = settings_factory().work_state_file
    path.parent.mkdir(parents=True, exist_ok=True)
    make_legacy_v5(path)

    def sync_state() -> str:
        conn = sqlite3.connect(path)
        try:
            rows = conn.execute("SELECT * FROM tracker_connections ORDER BY 1").fetchall()
            schema = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name LIKE 'tracker_%' ORDER BY name"
            ).fetchall()
            return hashlib.sha256(repr((rows, schema)).encode()).hexdigest()
        finally:
            conn.close()

    before = sync_state()
    client = core_factory()
    project = client.post("/api/projects", json={"key": "LEG", "title": "Старая база"}).json()
    assert (
        client.post(
            f"/api/projects/{project['key']}/tasks", json={"title": "После отключения модуля"}
        ).status_code
        == 201
    )
    assert sync_state() == before  # historical tables kept as they are; no DROP, no write
    assert "work_extension_schema" not in _tables(client)  # nothing adopted without the module
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 5  # the core history is not rewritten
    conn.close()


def test_a_module_that_fails_to_load_is_reported_and_refuses_only_when_enabled(
    core_factory: Callable[..., TestClient], settings_factory: Callable[..., Settings]
) -> None:
    broken = [Discovered(KNOWN_EXTENSIONS[0], None, error="ImportError")]
    client = core_factory(extensions=broken)  # disabled: the core starts, the state is said
    [item] = client.get("/api/extensions").json()["items"]
    assert (item["installed"], item["enabled"], item["state"]) == (True, False, "error")
    with pytest.raises(InsecureConfigurationError, match="не загружается"):
        create_app(settings_factory(tracker_sync="fake"), extensions=broken)


def test_discovery_imports_only_allowlisted_packages_and_absence_is_not_an_error() -> None:
    ghost = KnownExtension(
        id="ghost",
        package="skh_no_such_module",
        entry="skh_no_such_module.extension",
        title="Нет такого",
        setting="GHOST",
        requested=lambda settings: False,
    )
    [found] = discover([ghost])
    assert found.extension is None and found.error is None


def test_the_core_never_imports_the_module_package_on_its_own(tmp_path: Path) -> None:
    """A subprocess in which `skh_tracker_sync` cannot be found at all: the app starts, serves tasks, reports the
    module absent, and no part of it was ever loaded."""
    script = textwrap.dedent(
        f"""
        import sys, importlib.util, json
        # make the installed module package unavailable: drop its editable-install finder (a plain install would be
        # removed from site-packages instead) — from here on it cannot be found, exactly as in a core-only install
        sys.meta_path[:] = [f for f in sys.meta_path if "skh_tracker_sync" not in getattr(f, "__module__", "")]
        sys.path[:] = [p for p in sys.path if "extensions/tracker_sync" not in p]
        assert importlib.util.find_spec("skh_tracker_sync") is None
        from pathlib import Path
        from fastapi.testclient import TestClient
        from app.config import Settings
        from app.main import create_app
        root = Path({str(tmp_path)!r})
        settings = Settings(_env_file=None, app_env="test", project_root=root, local_knowledge_dir=root / "kb",
                            seed_fixtures=False, search_index_path=root / "s.sqlite3", app_state_path=root / "a.sqlite3",
                            publication_state_path=root / "p.sqlite3", work_state_path=root / "w.sqlite3",
                            ai_provider="mock", confluence_connector="disabled", repository_refresh_seconds=0.0)
        (root / "kb").mkdir()
        with TestClient(create_app(settings), base_url="http://localhost", headers={{"X-SKH-Client": "t"}}) as c:
            p = c.post("/api/projects", json={{"key": "ISO", "title": "Изоляция"}}).json()
            t = c.post(f"/api/projects/{{p['key']}}/tasks", json={{"title": "Ядро"}}).status_code
            ext = c.get("/api/extensions").json()["items"]
            tracker = c.get("/api/tracker/status").status_code
        print(json.dumps({{"task": t, "ext": [(e["id"], e["state"]) for e in ext], "tracker": tracker,
                          "loaded": sorted(m for m in sys.modules if m.startswith("skh_tracker_sync"))}}))
        """
    )
    result = subprocess.run(  # noqa: S603 - a fixed interpreter and an inline script
        [sys.executable, "-c", script], cwd=BACKEND, capture_output=True, text=True, check=False, timeout=120
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == (
        '{"task": 201, "ext": [["tracker_sync", "not_installed"]], "tracker": 404, "loaded": []}'
    )
