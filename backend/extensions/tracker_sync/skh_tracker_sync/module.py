"""The runtime of the optional module (built by `extension.TrackerSyncExtension.activate` only when
TRACKER_SYNC=fake). `disabled` (default): nothing is built — no observer in WorkService, no worker, the API answers
«выключено». `fake`: the observer, the synthetic trackers (FAKE_ONLY), the sync engine, the operator service and, if
an interval is set, a background loop in the backend process.

There is no `real` value: a real tracker adapter does not exist in M11-A (REAL_API_NOT_CONNECTED)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from pathlib import Path

from app.domain.models import IntegrationStatus
from app.work.permissions import WorkPrincipal
from app.work.service import WorkService
from skh_tracker_sync.engine import SyncEngine
from skh_tracker_sync.observer import TrackerObserver
from skh_tracker_sync.service import FakeRegistry, TrackerAdminService

logger = logging.getLogger("skh.tracker")

STATUS_NAME = "task_tracker_sync"
STATUS_TITLE = "Внешний трекер задач (синхронизация)"
CAPABILITIES = ["outbox", "inbox", "initial_sync_preview", "conflicts", "fake_only"]


def disabled_status() -> IntegrationStatus:
    return IntegrationStatus(
        name=STATUS_NAME,
        title=STATUS_TITLE,
        kind="task_tracker",
        state="disabled",
        capabilities=[],
        human_readable_message="Синхронизация с внешним трекером выключена (TRACKER_SYNC=disabled). Реальный трекер не подключён.",
        details={"mode": "disabled", "real_tracker_connected": "false"},
    )


class TrackerModule:
    def __init__(self, work: WorkService, *, state_dir: Path | None, interval_seconds: float) -> None:
        self.work = work
        self.observer = TrackerObserver(work.now)
        work.observer = self.observer  # the WorkService seam: from now on task writes feed the outbox
        self.registry = FakeRegistry(state_dir)
        self.engine = SyncEngine(
            work, self.registry.get, now=work.now, owner=f"backend-{uuid.uuid4().hex[:12]}"
        )
        self.admin = TrackerAdminService(work, self.registry, self.engine, now=work.now)
        self.interval_seconds = interval_seconds
        self._task: asyncio.Task[None] | None = None

    def status(self) -> IntegrationStatus:
        summary = self.admin.status(self.admin_view())
        connections = summary["connections"]
        return IntegrationStatus(
            name=STATUS_NAME,
            title=STATUS_TITLE,
            kind="task_tracker",
            state="mock",  # never «connected»: only synthetic trackers exist in M11-A
            target="mock",  # the module labels its own row: FAKE_ONLY synthetic trackers, read and write
            access="read_write",
            capabilities=CAPABILITIES,
            human_readable_message=(
                "Тестовый трекер (FAKE_ONLY): синхронизация проверяется на синтетических трекерах. "
                "Реальный внешний трекер не подключён."
            ),
            details={
                "mode": "fake",
                "fake_only": "true",
                "real_tracker_connected": "false",
                "connections": str(len(connections)),
                "queue_depth": str(sum(c["queue_depth"] for c in connections)),
                "open_conflicts": str(sum(c["open_conflicts"] for c in connections)),
            },
        )

    def admin_view(self) -> WorkPrincipal:
        return WorkPrincipal(user=self.work.directory.operator, request_id="status")

    # --- the background loop --------------------------------------------------------------------------------
    def start(self) -> None:
        if self.interval_seconds <= 0 or self._task is not None:
            return
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="tracker-sync")
        logger.info("tracker sync worker started (FAKE_ONLY, every %ss)", self.interval_seconds)

    async def _loop(self) -> None:
        while True:
            try:
                await self.engine.tick_all()
            except Exception:  # one bad tick never stops the loop; details stay in the log, not in responses
                logger.exception("tracker sync tick failed")
            await asyncio.sleep(self.interval_seconds)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None
