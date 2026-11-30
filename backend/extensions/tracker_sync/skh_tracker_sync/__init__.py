"""Tracker Sync — the OPTIONAL SKH module that synchronises «Работа» with an EXTERNAL task tracker
(docs/OPTIONAL_MODULES.md, docs/M11_TRACKER_SYNC_ARCHITECTURE.md).

An installable package beside the core (`pip install backend/extensions/tracker_sync`); the core runs without it.
It ships the abstract `TrackerPort`, the pure `MappingEngine`, the transactional outbox and sync engine over
`work.sqlite3`, and two synthetic in-process trackers («Тестовый трекер A/B», FAKE_ONLY). No real tracker (SberTrack
or any other) is connected, called or claimed to be connected. Disabled by default (`TRACKER_SYNC=disabled`).
"""

__version__ = "0.1.0"
