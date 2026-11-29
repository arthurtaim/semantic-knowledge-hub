"""DEF-06 post-audit (targeted re-audit of 4e5336c, R-1): the masking bypasses the re-audit found, closed.

Every app-level case asserts that a synthetic secret VALUE is absent from the actual HTTP request bodies the real
OpenAI-compatible adapter builds (an httpx.MockTransport records them — no socket; the reply is the repo's scripted test
double), and that a harmless control phrase DID reach the model (so the path was exercised). Paths:

* M8 onboarding suggestions — a staged file with a likely secret is detected (`secret_detected`, never sent), and the
  protocol masks it as the last line before the provider;
* chat attachments — file text (whole-file masking: private-key bodies, a password on the line after its key) and the
  file NAME (passage metadata, the «compare with file» question);
* assistant team passages — a team document with a likely secret never loads; passage text is masked;
* Confluence passages — the external-evidence and the corporate-scope paths: body, page title, section heading.

Kinds: PGP private key block, PKCS#8 «ENCRYPTED PRIVATE KEY», `sk-…` API keys, `Authorization: Bearer …`, the body of a
private key (BEGIN…END, BEGIN without END, END without BEGIN), a password on the line after its key.

All values are fake and assembled at runtime (tests/test_repo_hygiene.py): no real-looking literal in this file.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import SecretStr

import app.container as container_module
from app.adapters.ai.base import OnboardingSuggestRequest
from app.adapters.ai.onboarding_protocol import build_message as onboarding_message
from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
from app.domain.external_text import fragments, storage_to_text
from app.domain.safety import SENSITIVE_PLACEHOLDER, find_secrets, mask_sensitive
from app.main import create_app
from app.services.assistant import prepare_passage_text
from app.services.assistant_tools import _prepare
from tests.conftest import CLIENT_HEADERS, TEST_TODAY, make_doc, write_doc
from tests.support.aux_model import aux_reply
from tests.support.scripted_model import openai_transport
from tests.test_assistant import provider
from tests.test_onboarding import batch_of, by_path

# --- synthetic secret-looking values (fake; assembled at runtime) ---------------------------------------------------
DASHES = "-" * 5


def armour(label: str, lines: list[str], *, begin: bool = True, end: bool = True) -> str:
    """A PEM / PGP armoured block (or a part of one) around fake material."""
    head = [f"{DASHES}BEGIN {label}{DASHES}"] if begin else []
    tail = [f"{DASHES}END {label}{DASHES}"] if end else []
    return "\n".join([*head, *lines, *tail])


PEM_LABEL = "PRIVATE " + "KEY"
RSA_LABEL = "RSA PRIVATE " + "KEY"
PGP_LABEL = "PGP PRIVATE " + "KEY BLOCK"
ENC_LABEL = "ENCRYPTED PRIVATE " + "KEY"
PGP_MATERIAL = "lQOYBGSynthFakePgp" + "Material7c1e9d0a"
ENC_MATERIAL = "MIIFHDBOBgkqSynthFake" + "EncMaterial3b8d"
KEY_MARK = "SynthFakeKeyLine"  # every fake key-body line carries it: a partial leak is a leak too
KEY_LINES = [f"{KEY_MARK}{i:02d}" + "Qx7" * 12 + "AbCd0123" for i in range(1, 4)]
SK_PROJ = "sk-" + "proj-" + "SynthFake4e5F6g7H8i9J0k1L2m3"
SK_LEGACY = "sk-" + "SynthFakeLegacy0a1b2c3d4e5f6g7h8"
SK_ANT = "sk-" + "ant-api03-" + "SynthFake_9z8y7x6w5v4u3t2s1r0q"
BEARER_VAL = "SynthFake" + "Bearer0a1b2c3d4e5f6g7"
PASSWORD_VAL = "Synth-Pa55-" + "x7Q9w2Fake"
GITLAB = "glpat-" + "SynthFakeZy9Xw8Vu7Ts6"
CTRL = "CTRLMARKQX7"  # a harmless control phrase that MUST reach the prompt (proves the path is exercised)

# case → (text that carries the secret, values that must never be sent)
CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "pgp_private_key_block": (f"Ключ:\n{armour(PGP_LABEL, ['', PGP_MATERIAL])}", (PGP_MATERIAL,)),
    "encrypted_private_key": (f"Ключ:\n{armour(ENC_LABEL, [ENC_MATERIAL])}", (ENC_MATERIAL,)),
    "sk_proj_api_key": (f"Ключ модели {SK_PROJ} для теста.", (SK_PROJ,)),
    "sk_legacy_api_key": (f"Ключ модели {SK_LEGACY} для теста.", (SK_LEGACY,)),
    "sk_ant_api_key": (f"Ключ модели {SK_ANT} для теста.", (SK_ANT,)),
    "authorization_bearer": ("Заголовок запроса Authorization: " + f"Bearer {BEARER_VAL}", (BEARER_VAL,)),
    "private_key_body": (armour(PEM_LABEL, KEY_LINES), (KEY_MARK,)),
    "private_key_without_end": (armour(RSA_LABEL, KEY_LINES, end=False), (KEY_MARK,)),
    "private_key_tail_without_begin": (armour(PEM_LABEL, KEY_LINES, begin=False), (KEY_MARK,)),
    "multiline_password": (f"password:\n    {PASSWORD_VAL}", (PASSWORD_VAL,)),
}
# Kinds whose detection is new (the re-audit bypasses): a team document carrying one used to load.
NEW_DETECTION = [
    "pgp_private_key_block",
    "encrypted_private_key",
    "sk_proj_api_key",
    "sk_legacy_api_key",
    "sk_ant_api_key",
    "authorization_bearer",
    "private_key_tail_without_begin",
]


# --- one recording provider for every AI consumer of the app ---------------------------------------------------------
class Recorder:
    """Raw request bodies the real adapter sent, plus their decoded message contents (JSON escapes newlines)."""

    def __init__(self) -> None:
        self.bodies: list[str] = []
        self._scripted = openai_transport()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(request.content.decode("utf-8", "replace"))
        return self._scripted.handle_request(request)

    def sent(self) -> str:
        decoded: list[str] = []
        for body in self.bodies:
            try:
                data = json.loads(body)
            except ValueError:
                continue
            decoded.append(json.dumps(data, ensure_ascii=False))
            decoded += [str(m.get("content")) for m in data.get("messages", [])]
        return "\n".join(self.bodies + decoded)


@pytest.fixture
def recorded(
    settings_factory: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., tuple[TestClient, Recorder]]]:
    clients: list[TestClient] = []

    def factory(**overrides: Any) -> tuple[TestClient, Recorder]:
        rec = Recorder()

        def build_ai(settings: Any, instructions: Any = None) -> OpenAICompatibleAIProvider:
            return OpenAICompatibleAIProvider(
                base_url="https://ai.example.test/v1",
                model="scripted",
                api_key=SecretStr(""),
                timeout_seconds=10,
                allowed_hosts=["ai.example.test"],
                transport=httpx.MockTransport(rec.handler),
                instructions=instructions,
            )

        monkeypatch.setattr(container_module, "build_ai", build_ai)
        app = create_app(settings_factory(**overrides))
        app.state.container.knowledge.today = lambda: TEST_TODAY
        client = TestClient(app, base_url="http://localhost", headers=CLIENT_HEADERS)
        client.__enter__()
        clients.append(client)
        return client, rec

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def leaks(sent: str, values: tuple[str, ...]) -> list[str]:
    return [v for v in values if v in sent]


# =================================================================================================================
# Patterns: masking and detection of every new kind (the M8 analysis and the team-document schema use detection)
# =================================================================================================================
@pytest.mark.parametrize("case", sorted(CASES))
def test_mask_sensitive_hides_every_new_kind_and_keeps_the_line_count(case: str) -> None:
    text, values = CASES[case]
    source = f"До секрета {CTRL}.\n{text}\nПосле секрета обычный текст."
    masked, kinds = mask_sensitive(source)
    assert not leaks(masked, values), masked
    assert SENSITIVE_PLACEHOLDER in masked and kinds
    assert masked.count("\n") == source.count("\n")  # attachment locators map line → unit
    # An END without BEGIN masks only the key material before it, never the text above.
    assert masked.startswith(f"До секрета {CTRL}.")
    if case != "private_key_without_end":  # a BEGIN without END masks to the end of the text, by design
        assert masked.endswith("После секрета обычный текст.")


def test_several_key_tails_mask_only_their_own_material() -> None:
    """Two ENDs without BEGIN (passages cut inside keys): the text between them is not key material and stays."""
    end = f"{DASHES}END {PEM_LABEL}{DASHES}"
    source = f"{KEY_LINES[0]}\n{end}\nОбычный текст {CTRL} между ключами.\n{KEY_LINES[1]}\n{KEY_LINES[2]}\n{end}\nКонец."
    masked, kinds = mask_sensitive(source)
    assert KEY_MARK not in masked and kinds == ["private_key"]
    assert f"Обычный текст {CTRL} между ключами." in masked and masked.endswith("Конец.")
    assert masked.count(SENSITIVE_PLACEHOLDER) == 2 and masked.count("\n") == source.count("\n")


@pytest.mark.parametrize("case", sorted(CASES))
def test_find_secrets_detects_every_new_kind(case: str) -> None:
    assert find_secrets(CASES[case][0])


@pytest.mark.parametrize(
    "text",
    [
        "Задача task-plan-proposal-2026-11-29 создаётся человеком.",
        "Метод risk-assessment-framework-2026-v2 описан отдельно.",
        "Bearer-токен передаётся в заголовке Authorization.",
        "Заголовок Authorization: Bearer <PAT> задаётся оператором.",
        "Заголовок Authorization: Bearer ${CONFLUENCE_TOKEN} берётся из файла.",
        "Используйте Bearer authentication для сервиса.",
        "Префикс sk- у ключей модели короткий.",
        "Файл начинается со строки BEGIN, а ключ хранится в хранилище секретов.",
    ],
)
def test_ordinary_text_is_not_mistaken_for_a_secret(text: str) -> None:
    assert find_secrets(text) == []
    assert mask_sensitive(text) == (text, [])


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("prepare", [prepare_passage_text, _prepare], ids=["assistant", "tools"])
def test_passage_preparation_masks_every_new_kind(
    prepare: Callable[[str], tuple[str, bool]], case: str
) -> None:
    text, values = CASES[case]
    prepared, _ = prepare(f"Обычный текст {CTRL}.\n{text}\nЕщё текст.")
    assert not leaks(prepared, values) and CTRL in prepared


# =================================================================================================================
# A. M8 onboarding suggestions
# =================================================================================================================
@pytest.mark.parametrize("case", sorted(CASES))
def test_m8_a_staged_file_with_a_new_kind_is_blocked_and_never_sent(
    recorded: Callable[..., tuple[TestClient, Recorder]], case: str
) -> None:
    text, values = CASES[case]
    client, rec = recorded()
    batch = batch_of(
        client,
        {
            "secret.md": f"# Заметка\n\nSYNTHETIC заметка про выгрузку.\n\n{text}\n",
            "clean.md": f"# Чистый\n\nSYNTHETIC {CTRL} чистый текст про выгрузку.\n",
        },
    )
    items = by_path(batch)
    ids = [items["secret.md"]["item_id"], items["clean.md"]["item_id"]]
    response = client.post(f"/api/onboarding/batches/{batch['batch_id']}/suggest", json={"item_ids": ids})
    assert response.status_code == 200, response.text
    sent = rec.sent()
    assert CTRL in sent, "the control file never reached the model: the probe proves nothing"
    assert not leaks(sent, values), case
    assert response.json()["states"][ids[0]] == "skipped"
    detail = client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{ids[0]}").json()
    codes = [d["code"] for d in detail["diagnostics"]]
    assert "secret_detected" in codes, codes
    # The diagnostic names kinds only, never values.
    assert not leaks(json.dumps(detail["diagnostics"], ensure_ascii=False), values)


@pytest.mark.parametrize("case", sorted(CASES))
def test_m8_the_protocol_masks_a_new_kind_as_the_last_line_before_the_provider(case: str) -> None:
    text, values = CASES[case]
    message = onboarding_message(
        OnboardingSuggestRequest(
            filename=f"notes-{GITLAB}.md",
            text=f"# Заметка\n\nТекст {CTRL} заметки.\n{text}\n",
            doc_types=("guide",),
            templates=(("guide", "Гайд"),),
            tags=("demo",),
        )
    )
    assert not leaks(message, (*values, GITLAB)) and CTRL in message


# =================================================================================================================
# B. Chat attachments: text (whole file, multi-line values) and the file name
# =================================================================================================================
CONV = "conv-0001-test"
MATCHED = "Что в файле про region_code?"  # windows around the matching lines
WHOLE_FILE = "Что здесь написано про qqzzvv?"  # nothing matches: the head of the file


def upload(client: TestClient, name: str, data: bytes) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/attachments",
        data={"conversation_id": CONV},
        files={"file": (name, data, "text/plain")},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    assert body["status"] == "ready", body
    return body


def ask(client: TestClient, **payload: Any) -> dict[str, Any]:
    response = client.post("/api/assistant/ask", json=payload)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


@pytest.mark.parametrize("question", [MATCHED, WHOLE_FILE], ids=["matched", "whole_file"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_attachment_text_with_a_new_kind_never_reaches_the_prompt(
    recorded: Callable[..., tuple[TestClient, Recorder]], case: str, question: str
) -> None:
    text, values = CASES[case]
    client, rec = recorded()
    body = f"region_code {CTRL} описание выгрузки\n{text}\nregion_code итог выгрузки\n"
    attachment = upload(client, "notes.txt", body.encode())
    ask(client, question=question, conversation_id=CONV, attachment_ids=[attachment["id"]])
    sent = rec.sent()
    assert CTRL in sent, "the attachment never reached the prompt: the probe proves nothing"
    assert not leaks(sent, values), case


@pytest.mark.parametrize("secret", [GITLAB, SK_PROJ], ids=["gitlab_token_in_name", "sk_key_in_name"])
def test_attachment_name_with_a_secret_never_reaches_the_prompt(
    recorded: Callable[..., tuple[TestClient, Recorder]], secret: str
) -> None:
    client, rec = recorded()
    attachment = upload(client, f"creds-{secret}.txt", f"region_code {CTRL} обычное описание\n".encode())
    ask(client, question=MATCHED, conversation_id=CONV, attachment_ids=[attachment["id"]])
    sent = rec.sent()
    assert CTRL in sent, "the attachment never reached the prompt"
    assert secret not in sent


def test_compare_with_file_never_sends_a_secret_from_the_name_or_the_header(
    recorded: Callable[..., tuple[TestClient, Recorder]],
) -> None:
    """The skill's own question names the file, and the header line feeds retrieval (and an evidence-gap note)."""
    client, rec = recorded()
    header = f"region_code;region_name;{SK_LEGACY}\n01;Регион {CTRL};x\n"
    attachment = upload(client, f"fields-{GITLAB}.csv", header.encode())
    ask(client, skill_id="compare_with_file", conversation_id=CONV, attachment_ids=[attachment["id"]])
    sent = rec.sent()
    assert CTRL in sent
    assert not leaks(sent, (GITLAB, SK_LEGACY))


