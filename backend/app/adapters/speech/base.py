"""Speech-to-text adapter contract (docs/SPEECH_TO_TEXT.md).

An adapter turns ONE short in-memory recording into text. It never stores the audio or the transcript, never logs
either, and never decides anything about the assistant request: the person edits the text and sends it. The adapter
is independent of `AIProvider` — dictation works with any AI provider, including `disabled`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

AudioFormat = Literal["webm", "mp4", "ogg", "wav", "mpeg", "flac"]

# The MIME type and the file extension an adapter sends for a sniffed container — never the client's file name.
AUDIO_MIME: dict[AudioFormat, str] = {
    "webm": "audio/webm",
    "mp4": "audio/mp4",
    "ogg": "audio/ogg",
    "wav": "audio/wav",
    "mpeg": "audio/mpeg",
    "flac": "audio/flac",
}
AUDIO_EXTENSION: dict[AudioFormat, str] = {
    "webm": "webm",
    "mp4": "mp4",
    "ogg": "ogg",
    "wav": "wav",
    "mpeg": "mp3",
    "flac": "flac",
}


@dataclass(frozen=True)
class AudioClip:
    """A validated recording: the server sniffed `format` from the bytes."""

    data: bytes
    format: AudioFormat

    @property
    def mime(self) -> str:
        return AUDIO_MIME[self.format]

    @property
    def filename(self) -> str:
        return f"speech.{AUDIO_EXTENSION[self.format]}"

    def __repr__(self) -> str:  # never the bytes (a traceback or a debug log must not carry the recording)
        return f"AudioClip(format={self.format!r}, bytes={len(self.data)})"


class SpeechProviderError(Exception):
    """A typed adapter failure. `message` is shown to the person: it never carries a key, a body or a transcript."""

    def __init__(self, code: str, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class SpeechProvider(Protocol):
    name: str  # "disabled" | "mock" | "openai" (a later internal STT adds its own name)

    def config_problem(self) -> str | None:
        """None when the adapter may be used; otherwise the reason, in Russian, without secrets."""
        ...

    async def transcribe(self, clip: AudioClip) -> str: ...
