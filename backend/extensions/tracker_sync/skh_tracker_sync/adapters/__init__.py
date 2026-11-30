"""Synthetic trackers for M11-A (FAKE_ONLY). In-process simulators; no network, no real tracker."""

from skh_tracker_sync.adapters.common import FakeTracker
from skh_tracker_sync.adapters.fake_a import FakeTrackerA
from skh_tracker_sync.adapters.fake_b import FakeTrackerB

FAKE_ADAPTERS: dict[str, type[FakeTracker]] = {
    FakeTrackerA.adapter_id: FakeTrackerA,
    FakeTrackerB.adapter_id: FakeTrackerB,
}

__all__ = ["FAKE_ADAPTERS", "FakeTracker", "FakeTrackerA", "FakeTrackerB"]