def test_attachment_citations_keep_their_locators_after_whole_file_masking(client: TestClient) -> None:
    """Masking never shifts a line: a verified quote after a masked key still points at its own line."""
    text = "\n".join(["Заголовок файла", armour(PEM_LABEL, KEY_LINES), "zzkey значение семь"]) + "\n"
    attachment = upload(client, "notes.txt", text.encode())
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        neutral = aux_reply(body["messages"][0]["content"])
        if neutral is not None:
            return httpx.Response(200, json={"choices": [{"message": {"content": neutral}}]})
        sent.append(body)
        reply = {
            "answer": "В файле zzkey равно семи [C1].",
            "confidence": "supported",
            "citations": [{"id": "C1", "quote": "zzkey значение семь"}],
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]}
        )

    client.app.state.container.assistant._provider = provider(handler)  # type: ignore[attr-defined]
    answer = ask(
        client, question="Чему равно zzkey?", conversation_id=CONV, attachment_ids=[attachment["id"]]
    )
    message = sent[0]["messages"][1]["content"]
    assert KEY_MARK not in message and SENSITIVE_PLACEHOLDER in message
    assert [c["source_type"] for c in answer["citations"]] == ["attachment"]
    assert answer["citations"][0]["locator"] == "строка 7"  # 1 header + 5 lines of the key + the quoted line
    assert answer["citations"][0]["attachment_name"] == "notes.txt"


