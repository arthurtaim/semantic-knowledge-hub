"""OpenAI file transcription: `POST {STT_BASE_URL}/audio/transcriptions` with `model=gpt-transcribe`.

Off unless an operator enables it explicitly (docs/SPEECH_TO_TEXT.md): STT_PROVIDER=openai, an API key, the host in
STT_ALLOWED_HOSTS and STT_EXTERNAL_AUDIO_ACK=true outside the offline profile. Until then `config_problem()` names
the missing step and NO request is sent. The same adapter fits a later internal OpenAI-compatible STT: another
STT_BASE_URL / STT_ALLOWED_HOSTS / STT_MODEL, no UI change.

The recording is sent from memory (no temporary file) under a fixed name; redirects are not followed, proxies from
the environment are ignored, the response is read under a byte cap, and neither the audio, the transcript nor a
response body is logged. Deprecated transcription models are refused (they reach end of life in 2027).
"""

from __future__ import annotations

import json
import logging
import re
import ssl
import time
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from app.adapters.speech.base import AudioClip, SpeechProviderError

logger = logging.getLogger("skh.speech.openai")

DEFAULT_MODEL = "gpt-transcribe"
# Deprecated by OpenAI (shutdown 2027-02-26); a dated snapshot of one of them is refused too.
DEPRECATED_MODELS = ("whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_LANGUAGE_RE = re.compile(r"^[a-z]{2}$")
MAX_RESPONSE_BYTES = 256 * 1024


def is_deprecated_model(model: str) -> bool:
    name = model.strip().lower()
    return any(name == old or name.startswith(f"{old}-") for old in DEPRECATED_MODELS)


def endpoint_problem(base_url: str, allowed_hosts: list[str]) -> str | None:
    if not base_url:
        return "STT_BASE_URL не задан."
    parts = urlsplit(base_url)
    if parts.scheme != "https":
        return "STT_BASE_URL должен использовать https."
    if parts.username or parts.password:
        return "STT_BASE_URL не должен содержать учётные данные."
    host = (parts.hostname or "").lower()
    if not host or host not in allowed_hosts:
        return "Хост STT_BASE_URL не входит в STT_ALLOWED_HOSTS: отправка аудио на него не разрешена."
    return None


class OpenAITranscriptionProvider:
    name = "openai"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr,
        allowed_hosts: list[str],
        timeout_seconds: float,
        languages: list[str] | None = None,
        prompt: str = "",
        verify: ssl.SSLContext | bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        blocked_reason: str | None = None,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model.strip()
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._languages = list(languages or [])
        self._prompt = prompt.strip()
        self._verify = verify
        self._transport = transport
        self._max_response_bytes = max_response_bytes
        self._problem = blocked_reason or self._own_problem([h.lower() for h in allowed_hosts])
        self._probe_cache: tuple[float, tuple[bool, str]] | None = None

    def _own_problem(self, allowed_hosts: list[str]) -> str | None:
        problem = endpoint_problem(self._base_url, allowed_hosts)
        if problem:
            return problem
        if not self._api_key.get_secret_value():
            return "Не задан ключ STT_API_KEY (или STT_API_KEY_FILE)."
        if not _MODEL_RE.match(self._model):
            return "STT_MODEL задан некорректно."
        if is_deprecated_model(self._model):
            return f"STT_MODEL={self._model} — устаревающая модель транскрипции; используйте {DEFAULT_MODEL}."
        if any(not _LANGUAGE_RE.match(code) for code in self._languages):
            return "STT_LANGUAGES: ожидаются двухбуквенные коды ISO-639-1 через запятую (например, ru,en)."
        return None

    def config_problem(self) -> str | None:
        return self._problem

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self._api_key.get_secret_value()}",
            },
            timeout=httpx.Timeout(self._timeout),
            follow_redirects=False,
            transport=self._transport,
            trust_env=False,
            verify=self._verify,
        )

    async def probe(self) -> tuple[bool, str]:
        """For the integrations page only: `GET /models` (no audio), cached for a minute. Never called by dictation."""
        if self._problem:
            return False, self._problem
        now = time.monotonic()
        if self._probe_cache and now - self._probe_cache[0] < 60:
            return self._probe_cache[1]
        try:
            async with self._client() as client:
                resp = await client.get("/models", timeout=min(self._timeout, 5.0))
            if resp.status_code == 200:
                result = (True, "Сервис распознавания речи отвечает (проверка /models).")
            elif resp.status_code in (401, 403):
                result = (False, "Сервис распознавания речи отклонил ключ STT_API_KEY.")
            else:
                result = (
                    False,
                    f"Сервис распознавания речи ответил HTTP {resp.status_code} на проверку /models.",
                )
        except httpx.HTTPError:
            result = (False, "Сервис распознавания речи недоступен.")
        self._probe_cache = (now, result)
        return result

    async def transcribe(self, clip: AudioClip) -> str:
        if self._problem:
            raise SpeechProviderError("speech_unavailable", self._problem, 503)
        fields: dict[str, str | list[str]] = {"model": self._model, "response_format": "json"}
        if self._languages:
            # `languages` (an array of ISO-639-1 codes) replaces the old single `language`; never send both.
            fields["languages[]"] = self._languages
        if self._prompt:
            fields["prompt"] = self._prompt
        files = {"file": (clip.filename, clip.data, clip.mime)}
        try:
            async with (
                self._client() as client,
                client.stream("POST", "/audio/transcriptions", data=fields, files=files) as resp,
            ):
                _raise_for_status(resp.status_code)
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self._max_response_bytes:
                        raise SpeechProviderError(
                            "speech_provider_error", "Ответ сервиса распознавания речи превышает лимит."
                        )
        except httpx.TimeoutException as exc:
            raise SpeechProviderError(
                "speech_timeout", "Сервис распознавания речи не ответил вовремя.", 504
            ) from exc
        except httpx.HTTPError as exc:
            raise SpeechProviderError("speech_unreachable", "Сервис распознавания речи недоступен.") from exc
        try:
            text = json.loads(body)["text"]
        except (ValueError, KeyError, TypeError) as exc:
            raise SpeechProviderError(
                "speech_provider_error", "Сервис распознавания речи вернул неожиданный ответ."
            ) from exc
        if not isinstance(text, str):
            raise SpeechProviderError(
                "speech_provider_error", "Сервис распознавания речи вернул неожиданный ответ."
            )
        return text


def _raise_for_status(status: int) -> None:
    if status < 300:
        return
    logger.warning("speech provider answered HTTP %s", status)  # the status only: never the body
    if status in (401, 403):
        raise SpeechProviderError("speech_auth_failed", "Сервис распознавания речи отклонил авторизацию.")
    if status == 429:
        raise SpeechProviderError(
            "speech_rate_limited",
            "Сервис распознавания речи ограничил частоту запросов. Повторите позже.",
            429,
        )
    if status == 413:
        raise SpeechProviderError(
            "audio_too_large", "Запись слишком большая для сервиса распознавания речи.", 413
        )
    if status in (400, 415, 422):
        raise SpeechProviderError(
            "audio_rejected", "Сервис распознавания речи не принял запись. Запишите вопрос ещё раз.", 422
        )
    raise SpeechProviderError(
        "speech_provider_error", f"Сервис распознавания речи вернул ошибку HTTP {status}."
    )
