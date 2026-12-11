"""Bounded model suggestions for staged files (M8). Every value is verified: a title / summary / owner only with a
verbatim quote of the file (else dropped), a type only from `DocType`, a template only among active templates, tags
only short words of the existing vocabulary or of the file. Suggestions are stored as `origin: model` with the
model's confidence and are NEVER applied by themselves — the person accepts each one (an item decision)."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from app.adapters.ai.base import (
    AI_UNAVAILABLE_CODES,
    AIProvider,
    AIProviderError,
    OnboardingAIProvider,
    OnboardingSuggestRequest,
)
from app.adapters.ai.onboarding_protocol import OnboardingReply, parse_reply
from app.domain.models import DocType, UserContext
from app.domain.onboarding import AiUsage, Evidence, FieldSuggestion, SuggestOutcome
from app.domain.ru_dates import normalize_quote, quote_in_text
from app.services.onboarding.analysis import sensitive_kinds

if TYPE_CHECKING:
    from app.services.onboarding.service import OnboardingService

logger = logging.getLogger("skh.onboarding.ai")


MIN_SUMMARY_QUOTE = 20  # characters of a normalized quote that may support a (paraphrased) summary

# The provider cannot serve right now (limit, authorization, reachability, timeout, busy): the next files of the
# request would fail the same way, so they are not sent. A bad reply belongs to ONE file: the request goes on.
# Nothing is retried by itself — a file is sent again only when a person asks again.
STOP_CODES = AI_UNAVAILABLE_CODES | {"ai_busy"}
_REASONS = {
    "ai_rate_limited": "Лимит запросов модели исчерпан.",
    "ai_auth_failed": "Модель отклонила авторизацию: нужен повторный вход или новый ключ доступа.",
    "ai_busy": "Модель занята другими запросами.",
    "ai_timeout": "Модель не ответила вовремя.",
    "ai_invalid_response": "Модель ответила не по формату.",
    "ai_response_too_large": "Модель ответила не по формату: ответ слишком длинный.",
}


def failure_reason(code: str | None) -> str:
    if code in _REASONS:
        return _REASONS[code]
    return "Модель недоступна." if code in AI_UNAVAILABLE_CODES else "Модель вернула ошибку."


def failure_note(code: str | None) -> str:
    """The note of a file whose model call failed — the reason of ITS stored code."""
    return f"{failure_reason(code)} Остаются подсказки по правилам; файл можно отправить модели ещё раз."


def stop_reason(code: str) -> str:
    return (
        f"{failure_reason(code)} Обработка остановлена: следующие файлы модели не отправлялись. Продолжите "
        "позже — файлы с готовыми подсказками повторно не отправляются."
    )


def _counters(ai: dict[str, Any]) -> tuple[int, int]:
    """(calls, failures) of one file. A file analysed before the counters existed: one call, as its state says."""
    state = ai.get("state")
    calls, failures = ai.get("calls"), ai.get("failures")
    return (
        calls if isinstance(calls, int) else int(state in ("done", "failed")),
        failures if isinstance(failures, int) else int(state == "failed"),
    )


def ai_usage(rows: list[Any], limit: int) -> AiUsage:
    usage = AiUsage(documents_limit=limit)
    for row in rows:
        ai = json.loads(row["ai_json"] or "{}")
        calls, failures = _counters(ai)
        usage.documents_done += int(ai.get("state") == "done")
        usage.calls += calls
        usage.failures += failures
        usage.retries += max(0, calls - 1)
    return usage


def _quoted(name: str, value: str | None, quote: str | None, text: str) -> bool:
    """The quote is a fragment of the file AND supports the value: a title / owner must appear inside its quote,
    a summary needs a quote long enough to be evidence."""
    if not (value and quote and quote_in_text(quote, text)):
        return False
    if name == "summary":
        return len(normalize_quote(quote)) >= MIN_SUMMARY_QUOTE
    return normalize_quote(value) in normalize_quote(quote)


class OnboardingSuggester:
    def __init__(self, provider: AIProvider, registry: Any) -> None:
        self.provider = provider
        self._registry = registry

    @property
    def available(self) -> bool:
        return bool(getattr(self.provider, "supports_onboarding_suggestions", False))

    def _request(self, filename: str, text: str, tags: list[str]) -> OnboardingSuggestRequest:
        active = [t for t in self._registry.active().values() if t.listed and t.status == "active"]
        return OnboardingSuggestRequest(
            filename=filename,
            text=text,
            doc_types=tuple(t.value for t in DocType),
            templates=tuple((t.id, t.title) for t in active),
            tags=tuple(tags),
        )

    def verify(
        self, reply: OnboardingReply, path: str, text: str, vocabulary: set[str]
    ) -> list[FieldSuggestion]:
        model = getattr(self.provider, "model", None) or getattr(self.provider, "mode", "model")
        note = f"предложение модели ({model}), не проверено человеком"
        out: list[FieldSuggestion] = []

        def add(name: str, value: Any, quote: str | None = None, confidence: float | None = None) -> None:
            evidence = [Evidence(file=path, snippet=quote[:160])] if quote else []
            out.append(
                FieldSuggestion(
                    field=name,
                    value=value,
                    origin="model",
                    confidence=confidence,
                    evidence=evidence,
                    note=note,
                )
            )

        if reply.doc_type in {t.value for t in DocType}:
            add("type", reply.doc_type, confidence=reply.confidence)
        if reply.template_id and self._registry.get(reply.template_id) is not None:
            add("template_id", reply.template_id, confidence=reply.confidence)
        for name, value, quote in (
            ("title", reply.title, reply.title_quote),
            ("summary", reply.summary, reply.summary_quote),
            ("owner", reply.owner, reply.owner_quote),
        ):
            if _quoted(name, value, quote, text):
                add(name, value, quote)
        words = set(normalize_quote(text).split())
        tags = [t for t in reply.tags if t in vocabulary or normalize_quote(t) in words]
        if tags:
            add("tags", tags)
        return out

    async def run(
        self, service: OnboardingService, user: UserContext, batch_id: str, rows: list[Any]
    ) -> tuple[dict[str, str], str | None, SuggestOutcome]:
        """One call per file of `rows` (unique), in order. The batch budget counts files WITH suggestions; a file
        with suggestions is never sent again; a provider that cannot serve stops the rest of the request."""
        provider: OnboardingAIProvider = self.provider  # type: ignore[assignment]  # checked by `available`
        snapshot = await service.knowledge.snapshot(user)
        vocabulary = sorted({tag for d in snapshot.documents.values() for tag in d.tags})
        documents_done = sum(
            1
            for r in service.store.items(batch_id)
            if json.loads(r["ai_json"] or "{}").get("state") == "done"
        )
        states: dict[str, str] = {}
        notes: list[str] = []
        out = SuggestOutcome()

        def not_sent(item_id: str, note: str | None = None) -> None:
            states[item_id] = "skipped"
            out.not_sent += 1
            if note:
                notes.append(note)

        for row in rows:
            ai = json.loads(row["ai_json"] or "{}")
            if service.is_closed(batch_id):  # cancelled meanwhile: no more staged text leaves (DEF-03/05)
                not_sent(row["id"])
                continue
            if (
                row["parse_status"] not in ("parsed", "conflict")
                or row["content"] is None
                or row["outcome_json"]
            ):
                not_sent(row["id"])
                continue
            # DEF-06: a likely secret — in the text OR in the file name, both go into the prompt — never reaches a model
            if sensitive_kinds(row["content"]) or sensitive_kinds(row["path"]):
                not_sent(
                    row["id"],
                    "Файлы с вероятными секретами или персональными данными модели не отправляются.",
                )
                continue
            if ai.get("state") == "done":  # already suggested: not called again
                states[row["id"]] = "done"
                out.already_done += 1
                continue
            if out.stop_code:  # the provider cannot serve: the rest waits for a later request
                not_sent(row["id"])
                continue
            if documents_done >= service.ai_items:
                not_sent(row["id"], f"Лимит подсказок модели на пакет ({service.ai_items}) исчерпан.")
                continue
            calls, failures = _counters(ai)
            out.calls += 1
            request = self._request(row["path"].rsplit("/", 1)[-1], row["content"], vocabulary)
            try:
                reply = parse_reply(await provider.suggest_onboarding(request))
                if service.is_closed(batch_id):  # cancelled while the model answered: its quotes are not kept
                    states[row["id"]] = "skipped"
                    continue
            except AIProviderError as exc:
                states[row["id"]] = "failed"
                out.failed += 1
                service.store.set_ai(
                    batch_id,
                    row["id"],
                    {
                        "state": "failed",
                        "code": exc.code,
                        "note": failure_note(exc.code),
                        "calls": calls + 1,
                        "failures": failures + 1,
                    },
                )
                logger.info("onboarding ai failed batch=%s code=%s", batch_id, exc.code)
                if exc.code in STOP_CODES:
                    out.stop_code, out.reason = exc.code, stop_reason(exc.code)
                continue
            suggestions = self.verify(reply, row["path"], row["content"], set(vocabulary))
            states[row["id"]] = "done"
            out.done += 1
            documents_done += 1
            service.store.set_ai(
                batch_id,
                row["id"],
                {
                    "state": "done",
                    "suggestions": [s.model_dump() for s in suggestions],
                    "dropped": max(
                        0,
                        sum(1 for v in (reply.title, reply.summary, reply.owner) if v)
                        - sum(1 for s in suggestions if s.field in ("title", "summary", "owner")),
                    ),
                    "note": f"Подсказки модели: {len(suggestions)}; без опоры в тексте отброшено — см. счётчик.",
                    "calls": calls + 1,
                    "failures": failures,
                },
            )
        logger.info(
            "onboarding ai batch=%s calls=%d done=%d already=%d failed=%d not_sent=%d stop=%s",
            batch_id,
            out.calls,
            out.done,
            out.already_done,
            out.failed,
            out.not_sent,
            out.stop_code or "-",
        )
        return states, (" ".join(dict.fromkeys(notes)) or None), out
