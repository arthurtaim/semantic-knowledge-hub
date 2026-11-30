"""The module's tests run inside the SKH monorepo against the core: they reuse the core suite's fixtures (an isolated
workspace, settings, the app client, and the autouse network block). Never run in a core-only environment."""

from tests.conftest import (  # noqa: F401 - fixtures are registered by being imported here
    _block_network,
    client,
    client_factory,
    full_workspace,
    settings_factory,
    workspace,
)
