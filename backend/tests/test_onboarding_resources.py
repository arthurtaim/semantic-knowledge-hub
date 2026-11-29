"""M8 release remediation, phase 2 (independent audit M8–M10): bounded resources of the bulk import — compression
ratio over every ZIP entry and inside DOCX, analysis off the event loop with a per-file deadline and backpressure
(DEF-07). Synthetic files only; sizes are kept small enough for a laptop."""

from __future__ import annotations

import asyncio
import io
import random
import threading
import time
import zipfile
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import CLIENT_HEADERS, TEST_TODAY
from tests.test_onboarding import by_path, upload, zip_bytes

API = "/api/onboarding"
MIB = 1024 * 1024
_SYL = ["ка", "ло", "ми", "на", "ре", "ст", "ви", "да", "по", "ту", "ше", "ля", "ор", "ен", "ин", "ус"]


def prose(n_bytes: int, seed: int, *, links: bool = False) -> str:
    """Synthetic Russian-looking text that compresses like real prose (about 3:1), never like a bomb. `links`: a
    third of the lines also mention document ids and WikiLinks (the costly part of the analysis)."""
    rnd = random.Random(seed)  # noqa: S311 (deterministic test data)
    vocab = ["".join(rnd.choice(_SYL) for _ in range(rnd.randint(2, 4))) for _ in range(3000)]
    out: list[str] = []
    size = 0
    while size < n_bytes:
        words = [rnd.choice(vocab) for _ in range(rnd.randint(8, 16))]
        if links and rnd.random() < 0.3:
            words.insert(
                rnd.randint(0, len(words)), f"[[SEM-STD-00{rnd.randint(1, 3)}]] DEMO-X-{rnd.randint(1, 999)}"
            )
        line = " ".join(words).capitalize() + ".\n"
        out.append(line)
        size += len(line.encode())
    return "".join(out)


