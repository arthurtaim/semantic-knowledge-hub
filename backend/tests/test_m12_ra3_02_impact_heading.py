"""RA3-02 (M12 re-audit #3): «Влияние изменений» (`POST /api/documents/{id}/impact`, any reader, arbitrary text, nothing
stored) projects the M9 entity graph of the proposed text. Its section lookup (`entity_graph._section_of`) ran
`^(#{1,6})\\s+(.+?)\\s*#*\\s*$`, which backtracks cubically on `# a` + N blanks + `b` while holding the GIL: N = 2000
froze the whole backend for 18 s through uvicorn. After PRE-02 every heading is read linearly
(`app/domain/headings.py`), the preview's own heading reader included. Synthetic fixture DEMO-INT-001 only."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import PROJECT_ROOT, write_doc

SOURCE = PROJECT_ROOT / "fixtures" / "knowledge" / "integrations" / "DEMO-INT-001.md"
LIMIT = 2.0  # seconds; the old expression needed ~6 s in-process at 2000 blanks


@pytest.mark.parametrize("blanks", [2000, 20_000])
def test_ra3_02_impact_preview_with_a_long_blank_heading_line_is_fast(
    workspace: Path, client_factory: Callable[..., TestClient], blanks: int
) -> None:
    raw = SOURCE.read_text(encoding="utf-8")
    write_doc(workspace, "DEMO-INT-001.md", raw)
    client = client_factory()
    revision = client.get("/api/documents/DEMO-INT-001").json()["revision"]
    head, separator, body = raw.partition("\n---\n")
    assert separator
    # the heading stands before the quoted relations
    proposed = head + separator + "\n# a" + " " * blanks + "b\n" + body
    started = time.perf_counter()
    response = client.post(
        "/api/documents/DEMO-INT-001/impact", json={"base_revision": revision, "proposed_content": proposed}
    )
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    assert elapsed < LIMIT, elapsed


def test_ra3_02_the_preview_reads_headings_with_the_shared_linear_reader() -> None:
    from app.services.impact import _heading_text

    line = "## a" + " " * 200_000 + "b ##"
    started = time.perf_counter()
    assert _heading_text(line) == "a" + " " * 200_000 + "b"
    assert time.perf_counter() - started < 0.5
