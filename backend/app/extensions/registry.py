"""Discovery and lifecycle of the ALLOWLISTED optional modules (docs/OPTIONAL_MODULES.md).

Only modules named in `KNOWN_EXTENSIONS` (code, not configuration) are ever imported, each from a fixed module path —
no module is loaded from a string in the environment. «Installed» means its Python package is importable (e.g.
`pip install backend/extensions/tracker_sync`); a core-only installation simply lacks the package, and that is not an
error. A module the configuration asks for (e.g. `TRACKER_SYNC=fake`) but that is not installed, or that fails to
import, refuses the start with a clear message (fail closed) — the operator asked for something they would not get.

Lifecycle: `discover()` → `ExtensionHost(settings, discovered)` → `problems()` (start refused if any) → `routers()`
(registered for every installed module) → `activate(work)` (only enabled ones: schema first, then the runtime) →
`start()` / `stop()` with the application."""

from __future__ import annotations

import importlib
import importlib.util
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.extensions.contracts import Extension, ExtensionContext, ExtensionInfo, ExtensionRuntime
from app.extensions.schema import apply_extension_schema

if TYPE_CHECKING:
    from fastapi import APIRouter

    from app.config import Settings
    from app.domain.models import IntegrationStatus
    from app.work.service import WorkService

logger = logging.getLogger("skh.extensions")


@dataclass(frozen=True)
class KnownExtension:
    id: str
    package: str  # the top-level import package (its absence = not installed)
    entry: str  # the module that exposes `EXTENSION`
    title: str
    setting: str  # the configuration key that enables it (named in messages)
    requested: Callable[[Settings], bool]  # whether the configuration asks to enable it


KNOWN_EXTENSIONS: tuple[KnownExtension, ...] = (
    KnownExtension(
        id="tracker_sync",
        package="skh_tracker_sync",
        entry="skh_tracker_sync.extension",
        title="Синхронизация с внешними трекерами",
        setting="TRACKER_SYNC",
        requested=lambda settings: settings.tracker_sync != "disabled",
    ),
)


@dataclass(frozen=True)
class Discovered:
    known: KnownExtension
    extension: Extension | None  # None: not installed, or installed but failed to load (`error`)
    error: str | None = None


def discover(known: Sequence[KnownExtension] = KNOWN_EXTENSIONS) -> list[Discovered]:
    found: list[Discovered] = []
    for item in known:
        if importlib.util.find_spec(item.package) is None:
            found.append(Discovered(item, None))
            continue
        try:
            module = importlib.import_module(item.entry)
            extension: Extension = module.EXTENSION
            if extension.id != item.id:
                raise ValueError(f"expected id {item.id!r}, got {extension.id!r}")
        except Exception as exc:  # an installed but broken module: reported, never half-loaded
            logger.warning("extension %s failed to load: %s", item.id, type(exc).__name__)
            found.append(Discovered(item, None, error=type(exc).__name__))
            continue
        found.append(Discovered(item, extension))
    return found


def not_installed(known: Sequence[KnownExtension] = KNOWN_EXTENSIONS) -> list[Discovered]:
    """Every allowlisted module as absent (tests of a core-only installation inside a full environment)."""
    return [Discovered(item, None) for item in known]


class ExtensionHost:
    def __init__(self, settings: Settings, discovered: Sequence[Discovered]) -> None:
        self.settings = settings
        self.discovered = list(discovered)
        self._runtimes: dict[str, ExtensionRuntime] = {}

    def installed(self) -> list[Extension]:
        return [d.extension for d in self.discovered if d.extension is not None]

    def problems(self) -> list[str]:
        problems: list[str] = []
        for item in self.discovered:
            requested = item.known.requested(self.settings)
            if item.extension is None:
                if requested:
                    why = "не установлен" if item.error is None else f"не загружается ({item.error})"
                    problems.append(
                        f"{item.known.setting} включает модуль «{item.known.title}», но он {why}. Установите модуль "
                        f"или оставьте {item.known.setting}=disabled."
                    )
                continue
            problems.extend(item.extension.config_problems(self.settings))
        return problems

    def routers(self) -> list[APIRouter]:
        return [router for extension in self.installed() for router in extension.routers()]

    def activate(self, work: WorkService, *, work_enabled: bool) -> None:
        """Enabled modules only: bring the module's schema up to date, then build its runtime."""
        for extension in self.installed():
            if not (work_enabled and extension.enabled(self.settings)):
                continue
            schema = extension.schema()
            if schema is not None:
                apply_extension_schema(
                    work.db, schema, backup_before_migrate=self.settings.work_backup_on_migrate
                )
            self._runtimes[extension.id] = extension.activate(
                ExtensionContext(settings=self.settings, work=work)
            )
            logger.info("extension %s %s enabled", extension.id, extension.version)

    def runtime(self, extension_id: str) -> ExtensionRuntime | None:
        return self._runtimes.get(extension_id)

    def info(self) -> list[ExtensionInfo]:
        rows: list[ExtensionInfo] = []
        for item in self.discovered:
            extension = item.extension
            if extension is None:
                rows.append(
                    ExtensionInfo(
                        id=item.known.id,
                        title=item.known.title,
                        installed=item.error is not None,
                        enabled=False,
                        state="error" if item.error is not None else "not_installed",
                        version=None,
                        capabilities=(),
                        message=(
                            "Модуль не установлен."
                            if item.error is None
                            else f"Модуль установлен, но не загружается ({item.error})."
                        ),
                    )
                )
                continue
            enabled = extension.id in self._runtimes
            rows.append(
                ExtensionInfo(
                    id=extension.id,
                    title=extension.title,
                    installed=True,
                    enabled=enabled,
                    state="enabled" if enabled else "disabled",
                    version=extension.version,
                    capabilities=extension.capabilities,
                    message=extension.message(enabled=enabled),
                )
            )
        return rows

    def status_rows(self) -> list[IntegrationStatus]:
        rows: list[IntegrationStatus] = []
        for extension in self.installed():
            runtime = self._runtimes.get(extension.id)
            rows.append(runtime.status() if runtime is not None else extension.disabled_status())
        return rows

    def start(self) -> None:
        for runtime in self._runtimes.values():
            runtime.start()

    async def stop(self) -> None:
        for runtime in self._runtimes.values():
            await runtime.stop()
