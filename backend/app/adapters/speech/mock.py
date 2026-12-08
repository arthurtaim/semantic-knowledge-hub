"""The default `disabled` adapter and the deterministic offline `mock` (tests, E2E, the offline demo)."""

from __future__ import annotations

from app.adapters.speech.base import AudioClip, SpeechProviderError

# One fixed synthetic phrase: Russian with English technical terms, as a real dictation would be. The mock never
# decodes the audio and never opens a socket.
MOCK_TRANSCRIPT = "Какие ограничения у интеграции ARIS и кто владелец Semantic Layer?"

DISABLED_REASON = "Распознавание речи выключено конфигурацией (STT_PROVIDER=disabled)."


class DisabledSpeechProvider:
    name = "disabled"

    def config_problem(self) -> str | None:
        return DISABLED_REASON

    async def transcribe(self, clip: AudioClip) -> str:
        raise SpeechProviderError("speech_unavailable", DISABLED_REASON, 503)


class MockSpeechProvider:
    name = "mock"

    def config_problem(self) -> str | None:
        return None

    async def transcribe(self, clip: AudioClip) -> str:
        return MOCK_TRANSCRIPT