# =================================================================================================================
# C. Assistant team passages
# =================================================================================================================
@pytest.mark.parametrize("case", NEW_DETECTION)
def test_team_document_with_a_new_kind_never_loads_and_never_reaches_the_prompt(
    recorded: Callable[..., tuple[TestClient, Recorder]], workspace: Path, case: str
) -> None:
    text, values = CASES[case]
    write_doc(
        workspace,
        "DEMO-SEC-NEW.md",
        make_doc(
            "DEMO-SEC-NEW",
            title="Выгрузка Zorbex с секретом",
            body=f"# Выгрузка Zorbex\n\nВыгрузка Zorbex описана здесь. SYNTHETIC.\n\n{text}\n",
        ),
    )
    write_doc(
        workspace,
        "DEMO-SEC-CLEAN.md",
        make_doc(
            "DEMO-SEC-CLEAN",
            title="Выгрузка Zorbex",
            body=f"# Выгрузка Zorbex\n\nВыгрузка Zorbex описана здесь: {CTRL}. SYNTHETIC.\n",
        ),
    )
    client, rec = recorded()
    ask(client, question="Как устроена выгрузка Zorbex?")
    sent = rec.sent()
    assert CTRL in sent, "the clean team document never reached the prompt"
    assert not leaks(sent, values), case
    issues = client.get("/api/knowledge/issues")
    assert any(
        i["code"] == "secret_detected" and i["path"].endswith("DEMO-SEC-NEW.md") for i in issues.json()
    )
    assert not leaks(issues.text, values)  # the diagnostic names the kind, never the value


