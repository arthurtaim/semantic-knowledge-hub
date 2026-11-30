"""M11 — synchronisation of SKH «Работа» with an EXTERNAL task tracker (docs/M11_TRACKER_SYNC_ARCHITECTURE.md).

M11-A ships the foundation only: the abstract `TrackerPort`, the pure `MappingEngine`, the transactional outbox and
sync engine over `work.sqlite3`, and two synthetic in-process trackers («Тестовый трекер A/B», FAKE_ONLY). No real
tracker (SberTrack or any other) is connected, called or claimed to be connected. Disabled by default
(`TRACKER_SYNC=disabled`).
"""
