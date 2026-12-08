"""SpeechTranscriptionService: voice dictation for the assistant composer (docs/SPEECH_TO_TEXT.md).

One short recording in → one line of text out. The service checks the format by the bytes (not by the client's
label), the size and the declared duration, bounds the number of parallel transcriptions and their wall time, and
cancels the adapter call when the client went away. It keeps nothing: no audio, no transcript, no temporary file;
the log line carries the provider, the container, the byte count and the outcome — never content. The text goes
back into the composer field; the person edits and sends it, so the assistant request schema does not change.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from app.adapters.speech.base import AudioClip, AudioFormat, SpeechProvider, SpeechProviderError

logger = logging.getLogger("skh.speech")

DURATION_SLACK_MS = 2000  # a stop exactly at the limit lands a little past it
CANCEL_POLL_SECONDS = 0.25

# Declared MIME types (parameters such as `codecs=opus` are ignored) → the container the bytes must show.
_DECLARED: dict[str, AudioFormat] = {
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/mp4": "mp4",
    "video/mp4": "mp4",
    "audio/x-m4a": "mp4",
    "audio/m4a": "mp4",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/vnd.wave": "wav",
    "audio/mpeg": "mpeg",
    "audio/mp3": "mpeg",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
}
_UNTYPED = frozenset({"", "application/octet-stream"})
UNSUPPORTED_MESSAGE = "Формат записи не поддерживается: нужны WebM, MP4/M4A, Ogg, WAV, MP3 или FLAC."
Cancelled = Callable[[], Awaitable[bool]]


@dataclass(frozen=True)
class SpeechLimits:
    max_audio_bytes: int = 10 * 1024 * 1024
    max_seconds: int = 90
    max_concurrent: int = 2
    timeout_seconds: float = 30.0


class SpeechStatus(BaseModel):
    """`GET /api/session` → `features.speech_to_text`: the UI shows the microphone only when `state` is not
    `disabled`, and enables it only when `ready` (otherwise `reason` explains why)."""

    state: Literal["disabled", "ready", "unavailable"]
    provider: str
    reason: str | None = None
    max_seconds: int
    max_bytes: int


class TranscriptionResponse(BaseModel):
    text: str


class SpeechError(Exception):
    """A typed failure mapped 1:1 onto an API error `{code, message}`."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def sniff_audio(data: bytes) -> AudioFormat | None:
    """The container by its signature; None for anything else (including Matroska that is not WebM)."""
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm" if b"webm" in data[:128] else None
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "mp4"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:4] == b"fLaC":
        return "flac"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mpeg"
    return None


def normalize_transcript(text: str) -> str:
    """One plain line: control and format characters (newlines, bidi overrides, zero-width marks) become spaces,
    runs of whitespace collapse. `@` and `/` stay literal text — the composer never treats them as commands."""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in text)
    return " ".join(cleaned.split())


class SpeechTranscriptionService:
    def __init__(self, provider: SpeechProvider, limits: SpeechLimits | None = None) -> None:
        self.provider = provider
        self.limits = limits or SpeechLimits()
        self._active = 0

    def status(self) -> SpeechStatus:
        problem = self.provider.config_problem()
        state: Literal["disabled", "ready", "unavailable"] = (
            "disabled" if self.provider.name == "disabled" else "unavailable" if problem else "ready"
        )
        return SpeechStatus(
            state=state,
            provider=self.provider.name,
            reason=problem,
            max_seconds=self.limits.max_seconds,
            max_bytes=self.limits.max_audio_bytes,
        )

    def too_large(self) -> SpeechError:
        megabytes = self.limits.max_audio_bytes // (1024 * 1024)
        limit = f"{megabytes} МБ" if megabytes else f"{self.limits.max_audio_bytes // 1024} КБ"
        return SpeechError(413, "audio_too_large", f"Запись больше {limit}. Сократите вопрос.")

    def validate(self, data: bytes, declared_type: str, duration_ms: int | None) -> AudioClip:
        media = declared_type.split(";", 1)[0].strip().lower()
        declared = _DECLARED.get(media)
        if declared is None and media not in _UNTYPED:
            raise SpeechError(415, "unsupported_audio_format", UNSUPPORTED_MESSAGE)
        if not data:
            raise SpeechError(422, "invalid_audio", "Запись пустая. Запишите вопрос ещё раз.")
        if len(data) > self.limits.max_audio_bytes:
            raise self.too_large()
        if duration_ms is not None and duration_ms > self.limits.max_seconds * 1000 + DURATION_SLACK_MS:
            raise SpeechError(
                422, "audio_too_long", f"Запись длиннее {self.limits.max_seconds} секунд. Сократите вопрос."
            )
        sniffed = sniff_audio(data)
        if sniffed is None:
            raise SpeechError(415, "unsupported_audio_format", UNSUPPORTED_MESSAGE)
        if declared is not None and declared != sniffed:
            raise SpeechError(422, "invalid_audio", "Файл не похож на аудиозапись заявленного формата.")
        return AudioClip(data, sniffed)

    async def transcribe(
        self,
        data: bytes,
        *,
        declared_type: str,
        duration_ms: int | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> str:
        status = self.status()
        if status.state != "ready":
            raise SpeechError(503, "speech_unavailable", status.reason or "Распознавание речи недоступно.")
        clip = self.validate(data, declared_type, duration_ms)
        if self._active >= self.limits.max_concurrent:
            raise SpeechError(
                429,
                "speech_busy",
                "Сервис распознавания речи сейчас занят. Повторите через несколько секунд.",
            )
        self._active += 1
        started = time.monotonic()
        outcome = "error"
        try:
            text = normalize_transcript(await self._run(clip, is_cancelled))
            if not text:
                raise SpeechError(
                    422,
                    "empty_transcript",
                    "Речь не распознана: запись пустая или слишком тихая. Попробуйте ещё раз.",
                )
            outcome = "ok"
            return text
        except SpeechError as exc:
            outcome = exc.code
            raise
        finally:
            self._active -= 1
            logger.info(
                "speech transcription provider=%s format=%s bytes=%d outcome=%s elapsed_ms=%d",
                self.provider.name,
                clip.format,
                len(clip.data),
                outcome,
                int((time.monotonic() - started) * 1000),
            )

    async def _run(self, clip: AudioClip, is_cancelled: Cancelled | None) -> str:
        task = asyncio.ensure_future(self.provider.transcribe(clip))
        try:
            async with asyncio.timeout(self.limits.timeout_seconds):
                while True:
                    done, _ = await asyncio.wait({task}, timeout=CANCEL_POLL_SECONDS)
                    if done:
                        break
                    if is_cancelled is not None and await is_cancelled():
                        raise SpeechError(499, "transcription_cancelled", "Распознавание отменено.")
            return task.result()
        except TimeoutError as exc:
            raise SpeechError(
                504,
                "speech_timeout",
                "Распознавание речи не уложилось в отведённое время. Попробуйте ещё раз.",
            ) from exc
        except SpeechProviderError as exc:
            raise SpeechError(exc.status, exc.code, exc.message) from exc
        except SpeechError:
            raise
        except Exception as exc:
            logger.warning("speech provider failed: %s", type(exc).__name__)  # the type only: never the text
            raise SpeechError(
                502, "speech_provider_error", "Сервис распознавания речи не смог обработать запись."
            ) from exc
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