# =================================================================================================================
# D. Confluence passages (mock connector): body, page title, section heading — external and corporate paths
# =================================================================================================================
PAGE_DEFAULTS: dict[str, Any] = {
    "space": "DEMO",
    "version": 1,
    "status": "unknown",
    "owner": "demo-team",
    "updated_at": "2026-10-01T00:00:00Z",
    "labels": ["zorbex"],
    "category": "external_only",
    "canonical_document_id": None,
    "allowed_users": None,
    "revocable": False,
    "next_version": None,
}
PATHS = {
    "external_evidence_path": {"sources": ["team", "corporate"], "search_external": True},
    "corporate_scope_path": {"sources": ["corporate"]},
}


def corpus(tmp_path: Path, title: str, body: str) -> dict[str, Any]:
    path = tmp_path / "conf_pages.yaml"
    page = {"page_id": "990001", "title": title, "body": body, **PAGE_DEFAULTS}
    path.write_text(
        yaml.safe_dump({"instance": "demo-wiki", "pages": [page]}, allow_unicode=True), encoding="utf-8"
    )
    return {
        "confluence_connector": "mock",
        "confluence_mock_pages_path": path,
        "confluence_mock_state_path": tmp_path / "conf_state.json",
    }


@pytest.mark.parametrize("payload", PATHS.values(), ids=PATHS.keys())
def test_confluence_title_and_body_with_new_kinds_never_reach_the_prompt(
    recorded: Callable[..., tuple[TestClient, Recorder]], tmp_path: Path, payload: dict[str, Any]
) -> None:
    body = (
        f"<p>Синтетическая страница. {CTRL} Zorbex выгрузка описана здесь.</p>"
        f"<pre>{armour(PGP_LABEL, ['', PGP_MATERIAL])}</pre>"
        f"<p>Zorbex выгрузка: {armour(ENC_LABEL, [ENC_MATERIAL])}</p>"
        f"<p>Zorbex ключ {SK_PROJ}, " + "Authorization: " + f"Bearer {BEARER_VAL}</p>"
        f"<pre>Zorbex подключение password:\n    {PASSWORD_VAL}</pre>"
    )
    client, rec = recorded(**corpus(tmp_path, f"Выгрузка Zorbex доступ {GITLAB}", body))
    ask(client, question="Как устроена выгрузка Zorbex?", **payload)
    sent = rec.sent()
    assert CTRL in sent, "the Confluence page never reached the prompt: the probe proves nothing"
    assert not leaks(sent, (GITLAB, PGP_MATERIAL, ENC_MATERIAL, SK_PROJ, BEARER_VAL, PASSWORD_VAL))


