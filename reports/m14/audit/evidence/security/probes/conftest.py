"""Probe harness (auditor scratch): reuse the product's test fixtures; every path goes to pytest's basetemp
(set to the scratch dir on the command line). Nothing is written into the audited worktree."""
from tests.conftest import (  # noqa: F401
    _block_network,
    client_factory,
    full_workspace,
    settings_factory,
    workspace,
)
