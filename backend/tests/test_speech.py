"""Voice dictation: `POST /api/assistant/transcribe`, SpeechTranscriptionService and its adapters (docs/SPEECH_TO_TEXT.md).

Synthetic audio only: a container signature plus filler bytes — the mock never decodes it and the OpenAI adapter is
exercised through `httpx.MockTransport` (no socket is ever opened, see conftest `_block_network`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.adapters.speech.base import AudioClip, SpeechProviderError
from app.adapters.speech.mock import MOCK_TRANSCRIPT, DisabledSpeechProvider, MockSpeechProvider
from app.adapters.speech.openai_transcribe import OpenAITranscriptionProvider
from app.authz import DenyAllPolicy
from app.config import Settings
from app.container import build_speech
from app.services.speech import (
    SpeechError,
    SpeechLimits,
    SpeechTranscriptionService,
    normalize_transcript,
    sniff_audio,
)

AUDIO_MARKER = b"SYNTHETIC-AUDIO-MARKER-7f3a"
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm\x42\x87\x81\x04" + AUDIO_MARKER + b"\x00" * 512
MP4 = b"\x00\x00\x00\x1cftypM4A \x00\x00\x00\x00" + AUDIO_MARKER + b"\x00" * 512
OGG = b"OggS\x00\x02" + AUDIO_MARKER + b"\x00" * 512
WAV = b"RIFF\x24\x08\x00\x00WAVEfmt " + AUDIO_MARKER + b"\x00" * 512
MP3 = b"ID3\x04\x00\x00" + AUDIO_MARKER + b"\x00" * 512
FLAC = b"fLaC\x00\x00\x00\x22" + AUDIO_MARKER + b"\x00" * 512
CLIENT = {"X-SKH-Client": "test"}


def _post(
    client: TestClient, data: bytes, mime: str = "audio/webm;codecs=opus", **fields: str
) -> httpx.Response:
    return client.post(
        "/api/assistant/transcribe",
        data=fields,
        files={"file": ("dictation.webm", data, mime)},
    )


@pytest.fixture
def mock_client(client_factory: Callable[..., TestClient]) -> TestClient:
    return client_factory(stt_provider="mock")


# --- availability and auth ---------------------------------------------------------------------------------------


def test_disabled_by_default_answers_503_before_reading_the_body(client: TestClient) -> None:
    features = client.get("/api/session").json()["features"]
    assert features["speech_to_text"]["state"] == "disabled"
    response = _post(client, WEBM)
    assert response.status_code == 503
    assert response.json()["code"] == "speech_unavailable"
    assert "STT_PROVIDER" in response.json()["message"]


def test_requires_the_ask_assistant_permission(mock_client: TestClient) -> None:
    mock_client.app.state.container.policy = DenyAllPolicy()  # type: ignore[attr-defined]
    response = _post(mock_client, WEBM)
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


def test_requires_the_client_header(settings_factory: Callable[..., Settings]) -> None:
    from app.main import create_app

    app = create_app(settings_factory(stt_provider="mock"))
    with TestClient(app, base_url="http://localhost") as bare:
        response = bare.post("/api/assistant/transcribe", files={"file": ("a.webm", WEBM, "audio/webm")})
    assert response.status_code == 403


def test_session_reports_the_mock_as_ready_with_limits(mock_client: TestClient) -> None:
    feature = mock_client.get("/api/session").json()["features"]["speech_to_text"]
    assert feature == {
        "state": "ready",
        "provider": "mock",
        "reason": None,
        "max_seconds": 90,
        "max_bytes": 10 * 1024 * 1024,
    }


def test_independent_of_the_ai_provider(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(stt_provider="mock", ai_provider="disabled")
    response = _post(client, WEBM)
    assert response.status_code == 200
    assert response.json() == {"text": MOCK_TRANSCRIPT}


# --- formats and limits -----------------------------------------------------------------------------------------


def test_mock_returns_only_the_text(mock_client: TestClient) -> None:
    response = _post(mock_client, WEBM, duration_ms="4200")
    assert response.status_code == 200
    assert response.json() == {"text": MOCK_TRANSCRIPT}


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (WEBM, "audio/webm;codecs=opus"),
        (WEBM, "video/webm"),
        (MP4, "audio/mp4"),
        (MP4, "audio/x-m4a"),
        (OGG, "audio/ogg;codecs=opus"),
        (WAV, "audio/wav"),
        (MP3, "audio/mpeg"),
        (FLAC, "audio/flac"),
        (WEBM, "application/octet-stream"),
    ],
)
def test_accepts_the_supported_containers(mock_client: TestClient, data: bytes, mime: str) -> None:
    assert _post(mock_client, data, mime).status_code == 200


def test_refuses_a_type_outside_the_allowlist(mock_client: TestClient) -> None:
    response = _post(mock_client, WEBM, "text/plain")
    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_audio_format"


def test_refuses_bytes_that_are_no_known_audio_container(mock_client: TestClient) -> None:
    response = _post(mock_client, b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "audio/webm")
    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_audio_format"


def test_refuses_a_signature_that_contradicts_the_declared_type(mock_client: TestClient) -> None:
    response = _post(mock_client, OGG, "audio/webm")
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_audio"


def test_refuses_an_empty_file(mock_client: TestClient) -> None:
    response = _post(mock_client, b"", "audio/webm")
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_audio"


def test_refuses_a_request_without_the_file_part(mock_client: TestClient) -> None:
    response = mock_client.post(
        "/api/assistant/transcribe", data={"duration_ms": "1000"}, files={"x": (None, "1")}
    )
    assert response.status_code == 422
    assert response.json()["details"]["fields"][0]["loc"] == ["body", "file"]


def test_refuses_a_body_that_is_not_multipart(mock_client: TestClient) -> None:
    response = mock_client.post("/api/assistant/transcribe", json={})
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_multipart"


def test_refuses_a_file_over_the_byte_cap(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(stt_provider="mock", stt_max_audio_bytes=64 * 1024)
    response = _post(client, WEBM + b"\x00" * (70 * 1024))
    assert response.status_code == 413
    assert response.json()["code"] == "audio_too_large"


def test_refuses_a_declared_duration_over_the_limit(mock_client: TestClient) -> None:
    response = _post(mock_client, WEBM, duration_ms=str(95_000))
    assert response.status_code == 422
    assert response.json()["code"] == "audio_too_long"
    assert _post(mock_client, WEBM, duration_ms=str(91_000)).status_code == 200  # a stop at 90 s has slack


@pytest.mark.parametrize("duration", ["soon", "²", "١٢٣", "-5", "1e3"])
def test_refuses_a_malformed_duration(mock_client: TestClient, duration: str) -> None:
    response = _post(mock_client, WEBM, duration_ms=duration)  # "²" and "١٢٣" are str.isdigit() but not int()
    assert response.status_code == 422
    assert response.json()["details"]["fields"][0]["loc"] == ["body", "duration_ms"]


def test_sniffing_needs_the_webm_doctype() -> None:
    assert sniff_audio(WEBM) == "webm"
    assert sniff_audio(b"\x1a\x45\xdf\xa3\x9f\x42\x82\x88matroska" + b"\x00" * 64) is None
    assert sniff_audio(MP4) == "mp4"
    assert sniff_audio(b"\xff\xfb\x90\x00" + b"\x00" * 16) == "mpeg"
    assert sniff_audio(b"") is None


def test_transcript_is_one_clean_line_and_keeps_literal_symbols() -> None:
    raw = "  Найди\n@SEM-ARCH-001\tи /навык‮  ARIS\x00 "
    assert normalize_transcript(raw) == "Найди @SEM-ARCH-001 и /навык ARIS"


# --- service: timeout, cancellation, concurrency, provider errors ----------------------------------------------------


class _SlowProvider:
    name = "slow"

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = False

    def config_problem(self) -> str | None:
        return None

    async def transcribe(self, clip: AudioClip) -> str:
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return "готово"


def _service(provider: Any, **limits: Any) -> SpeechTranscriptionService:
    return SpeechTranscriptionService(provider, SpeechLimits(**limits))


@pytest.mark.anyio
async def test_provider_timeout_is_a_typed_504() -> None:
    provider = _SlowProvider()
    service = _service(provider, timeout_seconds=0.05)
    with pytest.raises(SpeechError) as caught:
        await service.transcribe(WEBM, declared_type="audio/webm")
    assert (caught.value.status, caught.value.code) == (504, "speech_timeout")
    assert provider.cancelled


@pytest.mark.anyio
async def test_client_disconnect_cancels_the_provider_call_and_frees_the_slot() -> None:
    provider = _SlowProvider()
    service = _service(provider, max_concurrent=1)
    polls = 0

    async def gone() -> bool:
        nonlocal polls
        polls += 1
        return polls >= 2

    with pytest.raises(SpeechError) as caught:
        await service.transcribe(WEBM, declared_type="audio/webm", is_cancelled=gone)
    assert caught.value.code == "transcription_cancelled"
    assert provider.cancelled
    provider.release.set()
    assert await service.transcribe(WEBM, declared_type="audio/webm") == "готово"  # the slot was released


@pytest.mark.anyio
async def test_a_client_that_hangs_up_cancels_the_provider_call_through_the_real_middleware_stack(
    settings_factory: Callable[..., Settings],
) -> None:
    """The route must see the disconnect through the app's BaseHTTPMiddleware layers (request context, host and CSRF
    guards). Starlette's `Request.is_disconnected()` never reports it there, and a dictation the person cancelled would
    still be sent to the provider and hold a slot until the timeout."""
    from app.main import create_app

    app = create_app(settings_factory(stt_provider="mock"))
    provider = _SlowProvider()
    service = _service(provider, max_concurrent=1)
    app.state.container.speech = service
    boundary = "skh-test-boundary"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="dictation.webm"\r\n'
            "Content-Type: audio/webm\r\n\r\n"
        ).encode()
        + WEBM
        + f"\r\n--{boundary}--\r\n".encode()
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/assistant/transcribe",
        "raw_path": b"/api/assistant/transcribe",
        "query_string": b"",
        "root_path": "",
        "server": ("localhost", 80),
        "client": ("127.0.0.1", 50000),
        "headers": [
            (b"host", b"localhost"),
            (b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
            (b"content-length", str(len(body)).encode()),
            (b"x-skh-client", b"test"),
        ],
    }
    hung_up = asyncio.Event()
    body_sent = False
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await hung_up.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    call = asyncio.ensure_future(app(scope, receive, send))
    await asyncio.wait_for(provider.started.wait(), 5)
    hung_up.set()
    try:
        await asyncio.wait_for(asyncio.shield(call), 3)
    except TimeoutError:
        pass
    finally:
        provider.release.set()
        await call
    assert provider.cancelled, "the provider call outlived the client"
    assert next(m for m in sent if m["type"] == "http.response.start")["status"] == 499
    assert await service.transcribe(WEBM, declared_type="audio/webm") == "готово"  # the slot was released


@pytest.mark.anyio
async def test_concurrency_limit_answers_busy_instead_of_queueing() -> None:
    provider = _SlowProvider()
    service = _service(provider, max_concurrent=1)
    first = asyncio.create_task(service.transcribe(WEBM, declared_type="audio/webm"))
    await provider.started.wait()
    with pytest.raises(SpeechError) as caught:
        await service.transcribe(WEBM, declared_type="audio/webm")
    assert (caught.value.status, caught.value.code) == (429, "speech_busy")
    provider.release.set()
    assert await first == "готово"


@pytest.mark.anyio
async def test_provider_errors_are_typed_and_never_leak_internals() -> None:
    class Failing:
        name = "failing"

        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def config_problem(self) -> str | None:
            return None

        async def transcribe(self, clip: AudioClip) -> str:
            raise self.exc

    typed = _service(Failing(SpeechProviderError("speech_rate_limited", "Сервис ограничил частоту.", 429)))
    with pytest.raises(SpeechError) as caught:
        await typed.transcribe(WEBM, declared_type="audio/webm")
    assert (caught.value.status, caught.value.code) == (429, "speech_rate_limited")

    raw = _service(Failing(RuntimeError("secret internal detail sk-test")))
    with pytest.raises(SpeechError) as caught:
        await raw.transcribe(WEBM, declared_type="audio/webm")
    assert (caught.value.status, caught.value.code) == (502, "speech_provider_error")
    assert "secret" not in caught.value.message


@pytest.mark.anyio
async def test_an_empty_transcript_is_reported_not_returned() -> None:
    class Silent:
        name = "silent"

        def config_problem(self) -> str | None:
            return None

        async def transcribe(self, clip: AudioClip) -> str:
            return " \n "

    with pytest.raises(SpeechError) as caught:
        await _service(Silent()).transcribe(WEBM, declared_type="audio/webm")
    assert (caught.value.status, caught.value.code) == (422, "empty_transcript")


def test_provider_error_reaches_the_client_as_a_structured_error(mock_client: TestClient) -> None:
    class Down:
        name = "down"

        def config_problem(self) -> str | None:
            return None

        async def transcribe(self, clip: AudioClip) -> str:
            raise SpeechProviderError("speech_unreachable", "Сервис распознавания речи недоступен.")

    mock_client.app.state.container.speech = _service(Down())  # type: ignore[attr-defined]
    response = _post(mock_client, WEBM)
    assert response.status_code == 502
    assert set(response.json()) == {"code", "message", "request_id"}
    assert response.json()["code"] == "speech_unreachable"


# --- privacy: nothing kept, nothing logged ------------------------------------------------------------------------


def test_no_audio_or_transcript_in_storage_logs_or_temp_files(
    mock_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a temporary file was created")

    for name in ("NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile", "mkstemp", "mkdtemp"):
        monkeypatch.setattr(tempfile, name, refuse)
    before = {p: p.stat().st_size for p in tmp_path.rglob("*") if p.is_file()}
    caplog.set_level(logging.DEBUG)

    response = _post(mock_client, WEBM, duration_ms="3000")

    assert response.status_code == 200
    assert MOCK_TRANSCRIPT not in caplog.text
    assert AUDIO_MARKER.decode() not in caplog.text
    assert (
        "transcribe" in caplog.text or "speech" in caplog.text
    )  # the request itself is logged, without content
    after = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert {p for p in after if p not in before} <= {
        p for p in after if p.suffix in (".sqlite3-wal", ".sqlite3-shm")
    }
    for path in after:
        blob = path.read_bytes()
        assert AUDIO_MARKER not in blob, path
        assert MOCK_TRANSCRIPT.encode() not in blob, path


# --- configuration and the OpenAI adapter ---------------------------------------------------------------------------


def _openai_settings(settings_factory: Callable[..., Settings], **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "stt_provider": "openai",
        "stt_api_key": "sk-test-not-a-real-key",
        "stt_allowed_hosts": "api.openai.com",
        "stt_external_audio_ack": True,
        "integration_profile": "live_read_only",
    }
    values.update(overrides)
    return settings_factory(**values)


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"stt_external_audio_ack": False}, "STT_EXTERNAL_AUDIO_ACK"),
        ({"integration_profile": "offline"}, "INTEGRATION_PROFILE=offline"),
        ({"stt_api_key": ""}, "STT_API_KEY"),
        ({"stt_allowed_hosts": ""}, "STT_ALLOWED_HOSTS"),
        ({"stt_base_url": "http://api.openai.com/v1"}, "https"),
        ({"stt_base_url": "https://user:pw@api.openai.com/v1"}, "учётные данные"),
        ({"stt_model": "whisper-1"}, "устаревающ"),
        ({"stt_model": "gpt-4o-mini-transcribe-2025-03-20"}, "устаревающ"),
    ],
)
def test_openai_is_unavailable_with_a_reason_until_explicitly_allowed(
    settings_factory: Callable[..., Settings], overrides: dict[str, Any], needle: str
) -> None:
    status = build_speech(_openai_settings(settings_factory, **overrides)).status()
    assert status.state == "unavailable"
    assert status.reason is not None and needle in status.reason
    assert "sk-test" not in status.reason


def test_openai_is_ready_when_configured_and_the_app_still_starts(
    settings_factory: Callable[..., Settings],
) -> None:
    assert build_speech(_openai_settings(settings_factory)).status().state == "ready"
    from app.main import create_app

    app = create_app(
        _openai_settings(settings_factory, stt_external_audio_ack=False, integration_profile="offline")
    )
    with TestClient(app, base_url="http://localhost", headers=CLIENT) as c:
        feature = c.get("/api/session").json()["features"]["speech_to_text"]
        assert feature["state"] == "unavailable"
        response = _post(c, WEBM)
        assert response.status_code == 503
        assert "STT_EXTERNAL_AUDIO_ACK" in response.json()["message"]
        row = next(
            i for i in c.get("/api/integrations/status").json()["items"] if i["name"] == "speech_to_text"
        )
        assert row["state"] == "error"
        assert "sk-test" not in json.dumps(row)


def test_integration_row_only_when_configured(client: TestClient, mock_client: TestClient) -> None:
    names = {i["name"] for i in client.get("/api/integrations/status").json()["items"]}
    assert "speech_to_text" not in names
    row = next(
        i
        for i in mock_client.get("/api/integrations/status").json()["items"]
        if i["name"] == "speech_to_text"
    )
    assert (row["state"], row["target"]) == ("mock", "local")


def test_api_key_can_come_from_a_file(settings_factory: Callable[..., Settings], tmp_path: Path) -> None:
    secret = tmp_path / "stt.key"
    secret.write_text("sk-from-file\n", encoding="utf-8")
    settings = _openai_settings(settings_factory, stt_api_key="", stt_api_key_file=str(secret))
    assert settings.stt_api_key.get_secret_value() == "sk-from-file"
    with pytest.raises(ValueError, match="STT_API_KEY_FILE"):
        _openai_settings(settings_factory, stt_api_key_file=str(secret))


def _adapter(
    handler: Callable[[httpx.Request], httpx.Response], **overrides: Any
) -> OpenAITranscriptionProvider:
    values: dict[str, Any] = {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-transcribe",
        "api_key": SecretStr("sk-test-not-a-real-key"),
        "allowed_hosts": ["api.openai.com"],
        "timeout_seconds": 5.0,
        "transport": httpx.MockTransport(handler),
    }
    values.update(overrides)
    return OpenAITranscriptionProvider(**values)


def _multipart_fields(request: httpx.Request) -> dict[str, list[str]]:
    content_type = request.headers["content-type"]
    boundary = content_type.split("boundary=")[1].encode()
    fields: dict[str, list[str]] = {}
    for chunk in request.content.split(b"--" + boundary):
        if b"Content-Disposition" not in chunk:
            continue
        head, _, body = chunk.partition(b"\r\n\r\n")
        name = head.split(b'name="')[1].split(b'"')[0].decode()
        if b"filename=" in head:
            filename = head.split(b'filename="')[1].split(b'"')[0].decode()
            mime = head.split(b"Content-Type: ")[1].split(b"\r\n")[0].decode()
            fields.setdefault(name, []).append(f"{filename}|{mime}|{len(body.rstrip(b'\r\n'))}")
        else:
            fields.setdefault(name, []).append(body.rstrip(b"\r\n").decode())
    return fields


@pytest.mark.anyio
async def test_openai_adapter_sends_a_file_transcription_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"text": "Покажи lineage витрины", "usage": {"seconds": 3}})

    adapter = _adapter(handler, languages=["ru", "en"])
    text = await adapter.transcribe(AudioClip(WEBM, "webm"))

    assert text == "Покажи lineage витрины"
    request = seen[0]
    assert (request.method, str(request.url)) == ("POST", "https://api.openai.com/v1/audio/transcriptions")
    assert request.headers["authorization"] == "Bearer sk-test-not-a-real-key"
    fields = _multipart_fields(request)
    assert fields["model"] == ["gpt-transcribe"]
    assert fields["response_format"] == ["json"]
    assert fields["languages[]"] == ["ru", "en"]
    assert "language" not in fields
    assert fields["file"] == [f"speech.webm|audio/webm|{len(WEBM)}"]


@pytest.mark.anyio
async def test_openai_adapter_sends_no_language_hint_by_default() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"text": "ok"})

    await _adapter(handler).transcribe(AudioClip(MP4, "mp4"))
    fields = _multipart_fields(seen[0])
    assert not {"languages[]", "language", "prompt"} & set(fields)
    assert fields["file"][0].startswith("speech.mp4|audio/mp4|")


@pytest.mark.parametrize(
    ("response", "code", "status"),
    [
        (httpx.Response(401, json={"error": {"message": "bad key sk-test"}}), "speech_auth_failed", 502),
        (httpx.Response(429), "speech_rate_limited", 429),
        (httpx.Response(400, json={"error": {"message": "Invalid file format."}}), "audio_rejected", 422),
        (httpx.Response(413), "audio_too_large", 413),
        (httpx.Response(500), "speech_provider_error", 502),
        (
            httpx.Response(302, headers={"location": "https://elsewhere.example/"}),
            "speech_provider_error",
            502,
        ),
        (httpx.Response(200, content=b"not json"), "speech_provider_error", 502),
        (httpx.Response(200, json={"no_text": 1}), "speech_provider_error", 502),
        (
            httpx.Response(200, content=b'{"text": "' + b"a" * (300 * 1024) + b'"}'),
            "speech_provider_error",
            502,
        ),
    ],
)
@pytest.mark.anyio
async def test_openai_adapter_maps_failures(response: httpx.Response, code: str, status: int) -> None:
    with pytest.raises(SpeechProviderError) as caught:
        await _adapter(lambda request: response).transcribe(AudioClip(WEBM, "webm"))
    assert (caught.value.code, caught.value.status) == (code, status)
    assert "sk-test" not in caught.value.message


@pytest.mark.anyio
async def test_openai_adapter_maps_transport_failures() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SpeechProviderError) as caught:
        await _adapter(timeout).transcribe(AudioClip(WEBM, "webm"))
    assert (caught.value.code, caught.value.status) == ("speech_timeout", 504)
    with pytest.raises(SpeechProviderError) as caught:
        await _adapter(refused).transcribe(AudioClip(WEBM, "webm"))
    assert (caught.value.code, caught.value.status) == ("speech_unreachable", 502)


@pytest.mark.anyio
async def test_openai_adapter_never_calls_out_when_misconfigured() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    adapter = _adapter(handler, allowed_hosts=[])
    assert adapter.config_problem() is not None
    with pytest.raises(SpeechProviderError) as caught:
        await adapter.transcribe(AudioClip(WEBM, "webm"))
    assert caught.value.code == "speech_unavailable"


@pytest.mark.anyio
async def test_openai_probe_checks_models_without_audio() -> None:
    seen: list[httpx.Request] = []

    def ok(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": []})

    assert (await _adapter(ok).probe())[0] is True
    assert [(r.method, str(r.url)) for r in seen] == [("GET", "https://api.openai.com/v1/models")]
    assert seen[0].content == b""
    rejected, note = await _adapter(lambda request: httpx.Response(401)).probe()
    assert rejected is False and "STT_API_KEY" in note


def test_disabled_and_mock_providers() -> None:
    assert DisabledSpeechProvider().config_problem() is not None
    assert MockSpeechProvider().config_problem() is None
    assert asyncio.run(MockSpeechProvider().transcribe(AudioClip(WEBM, "webm"))) == MOCK_TRANSCRIPT
