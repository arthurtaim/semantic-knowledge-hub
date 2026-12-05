"""DEF-M12-016 (M12 audit, P3): with QUALITY_REVIEW_ENABLED=false «Проверка качества» writes nothing — not even its
schema. The two tables are created at startup only while the feature is on (`CREATE TABLE IF NOT EXISTS`, as before);
switching it off later leaves existing tables and reviews untouched, switching it back on reads them again, and every
route answers 503 `feature_disabled` while it is off (docs/DOCUMENT_QUALITY_REVIEW.md §3). Synthetic fixtures only."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from app.services.quality_review import QualityReviewStore

TABLES = {"quality_reviews", "quality_finding_decisions"}
DOC = "SEM-ARCH-001"


def _db(client: TestClient) -> Path:
    return Path(client.app.state.container.settings.app_state_file)  # type: ignore[attr-defined]


def _tables(db: Path) -> set[str]:
    con = sqlite3.connect(db)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    finally:
        con.close()


def _rows(db: Path) -> list[tuple[object, ...]]:
    con = sqlite3.connect(db)
    try:
        return con.execute(
            "SELECT review_id, target_id, review_json FROM quality_reviews ORDER BY review_id"
        ).fetchall()
    finally:
        con.close()


def _revision(client: TestClient) -> str:
    return str(client.get(f"/api/documents/{DOC}").json()["revision"])


def _assert_disabled(client: TestClient) -> None:
    for method, url, body in (
        ("get", f"/api/documents/{DOC}/quality-review", None),
        ("post", f"/api/documents/{DOC}/quality-review", {"base_revision": _revision(client)}),
        ("get", "/api/drafts/x/quality-review", None),
        ("post", "/api/drafts/x/quality-review", {}),
        ("post", "/api/quality-reviews/r/findings/f/decision", {"decision": "confirmed"}),
    ):
        response = (
            getattr(client, method)(url, json=body) if body is not None else getattr(client, method)(url)
        )
        assert response.status_code == 503 and response.json()["code"] == "feature_disabled", (
            url,
            response.text,
        )


def test_def016_flag_off_creates_no_quality_tables_and_every_route_is_503(
    client_factory: Callable[..., TestClient],
) -> None:
    off = client_factory(quality_review_enabled=False)
    _assert_disabled(off)
    assert not (_tables(_db(off)) & (TABLES | {"quality_reviews_by_target"}))


def test_def016_switching_the_flag_on_later_creates_the_tables_at_startup(
    client_factory: Callable[..., TestClient],
) -> None:
    off = client_factory(quality_review_enabled=False)
    db = _db(off)
    assert not _tables(db) & TABLES
    on = client_factory()  # the same app_state file, the feature switched on
    assert _db(on) == db and _tables(db) >= TABLES and "quality_reviews_by_target" in _tables(db)
    review = on.post(f"/api/documents/{DOC}/quality-review", json={"base_revision": _revision(on)})
    assert review.status_code == 200, review.text
    latest = on.get(f"/api/documents/{DOC}/quality-review").json()["latest"]
    assert latest["review_id"] == review.json()["review_id"]


def test_def016_switching_off_keeps_existing_tables_and_reviews_and_on_again_reads_them(
    client_factory: Callable[..., TestClient],
) -> None:
    on = client_factory()
    review_id = on.post(f"/api/documents/{DOC}/quality-review", json={"base_revision": _revision(on)}).json()[
        "review_id"
    ]
    db = _db(on)
    schema, rows = _tables(db), _rows(db)
    off = client_factory(quality_review_enabled=False)
    _assert_disabled(off)
    assert _tables(db) == schema and _rows(db) == rows
    again = client_factory()
    assert again.get(f"/api/documents/{DOC}/quality-review").json()["latest"]["review_id"] == review_id


def test_def016_a_store_without_its_schema_creates_it_on_first_use(tmp_path: Path) -> None:
    store = QualityReviewStore(tmp_path / "state.sqlite3", create_schema=False)
    try:
        assert not _tables(tmp_path / "state.sqlite3") & TABLES
        assert store.latest("someone", "document", DOC) is None  # a read never fails on a missing table
        assert _tables(tmp_path / "state.sqlite3") >= TABLES
    finally:
        store.close()
