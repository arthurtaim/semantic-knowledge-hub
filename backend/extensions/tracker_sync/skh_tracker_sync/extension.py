"""Tracker Sync as an optional SKH module: the object the core's allowlisted registry loads (`EXTENSION`).

Configurations (docs/OPTIONAL_MODULES.md): not installed → the core runs without any of this; installed with
`TRACKER_SYNC=disabled` → the API answers «выключено», no observer, no worker, no schema change; `TRACKER_SYNC=fake` →
the schema is brought up to date (the historical v5 adopted without DDL), then the observer, the synthetic trackers
(FAKE_ONLY) and the engine run. There is deliberately no value for a real tracker (REAL_API_NOT_CONNECTED)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from skh_tracker_sync import __version__
from skh_tracker_sync.migrations import SCHEMA

if TYPE_CHECKING:
    from fastapi import APIRouter

    from app.config import Settings
    from app.domain.models import IntegrationStatus
    from app.extensions.contracts import ExtensionContext
    from app.extensions.schema import ExtensionSchema
    from skh_tracker_sync.module import TrackerModule


# The modes this module version knows (the core does not: it passes TRACKER_SYNC through). A real adapter would add
# its own mode here, with its own settings declared by the module — never by the core.
MODES = ("disabled", "fake")


class TrackerSyncExtension:
    id = "tracker_sync"
    title = "Синхронизация с внешними трекерами"
    version = __version__
    capabilities: tuple[str, ...] = ("project_panel", "task_badges")

    def enabled(self, settings: Settings) -> bool:
        return settings.tracker_sync == "fake"

    def config_problems(self, settings: Settings) -> list[str]:
        """The owner's rule (2026-11-30): the guard blocks ENABLING the sync on an unsuitable public stand — with
        TRACKER_SYNC=disabled the application starts and works exactly as before."""
        if settings.tracker_sync == "disabled":
            return []
        problems: list[str] = []
        if settings.tracker_sync not in MODES:
            return [
                f"TRACKER_SYNC={settings.tracker_sync}: у модуля Tracker Sync {self.version} такого режима нет "
                f"(есть: {', '.join(MODES)}). Реальный трекер не подключён."
            ]
        if settings.work_public_exposure:
            problems.append(
                "TRACKER_SYNC=fake запрещён на публичном стенде (WORK_PUBLIC_EXPOSURE=true): синхронизация с трекером "
                "не даёт новых полномочий публичному демо. Оставьте TRACKER_SYNC=disabled."
            )
        if settings.task_system == "disabled":
            problems.append("TRACKER_SYNC требует модуль задач (TASK_SYSTEM=native).")
        return problems

    def schema(self) -> ExtensionSchema:
        return SCHEMA

    def routers(self) -> Sequence[APIRouter]:
        from skh_tracker_sync.api import router

        return [router]

    def disabled_status(self) -> IntegrationStatus:
        from skh_tracker_sync.module import disabled_status

        return disabled_status()

    def message(self, *, enabled: bool) -> str:
        if enabled:
            return "Модуль включён: только синтетические трекеры (FAKE_ONLY). Реальный трекер не подключён."
        return "Модуль установлен, синхронизация выключена (TRACKER_SYNC=disabled)."

    def activate(self, context: ExtensionContext) -> TrackerModule:
        from skh_tracker_sync.module import TrackerModule

        settings = context.settings
        return TrackerModule(
            context.work,
            state_dir=settings.tracker_fake_state_path,
            interval_seconds=settings.tracker_sync_interval_seconds,
        )


EXTENSION = TrackerSyncExtension()
