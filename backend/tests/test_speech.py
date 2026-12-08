"""Voice dictation (docs/SPEECH_TO_TEXT.md): speech is recognised IN THE BROWSER (Web Speech API). The server only tells
the composer which browser adapter to use and whether the browser's cloud recognition is allowed — it never receives
audio or a transcript, so it has no route for them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings


def test_dictation_is_off_by_default(client: TestClient) -> None:
    features = client.get("/api/session").json()["features"]
    assert features["speech_to_text"] == {"adapter": "disabled", "allow_cloud": False}


@pytest.mark.parametrize("adapter", ["web_speech", "sber_browser"])
def test_the_session_names_the_configured_browser_adapter(
    client_factory: Callable[..., TestClient], adapter: str
) -> None:
    client = client_factory(stt_adapter=adapter)
    features = client.get("/api/session").json()["features"]
    # local recognition only: the browser's cloud service is not allowed unless the configuration says so
    assert features["speech_to_text"] == {"adapter": adapter, "allow_cloud": False}


def test_cloud_recognition_in_the_browser_needs_an_explicit_setting(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory(stt_adapter="web_speech", stt_allow_cloud=True)
    features = client.get("/api/session").json()["features"]
    assert features["speech_to_text"] == {"adapter": "web_speech", "allow_cloud": True}


@pytest.mark.parametrize("value", ["openai", "mock", "chrome", ""])
def test_an_unknown_adapter_is_refused_at_start(
    settings_factory: Callable[..., Settings], value: str
) -> None:
    with pytest.raises(ValidationError):
        settings_factory(stt_adapter=value)


def test_the_server_takes_no_audio(client: TestClient) -> None:
    """No transcription route, no speech service: audio and transcripts never reach the backend."""
    app: Any = client.app
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not [path for path in paths if "transcri" in path or "speech" in path]
    assert not hasattr(app.state.container, "speech")
    response = client.post("/api/assistant/transcribe", files={"file": ("a.webm", b"\x1a\x45\xdf\xa3")})
    assert response.status_code in {404, 405}