def docx_with_body(body: bytes) -> bytes:
    """A DOCX (python-docx's own skeleton) whose document.xml starts with `body` (raw WordprocessingML)."""
    from docx import Document

    seed = io.BytesIO()
    Document().save(seed)
    src = zipfile.ZipFile(io.BytesIO(seed.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            content = src.read(info.filename)
            if info.filename == "word/document.xml":
                content = content.replace(b"<w:body>", b"<w:body>" + body, 1)
            z.writestr(info.filename, content)
    return out.getvalue()


def docx_with_padding(paragraphs: int) -> bytes:
    """A DOCX whose document.xml is inflated by repeated paragraphs (≈ 288:1 for 100 000 of them)."""
    para = b"<w:p><w:r><w:t>SYNTHETIC filler paragraph text for the remediation test.</w:t></w:r></w:p>"
    return docx_with_body(para * paragraphs)


def docx_with_prose(paragraphs: int, seed: int) -> bytes:
    """A DOCX of ordinary text (it compresses like real documents)."""
    lines = prose(paragraphs * 400, seed).splitlines()[:paragraphs]
    return docx_with_body(b"".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>".encode() for line in lines))


def files_upload(client: TestClient, files: list[tuple[str, bytes]]) -> Any:
    return client.post(
        f"{API}/batches",
        files=[("files", (name, data, "application/octet-stream")) for name, data in files],
        data={"source_kind": "files"},
    )


# --- DEF-07 (a): the compression ratio is bounded for every entry and for the archive as a whole ----------------
def test_def07_entries_of_one_mib_and_less_are_ratio_checked(client: TestClient) -> None:
    bomb = zip_bytes({f"z{i}.md": "# Z\n" + "z" * (MIB - 4) for i in range(5)})  # 5 × 1 MiB at ≈ 1000:1
    refused = upload(client, bomb)
    assert refused.status_code == 413 and refused.json()["code"] == "archive_ratio_exceeded"
    assert client.get(f"{API}/batches").json() == []


def test_def07_many_small_highly_compressible_entries_are_refused_as_a_whole(client: TestClient) -> None:
    para = "Синтетический абзац аудита с **разметкой** и [[SEM-STD-001]]. " * 20 + "\n\n"
    files = {f"big/{i:02}.md": f"# Большой {i}\n\n" + para * 30 for i in range(40)}  # 40 × ≈ 60 KB, ≈ 200:1
    assert all(len(v.encode()) < 64 * 1024 for v in files.values())  # each entry alone is under the floor
    refused = upload(client, zip_bytes(files))
    assert refused.status_code == 413 and refused.json()["code"] == "archive_ratio_exceeded"


def test_def07_realistic_text_archives_are_accepted(client: TestClient) -> None:
    files = {f"set/{i:02}.md": f"# Документ {i}\n\n" + prose(150_000, i) for i in range(6)}
    response = upload(client, zip_bytes(files))
    assert response.status_code == 201, response.text
    assert all(i["parse_status"] == "parsed" for i in response.json()["items"])


def test_def07_the_entry_count_is_bounded_before_the_directory_is_parsed(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.onboarding import ingest

    client = client_factory(onboarding_max_files=5)
    data = zip_bytes({f"n{i}.md": f"# {i}\n" for i in range(40)})
    opened: list[int] = []
    real = ingest.zipfile.ZipFile

    def spy(*args: Any, **kwargs: Any) -> Any:
        opened.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(ingest.zipfile, "ZipFile", spy)
    refused = upload(client, data)
    assert refused.status_code == 413 and refused.json()["code"] == "too_many_files"
    assert opened == []  # refused from the end-of-central-directory record alone


# --- DEF-07 (b): a DOCX is held to the M8 budgets inside, not to the assistant attachment limits -----------------
def test_def07_a_docx_that_inflates_beyond_the_ratio_is_one_refused_row(client: TestClient) -> None:
    response = files_upload(
        client, [("big.docx", docx_with_padding(100_000)), ("ok.md", b"# OK\n\nSYNTHETIC.\n")]
    )
    assert response.status_code == 201, response.text
    items = by_path(response.json())
    assert items["ok.md"]["parse_status"] == "parsed"
    assert items["big.docx"]["parse_status"] == "invalid"
    detail = client.get(f"{API}/batches/{response.json()['batch_id']}/items/{items['big.docx']['item_id']}")
    assert [d["code"] for d in detail.json()["diagnostics"]] == ["docx_expansion_exceeded"]


def test_def07_the_inflated_size_of_a_docx_counts_toward_the_expanded_budget(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory(onboarding_expanded_mb=1)
    docx = docx_with_prose(12_000, 7)
    inner = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(docx)).infolist())
    assert len(docx) < MIB < inner  # fits the budget on the wire, not once unpacked (an ordinary ratio)
    refused = files_upload(client, [("a.docx", docx)])
    assert refused.status_code == 413 and refused.json()["code"] == "archive_too_large"


def test_def07_a_normal_docx_is_still_parsed(client: TestClient) -> None:
    response = files_upload(client, [("normal.docx", docx_with_prose(200, 3))])
    assert response.status_code == 201 and response.json()["items"][0]["parse_status"] == "parsed"


# --- DEF-07 (c): analysis runs in a bounded worker with a per-file deadline -------------------------------------
def test_def07_parsing_and_analysis_never_run_on_the_event_loop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import metadata as metadata_module
    from app.services.onboarding import analysis

    seen: list[tuple[str, bool]] = []
    real_parse, real_preview = analysis.parse_file, metadata_module.MetadataService.import_preview

    def parse_spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(("parse", asyncio._get_running_loop() is None))
        return real_parse(*args, **kwargs)

    async def preview_spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append(("preview", asyncio._get_running_loop() is None))
        return await real_preview(self, *args, **kwargs)

    monkeypatch.setattr(analysis, "parse_file", parse_spy)
    monkeypatch.setattr(metadata_module.MetadataService, "import_preview", preview_spy)
    response = upload(client, zip_bytes({"a.md": "# A\n\nSYNTHETIC.\n", "b.md": "# B\n\nSYNTHETIC.\n"}))
    assert response.status_code == 201, response.text
    assert sorted(seen) == [("parse", True), ("parse", True), ("preview", True), ("preview", True)]


def test_def07_a_file_over_the_deadline_is_a_refused_row_and_the_rest_stays(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.onboarding import analysis

    client = client_factory(onboarding_file_seconds=0.3)
    real = analysis.parse_file

    def slow(path: str, *args: Any, **kwargs: Any) -> Any:
        if path == "slow.md":
            time.sleep(1.0)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(analysis, "parse_file", slow)
    response = upload(
        client, zip_bytes({"slow.md": "# Медленный\n\nтекст\n", "ok.md": "# Быстрый\n\nтекст\n"})
    )
    assert response.status_code == 201, response.text
    items = by_path(response.json())
    assert items["ok.md"]["parse_status"] == "parsed" and items["slow.md"]["parse_status"] == "invalid"
    detail = client.get(f"{API}/batches/{response.json()['batch_id']}/items/{items['slow.md']['item_id']}")
    assert [d["code"] for d in detail.json()["diagnostics"]] == ["analysis_timeout"]
    row = client.app.state.container.onboarding.store.items(response.json()["batch_id"])  # type: ignore[attr-defined]
    assert {r["path"]: r["content"] for r in row}["slow.md"] is None


def _async_client(app: Any) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(
        transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS, timeout=120
    )


def test_def07_uploads_beyond_the_worker_pool_wait_then_get_an_honest_503(
    settings_factory: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.onboarding import analysis

    app = create_app(settings_factory(onboarding_analysis_workers=1))
    app.state.container.knowledge.today = lambda: TEST_TODAY
    app.state.container.onboarding.pool.queue_seconds = 0.2
    release = threading.Event()
    real = analysis.parse_file

    def held(path: str, *args: Any, **kwargs: Any) -> Any:
        if path == "held.md":
            release.wait(10)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(analysis, "parse_file", held)

    async def scenario() -> tuple[int, int, str]:
        async with _async_client(app) as ac:
            first = asyncio.create_task(
                ac.post(
                    f"{API}/batches", files=[("files", ("held.md", b"# H\n\nSYNTHETIC.\n", "text/markdown"))]
                )
            )
            await asyncio.sleep(0.3)
            second = await ac.post(
                f"{API}/batches", files=[("files", ("next.md", b"# N\n\nSYNTHETIC.\n", "text/markdown"))]
            )
            release.set()
            done = await first
            return done.status_code, second.status_code, second.json()["code"]

    first_status, second_status, code = asyncio.run(scenario())
    assert first_status == 201
    assert second_status == 503 and code == "onboarding_busy"


def test_def07_a_heavy_upload_does_not_stall_other_requests(
    settings_factory: Callable[..., Settings],
) -> None:
    """The longest event-loop stall while a realistic 4 MB archive is analysed (≈ 1.6 s before the fix)."""
    app = create_app(settings_factory())
    app.state.container.knowledge.today = lambda: TEST_TODAY
    files = {f"big/{i:02}.md": f"# Большой {i}\n\n" + prose(400_000, 50 + i, links=True) for i in range(10)}
    data = zip_bytes(files)

    async def scenario() -> tuple[int, float]:
        async with _async_client(app) as ac:
            await ac.get("/api/health")
            task = asyncio.create_task(
                ac.post(f"{API}/batches", files=[("files", ("b.zip", data, "application/zip"))])
            )
            lags: list[float] = []
            while not task.done():
                started = time.perf_counter()
                await asyncio.sleep(0.01)
                lags.append(time.perf_counter() - started - 0.01)
            return (await task).status_code, max(lags)

    status, stall = asyncio.run(scenario())
    assert status == 201
    assert stall < 0.5, f"event loop stalled for {stall:.2f} s"