@pytest.mark.parametrize("payload", PATHS.values(), ids=PATHS.keys())
def test_confluence_section_heading_with_a_token_never_reaches_the_prompt(
    recorded: Callable[..., tuple[TestClient, Recorder]], tmp_path: Path, payload: dict[str, Any]
) -> None:
    body = (
        f"<h2>Zorbex раздел {SK_ANT}</h2><p>Синтетическая страница. {CTRL} Zorbex выгрузка описана здесь.</p>"
    )
    client, rec = recorded(**corpus(tmp_path, "Выгрузка Zorbex", body))
    ask(client, question="Как устроена выгрузка Zorbex?", **payload)
    sent = rec.sent()
    assert CTRL in sent
    assert SK_ANT not in sent


def test_confluence_pem_in_one_paragraph_is_masked_whole(
    recorded: Callable[..., tuple[TestClient, Recorder]], tmp_path: Path
) -> None:
    body = (
        f"<p>Синтетическая страница. {CTRL} Zorbex выгрузка описана здесь.</p>"
        f"<p>Zorbex ключ доступа: {armour(PEM_LABEL, KEY_LINES)}</p><h2>Другой раздел</h2><p>Прочее.</p>"
    )
    client, rec = recorded(**corpus(tmp_path, "Выгрузка Zorbex", body))
    ask(client, question="Как устроена выгрузка Zorbex?", **PATHS["external_evidence_path"])
    sent = rec.sent()
    assert CTRL in sent
    assert KEY_MARK not in sent


