"""Grounded assistant routes (+ UI v2: skills and attachments, docs/ui-v2/specs/02_ASSISTANT.md §5)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.adapters.ai.base import AIProviderError, ai_error_status
from app.api.deps import get_container
from app.api.multipart import MultipartError, read_form
from app.api.work import work_principal
from app.authz import Action, ensure_allowed, require
from app.container import Container
from app.domain.models import (
    ATTACHMENT_ID_PATTERN,
    CONVERSATION_ID_PATTERN,
    AskRequest,
    AskResponse,
    UserContext,
)
from app.domain.skills import SKILL_BY_ID, SkillInfo
from app.domain.task_intent import looks_like_create_task
from app.errors import ApiError
from app.services.attachments import AttachmentInfo, valid_conversation_id
from app.services.conversations import (
    BROWSER_HEADER,
    ConversationClear,
    ConversationDetail,
    ConversationList,
    TurnHandle,
    valid_browser_id,
)
from app.services.skills import AskPlan
from app.services.speech import SpeechError, TranscriptionResponse
from app.services.work_skills import global_actions

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

FORM_OVERHEAD_BYTES = 64 * 1024  # multipart headers and the small conversation_id field


async def _plan(container: Container, user: UserContext, payload: AskRequest, request: Request) -> AskPlan:
    """Permission and input checks that must fail as HTTP errors (also before a stream starts)."""
    if "corporate" in payload.sources:
        ensure_allowed(container.policy, user, Action.read_corporate)
    skill = SKILL_BY_ID.get(payload.skill_id or "")
    principal = None
    if skill is not None and skill.is_work:
        # M7: the global Actions of a work skill BEFORE anything else (view_tasks | propose_work [+ edit_task]), and
        # the work principal from THE builder the work API uses (exposure marker, documents) — the project gate is
        # applied by the skill with the chosen project, before any model call.
        for action in global_actions(skill):
            ensure_allowed(container.policy, user, action)
        principal = await work_principal(request, container, user)
    auto_task = (
        principal is None
        and payload.skill_id is None
        and not payload.attachment_ids
        and looks_like_create_task(payload.question)
        and container.policy.allows(user, Action.create_task)
    )
    if (
        auto_task
    ):  # «создай задачу …»: the plan may switch to create_task when this reader may use it (no 403 here)
        principal = await work_principal(request, container, user)
    plan = await container.skills.plan(user, payload, principal, auto_task=auto_task)
    if plan.creates_proposal:  # a skill built on the AI workflows stores a proposal
        ensure_allowed(container.policy, user, Action.create_proposal)
    return plan


def browser_id(request: Request) -> str | None:
    """`X-SKH-Browser`: the per-browser id of the chat history; a malformed value counts as absent."""
    return valid_browser_id(request.headers.get(BROWSER_HEADER))


@router.post("/ask", response_model=AskResponse)
async def ask(
    payload: AskRequest,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> AskResponse:
    """Without the UI v2 fields this is the plain grounded answer, exactly as before. With `skill_id` the
    skill runs on top of the existing pipelines; draft skills return a proposal reference, never apply.
    With `conversation_id` and `X-SKH-Browser` the completed turn is stored in the chat history (v0.7)."""
    plan = await _plan(container, user, payload, request)
    history = container.conversations
    turn = history.begin(user, browser_id(request), plan)
    try:
        response = await container.skills.run(user, plan)
    except AIProviderError as exc:
        status = ai_error_status(exc.code)
        history.fail(turn, exc.code, exc.message, status)
        raise ApiError(status, exc.code, exc.message) from exc
    except ApiError as exc:
        history.fail(turn, exc.code, exc.message, exc.status_code)
        raise
    except Exception:
        history.fail(turn, "internal_error", "Не удалось получить ответ ассистента.", 500)
        raise
    except BaseException:  # cancelled: the client went away
        history.interrupt(turn)
        raise
    history.finish(turn, response.model_dump(mode="json"))
    return response


def _record(container: Container, turn: TurnHandle | None, event: dict[str, Any]) -> bool:
    """Stores the outcome of a terminal stream event; True when the event was terminal."""
    kind = event.get("type")
    if kind == "final":
        container.conversations.finish(turn, event["response"])
        return True
    if kind == "error":
        container.conversations.fail(
            turn,
            str(event.get("code") or "ai_upstream_error"),
            str(event.get("message") or ""),
            int(event.get("status") or 502),
        )
        return True
    return False


@router.post(
    "/ask/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-ndjson": {}}}},
)
async def ask_stream(
    payload: AskRequest,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> StreamingResponse:
    """NDJSON events: `status` (retrieving → generating → validating), `delta` (PRELIMINARY model text, not
    validated), then exactly one `final` (the validated AskResponse, same as /ask) or `error`. Closing the
    connection cancels the generation (the CLI worker kills the process). Input errors (unknown or unavailable
    skill, foreign attachment, …) are HTTP errors before the stream starts. The chat history (v0.7) stores the
    `final` answer (or the `error`); a stream closed before either is an interrupted turn."""
    plan = await _plan(container, user, payload, request)
    turn = container.conversations.begin(user, browser_id(request), plan)

    async def body() -> AsyncIterator[bytes]:
        ended = False
        try:
            # aclosing: a client disconnect closes the whole chain down to the worker (which kills the CLI).
            async with contextlib.aclosing(container.skills.run_stream(user, plan)) as events:
                async for event in events:
                    ended = _record(container, turn, event) or ended
                    yield (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        finally:
            if not ended:
                container.conversations.interrupt(turn)

    return StreamingResponse(
        body(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/skills", response_model=list[SkillInfo])
async def skills(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> list[SkillInfo]:
    """The skill registry with availability in the current AI mode (the UI never hard-codes the list). Work skills
    (M7) also say whether the work module is on and this reader may view / propose at all (read-only exposure → not
    available, with the reason); per-project rights are checked when a project is chosen."""
    principal = await work_principal(request, container, user, with_documents=False)
    return container.skills.catalog(principal)


def _invalid(field: str) -> ApiError:
    return ApiError(
        422,
        "invalid_request",
        "Некорректные параметры запроса.",
        {"fields": [{"loc": ["body", field], "type": "invalid"}]},
    )


@router.post(
    "/attachments",
    response_model=AttachmentInfo,
    status_code=201,
    responses={
        200: {"model": AttachmentInfo, "description": "Файл не принят: `status: error` и `error_code`."},
        201: {"description": "Файл прочитан и сохранён: `status: ready`."},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["conversation_id", "file"],
                        "properties": {
                            "conversation_id": {
                                "type": "string",
                                "pattern": r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$",
                            },
                            "file": {"type": "string", "format": "binary"},
                        },
                    }
                }
            },
        }
    },
)
async def upload_attachment(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> JSONResponse:
    """multipart/form-data: `conversation_id` (send it BEFORE `file`), `file`. A rejected file is an attachment
    object with `status: "error"` and `error_code` (HTTP 200, nothing stored); a read file is `status: "ready"`
    (HTTP 201). Malformed requests are 422; with AI disabled — 503 `assistant_disabled`."""
    if container.assistant.provider.mode == "disabled":
        raise ApiError(503, "assistant_disabled", "Ассистент отключён конфигурацией (AI_PROVIDER=disabled).")
    service = container.attachments
    try:
        form = await read_form(request, max_bytes=service.limits.file_bytes + FORM_OVERHEAD_BYTES)
    except MultipartError as exc:
        raise ApiError(
            422, "invalid_multipart", str(exc) or "Некорректное тело multipart/form-data."
        ) from exc
    conversation_id = form.field("conversation_id")
    if conversation_id is None or not valid_conversation_id(conversation_id):
        raise _invalid("conversation_id")
    if form.truncated:
        cut = form.file("file") or form.partial
        size = form.declared_length or service.limits.file_bytes + 1
        info = service.too_large(
            conversation_id, cut.filename if cut else None, cut.content_type if cut else "", size
        )
    else:
        part = form.file("file")
        if part is None:
            raise _invalid("file")
        info = await service.upload(user, conversation_id, part.filename, part.content_type, part.data)
    return JSONResponse(info.model_dump(mode="json"), status_code=201 if info.status == "ready" else 200)


@router.delete("/attachments/{attachment_id}", status_code=204)
async def delete_attachment(
    attachment_id: Annotated[str, Path(pattern=ATTACHMENT_ID_PATTERN)],
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> Response:
    """Idempotent: 204 also when the attachment was already deleted, expired or never stored (an error result)."""
    container.attachments.delete(user, attachment_id)
    return Response(status_code=204)


# --- voice dictation (docs/SPEECH_TO_TEXT.md): audio in, the text for the composer out — nothing kept ---------------


@router.post(
    "/transcribe",
    response_model=TranscriptionResponse,
    responses={
        413: {"description": "`audio_too_large`: запись больше лимита (по умолчанию 10 МБ)."},
        415: {"description": "`unsupported_audio_format`: не WebM, MP4/M4A, Ogg, WAV, MP3 или FLAC."},
        422: {
            "description": "`invalid_audio`, `audio_too_long`, `empty_transcript`, `audio_rejected`, поля."
        },
        429: {"description": "`speech_busy` / `speech_rate_limited`: повторите через несколько секунд."},
        502: {"description": "`speech_provider_error`, `speech_unreachable`, `speech_auth_failed`."},
        503: {
            "description": "`speech_unavailable`: распознавание выключено или не настроено (причина в тексте)."
        },
        504: {"description": "`speech_timeout`."},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "duration_ms": {"type": "integer", "minimum": 0},
                        },
                    }
                }
            },
        }
    },
)
async def transcribe(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> TranscriptionResponse:
    """multipart/form-data: `file` (one recording) and optional `duration_ms`. Answers `{"text": "..."}` — the text
    goes into the composer and is sent only by the person. Independent of AI_PROVIDER; the audio stays in memory for
    this request only, and neither the audio nor the text is stored or logged."""
    speech = container.speech
    status = speech.status()
    if status.state != "ready":  # before reading the body: nothing is received when the feature is off
        raise ApiError(503, "speech_unavailable", status.reason or "Распознавание речи недоступно.")
    try:
        form = await read_form(
            request, max_bytes=speech.limits.max_audio_bytes + FORM_OVERHEAD_BYTES, max_parts=4
        )
    except MultipartError as exc:
        raise ApiError(
            422, "invalid_multipart", str(exc) or "Некорректное тело multipart/form-data."
        ) from exc
    if form.truncated:
        error = speech.too_large()
        raise ApiError(error.status, error.code, error.message)
    part = form.file("file")
    if part is None:
        raise _invalid("file")
    raw_duration = form.field("duration_ms")
    duration_ms: int | None = None
    if raw_duration is not None:
        # ASCII only: "²" and "١٢٣" pass str.isdigit() too
        ascii_digits = raw_duration.isascii() and raw_duration.isdigit()
        if not ascii_digits or len(raw_duration) > 9:
            raise _invalid("duration_ms")
        duration_ms = int(raw_duration)
    try:
        async with _hang_up_watch(request) as hung_up:
            text = await speech.transcribe(
                part.data,
                declared_type=part.content_type,
                duration_ms=duration_ms,
                is_cancelled=hung_up,
            )
    except SpeechError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from exc
    return TranscriptionResponse(text=text)


@contextlib.asynccontextmanager
async def _hang_up_watch(request: Request) -> AsyncIterator[Callable[[], Awaitable[bool]]]:
    """Tells whether the client hung up (cancel, another dialog, page closed) after the body was read.

    `Request.is_disconnected()` cannot be used: it polls `receive` inside an already cancelled scope, and through the
    app's BaseHTTPMiddleware layers the `http.disconnect` message is dropped there, so it never reports a hang-up. The
    body is read, so the only message still to come is `http.disconnect`: a background reader waits for it."""
    gone = asyncio.Event()

    async def watch() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            await asyncio.sleep(0.05)  # a stray empty body chunk: never spin
        gone.set()

    async def hung_up() -> bool:
        return gone.is_set()

    watcher = asyncio.ensure_future(watch())
    try:
        yield hung_up
    finally:
        watcher.cancel()
        await asyncio.wait([watcher])  # never swallows a cancellation of this request itself
        if not watcher.cancelled():
            watcher.exception()  # retrieved: a failed reader only means that no hang-up was seen


# --- chat history (v0.7): this user's conversations in THIS browser --------------------------------------------


@router.get("/conversations", response_model=ConversationList)
async def conversations(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
    origin: Annotated[Literal["dialog", "document"] | None, Query()] = None,
    document_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ConversationList:
    """Newest first, bounded. Without a valid `X-SKH-Browser` the list is empty (another browser sees nothing)."""
    return await container.conversations.list_conversations(
        user, browser_id(request), origin=origin, document_id=document_id, limit=limit
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def conversation(
    conversation_id: Annotated[str, Path(pattern=CONVERSATION_ID_PATTERN)],
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> ConversationDetail:
    """The stored turns, re-checked for the reader now: an answer relying on a document the reader can no longer
    see is withheld; a changed index generation is noted. 404 `conversation_not_found` for an unknown id, another
    browser's or user's conversation and a missing browser id alike."""
    return await container.conversations.get(user, browser_id(request), conversation_id)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: Annotated[str, Path(pattern=CONVERSATION_ID_PATTERN)],
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> Response:
    """Idempotent 204; deletes the conversation (with its files) only when it is this browser's."""
    container.conversations.delete(user, browser_id(request), conversation_id)
    return Response(status_code=204)


@router.delete("/conversations", response_model=ConversationClear)
async def clear_conversations(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
) -> ConversationClear:
    """«Очистить историю»: every conversation of this user in this browser (other browsers keep theirs)."""
    return ConversationClear(deleted=container.conversations.clear(user, browser_id(request)))


@router.get("/instructions")
async def instructions(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> dict[str, object]:
    """Which runtime policy the assistant uses now (version, files, fallback) — never the prompt text."""
    loaded = container.instructions
    return loaded.describe() if loaded is not None else {"version": "-", "fallback": True, "files": []}
