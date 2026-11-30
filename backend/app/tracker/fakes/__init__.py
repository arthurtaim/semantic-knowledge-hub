"""Synthetic trackers for M11-A (FAKE_ONLY). In-process simulators; no network, no real tracker."""

from app.tracker.fakes.alpha import FakeTrackerA
from app.tracker.fakes.bravo import FakeTrackerB
from app.tracker.fakes.common import FakeTracker

FAKE_ADAPTERS: dict[str, type[FakeTracker]] = {
    FakeTrackerA.adapter_id: FakeTrackerA,
    FakeTrackerB.adapter_id: FakeTrackerB,
}

__all__ = ["FAKE_ADAPTERS", "FakeTracker", "FakeTrackerA", "FakeTrackerB"]