def test_confluence_key_split_across_fragments_is_masked_in_both(
    recorded: Callable[..., tuple[TestClient, Recorder]], tmp_path: Path
) -> None:
    """A long key in separate paragraphs is cut into two fragments: the second one has the END line but no BEGIN."""
    key = [f"{KEY_MARK}{i:02d}" + "Qx7" * 16 + "AbCd" for i in range(1, 27)]
    paragraphs = [
        f"Синтетическая страница. {CTRL} Zorbex выгрузка описана здесь.",
        f"{DASHES}BEGIN {PEM_LABEL}{DASHES}",
        *key,
        f"{DASHES}END {PEM_LABEL}{DASHES}",
        "Zorbex выгрузка продолжение CTRLSECONDQX8.",
    ]
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    parts = fragments(storage_to_text(body, max_chars=100_000)[0])
    assert len(parts) == 2 and "END" in parts[1].text and "BEGIN" not in parts[1].text  # the scenario holds
    client, rec = recorded(**corpus(tmp_path, "Выгрузка Zorbex", body))
    ask(client, question="Как устроена выгрузка Zorbex?", **PATHS["external_evidence_path"])
    sent = rec.sent()
    assert CTRL in sent and "CTRLSECONDQX8" in sent, "both fragments must reach the prompt"
    assert KEY_MARK not in sent


def test_confluence_token_straddling_the_fragment_cut_never_reaches_the_prompt(
    recorded: Callable[..., tuple[TestClient, Recorder]], tmp_path: Path
) -> None:
    """Master, post-audit integration: a fragment is cut to 1500 characters BEFORE the passage is masked. A token
    straddling the cut left a prefix shorter than its pattern (`glpat-` + 15 characters), which no pattern masked."""
    lead = f"Синтетическая страница. {CTRL} Zorbex выгрузка описана здесь. "
    lead += "слово " * ((1479 - len(lead)) // 6)
    lead += "x" * (1479 - len(lead) - 1) + " "
    body = f"<p>{lead}{GITLAB}Qq хвост абзаца.</p>"
    text = fragments(storage_to_text(body, max_chars=100_000)[0])[0].text
    at = text.find(GITLAB)
    assert at + len("glpat-") + 20 > 1500 > at, "the token must straddle the 1500-character cut"
    client, rec = recorded(**corpus(tmp_path, "Выгрузка Zorbex", body))
    ask(client, question="Как устроена выгрузка Zorbex?", **PATHS["external_evidence_path"])
    sent = rec.sent()
    assert CTRL in sent
    assert GITLAB[: 1500 - at] not in sent
