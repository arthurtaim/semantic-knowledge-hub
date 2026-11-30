"""The minimal contract between the SKH core and an OPTIONAL module (docs/OPTIONAL_MODULES.md).

Deliberately small — it covers what Tracker Sync needs and nothing speculative:
- identity and the UI slots it serves (`capabilities`, reported to the frontend by `/api/extensions`);
- configuration checks (fail closed at start, e.g. no enabling on a public stand);
- its own schema history inside `work.sqlite3` (`app.extensions.schema`);
- API routers (registered when the module is INSTALLED; they answer «выключено» while it is disabled);
- `activate()` — only when ENABLED and after its schema is current: it may attach a task-write observer to
  WorkService (the generic seam `app.work.observer.TaskWriteObserver`) and returns a runtime with start/stop and
  its row for `/api/integrations/status`.

A module never receives more than `ExtensionContext`: the settings and the WorkService. Every task change it makes
goes through WorkService under a server-built integration principal (authorization, field whitelist and audit stay
the core's)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from fastapi import APIRouter

    from app.config import Settings
    from app.domain.models import IntegrationStatus
    from app.extensions.schema import ExtensionSchema
    from app.work.service import WorkService

ExtensionState = Literal["not_installed", "disabled", "enabled", "error"]


@dataclass(frozen=True)
class ExtensionContext:
    settings: Settings
    work: WorkService


class ExtensionRuntime(Protocol):
    """An enabled module's live part (background work, its integration status row)."""

    def start(self) -> None: ...

    async def stop(self) -> None: ...

    def status(self) -> IntegrationStatus: ...


class Extension(Protocol):
    """What an installed module's package exposes as `EXTENSION` (see `app.extensions.registry`)."""

    id: str
    title: str
    version: str
    capabilities: tuple[str, ...]

    def enabled(self, settings: Settings) -> bool: ...

    def config_problems(self, settings: Settings) -> list[str]: ...

    def schema(self) -> ExtensionSchema | None: ...

    def routers(self) -> Sequence[APIRouter]: ...

    def disabled_status(self) -> IntegrationStatus: ...

    def message(self, *, enabled: bool) -> str: ...

    def activate(self, context: ExtensionContext) -> ExtensionRuntime: ...


@dataclass(frozen=True)
class ExtensionInfo:
    """One row of `GET /api/extensions`: what the frontend may offer, never secrets or internals."""

    id: str
    title: str
    installed: bool
    enabled: bool
    state: ExtensionState
    version: str | None
    capabilities: tuple[str, ...]
    message: str
