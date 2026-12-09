"""M12 independent audit — shared conftest. Re-exports the repo's own fixtures (temp workspace seeded from synthetic
core fixtures, outbound network blocked) and the in-process GitLab TEST DOUBLE; adds `make_client`, whose server
exceptions become HTTP 500 responses so a crash is OBSERVED, not re-raised. Own code of the auditor; nothing in the
checkout is modified."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import (  # noqa: F401
    CLIENT_HEADERS,
    TEST_TODAY,
    _block_network,
    client_factory,
    full_workspace,
    make_doc,
    settings_factory,
    workspace,
    write_doc,
)
from tests.support.gitlab_env import gitlab, gitlab_mock  # noqa: F401


@pytest.fixture
def make_client(settings_factory: Callable[..., Any]) -> Iterator[Callable[..., TestClient]]:  # noqa: F811
    clients: list[TestClient] = []

    def factory(**overrides: Any) -> TestClient:
        app = create_app(settings_factory(**overrides))
        app.state.container.knowledge.today = lambda: TEST_TODAY
        c = TestClient(app, base_url="http://localhost", headers=CLIENT_HEADERS, raise_server_exceptions=False)
        c.__enter__()
        clients.append(c)
        return c

    yield factory
    for c in clients:
        c.__exit__(None, None, None)
