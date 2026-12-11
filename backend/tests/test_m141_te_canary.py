"""M14.1 independent test pass — canaries (T55).

A secret-looking value in the process environment and a unique phrase in a document the reader may not see must never
reach what the model receives (every argument of every provider call is recorded), the logs (every logger, DEBUG), the
answer or its trace — on the M14 graph path, the research path and the stream. Deterministic: the mock provider, the
two-reader ACL double, no network."""

from __future__ import annotations

import inspect
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.support import m141_te as te
from tests.test_m141_te_graph_answers import _integration, _sys

ENV_CANARY = f"te-env-canary-{uuid.uuid4().hex}"
DOC_CANARY = f"tecanary{uuid.uuid4().hex[:12]}"
SECRET_DOC = "TEK-INT-002"


def _world(root: Path) -> Path:
    secret = _integration(
        SECRET_DOC, "INT-TEK-CORE-VAULT", "Ядро в хранилище ключей", [("reads_from", "SYS-TEK-CORE")]
    ).replace("tags: [тест]", "tags: [restricted]")
    secret = secret.replace(
        "передаёт данные по расписанию.",
        f"передаёт данные по расписанию. Кодовое слово выгрузки {DOC_CANARY}.",
    )
    return te.world(
        root,
        {
            "TEK-SRC-001": _sys("TEK-SRC-001", "SYS-TEK-CORE", "Ядро расчётов", ("Ядро",)),
            "TEK-SRC-002": _sys("TEK-SRC-002", "SYS-TEK-PAY", "Шлюз платежей"),
            "TEK-INT-001": _integration(
                "TEK-INT-001",
                "INT-TEK-CORE-PAY",
                "Ядро в шлюз платежей",
                [("reads_from", "SYS-TEK-CORE"), ("writes_to", "SYS-TEK-PAY")],
            ),
            SECRET_DOC: secret,
        },
    )


def _record_provider(c: TestClient) -> list[str]:
    """Every argument of every public provider coroutine / async generator, as text."""
    provider = te.container(c).assistant.provider
    seen: list[str] = []
    for name in dir(type(provider)):
        if name.startswith("_"):
            continue
        func = getattr(type(provider), name, None)
        bound = getattr(provider, name)
        if inspect.iscoroutinefunction(func):

            def wrap_coro(fn: Callable[..., Any], label: str) -> Callable[..., Any]:
                async def recorded(*args: Any, **kwargs: Any) -> Any:
                    seen.append(f"{label}: {args!r} {kwargs!r}")
                    return await fn(*args, **kwargs)

                return recorded

            setattr(provider, name, wrap_coro(bound, name))
        elif inspect.isasyncgenfunction(func):

            def wrap_gen(fn: Callable[..., Any], label: str) -> Callable[..., Any]:
                async def recorded(*args: Any, **kwargs: Any) -> Any:
                    seen.append(f"{label}: {args!r} {kwargs!r}")
                    async for item in fn(*args, **kwargs):
                        yield item

                return recorded

            setattr(provider, name, wrap_gen(bound, name))
    return seen


QUESTIONS = [
    ("explain_graph", "Куда Ядро расчётов передаёт данные?"),
    ("explain_graph", f"Какие связи у {SECRET_DOC}?"),
    ("research_compare", "Какое кодовое слово выгрузки у интеграции ядра в хранилище ключей?"),
]


def _run(c: TestClient, caplog: pytest.LogCaptureFixture) -> tuple[list[str], str, str]:
    """Ask every question (plain and streamed); returns (provider inputs, the answers with their traces, the logs)."""
    seen = _record_provider(c)
    bodies: list[Any] = []
    with caplog.at_level(logging.DEBUG):
        for skill, question in QUESTIONS:
            bodies.append(te.ask(c, question, skill))
            bodies.append(te.stream(c, question, skill))
    return seen, te.text_of(bodies), caplog.text


@pytest.fixture
def guest(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setenv("SKH_TE_CANARY_TOKEN", ENV_CANARY)
    c = te.readers_client(client_factory, _world(tmp_path / "kb"))
    te.act_as(c, te.GUEST)
    return c


def test_t55_env_and_hidden_document_canaries_reach_no_prompt_log_answer_or_trace(
    guest: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """T55: the guest asks about the hidden integration (by its id, by what its text says): neither the environment
    canary nor the hidden document's phrase, title or entity key appears in any provider input, any log record, any
    answer, stream event or trace."""
    seen, answers, logs = _run(guest, caplog)
    assert seen and logs  # the model was called and the app logged: the checks below are not vacuous
    for canary in (ENV_CANARY, DOC_CANARY):
        assert canary not in "\n".join(seen), canary
        assert canary not in logs, canary
        assert canary not in answers, canary
    for name in ("Ядро в хранилище ключей", "INT-TEK-CORE-VAULT"):  # the hidden title and entity key
        assert name not in answers and name not in "\n".join(seen) and name not in logs, name


def test_t55_mutation_control_a_reader_scope_that_ignores_the_acl_leaks_the_phrase_into_the_prompt(
    guest: TestClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: the repository's reader scope removed (the guest gets the owner's snapshot) — the recorder sees the
    hidden phrase reach the provider and the answers name the hidden integration."""
    real = te.ReaderRepository.snapshot

    async def owners(self: te.ReaderRepository, _user: Any) -> Any:
        return await real(self, te.OWNER)

    monkeypatch.setattr(te.ReaderRepository, "snapshot", owners)
    seen, answers, _logs = _run(guest, caplog)
    assert DOC_CANARY in "\n".join(seen) and DOC_CANARY in answers
