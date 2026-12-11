"""Explicit, typed application configuration.

All settings come from environment variables (optionally a `.env` file). Defaults are the
safe offline demo: local synthetic knowledge, mock AI, every external integration disabled.
"""

from __future__ import annotations

import ipaddress
import os
import re
import ssl
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from app.domain.freshness import FreshnessPolicy
    from app.extensions.registry import Discovered

_DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


# Reserved names that can never be corporate hosts (RFC 2606 / RFC 6761).
_RESERVED_SUFFIXES = (".example", ".test", ".invalid", ".localhost")
IntegrationProfile = Literal["offline", "integration_mock", "live_read_only", "live_write_staging"]
TargetKind = Literal["none", "local", "mock", "real"]


def valid_mock_host(host: str) -> bool:
    """A host that may be declared a TEST DOUBLE: loopback, a reserved test domain, or a single-label
    Docker service name ending in `-mock` (resolvable only inside the isolated test network)."""
    candidate = host.strip().lower()
    if is_loopback_host(candidate):
        return True
    if candidate.endswith(_RESERVED_SUFFIXES):
        return True
    return "." not in candidate and candidate.endswith("-mock") and candidate.replace("-", "").isalnum()


def is_loopback_host(host: str) -> bool:
    """True for `localhost` and loopback IP literals (127.0.0.0/8, ::1)."""
    candidate = host.strip().strip("[]").lower()
    if candidate == "localhost":
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- runtime -----------------------------------------------------------------------------
    app_env: Literal["local", "test", "development", "staging", "production"] = "local"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    auth_mode: Literal["local_demo", "sso"] = "local_demo"
    # Set by docker-compose: the process listens on the container interface, while the host
    # port is published on APP_PUBLISHED_HOST only (must be loopback in local_demo mode).
    app_container: bool = False
    app_published_host: str = "127.0.0.1"
    allowed_hosts: str = "localhost,127.0.0.1,::1"
    cors_origins: str = ""
    project_root: Path = _DEFAULT_PROJECT_ROOT
    # Public address of the UI, used only to link a proposal from its GitLab MR description.
    app_public_url: str = ""
    # Run mode (docs/M4_M5_INTEGRATION_READINESS.md): offline (default, no integrations), integration_mock
    # (stateful local test doubles only; writes allowed only to them), live_read_only (test GitLab/MCP,
    # no writes), live_write_staging (separate test project/space, explicitly acknowledged writes).
    integration_profile: IntegrationProfile = "offline"
    # integration_mock: hosts of the local test doubles (loopback, *.example/*.test, or `<name>-mock`).
    mock_service_hosts: str = ""
    log_level: str = "INFO"

    # --- knowledge -----------------------------------------------------------------------------
    knowledge_backend: Literal["local", "gitlab"] = "local"
    local_knowledge_dir: Path = Path("./workspace/knowledge")
    fixtures_dir: Path = Path("./fixtures/knowledge")
    seed_fixtures: bool = True
    local_content_is_demo: bool = True
    max_document_bytes: int = Field(default=512 * 1024, ge=1024, le=10 * 1024 * 1024)
    review_stale_days: int = Field(default=180, ge=1)
    # M12-G1 «Актуальность» (docs/DOCUMENT_FRESHNESS.md): the review interval per MANUAL importance level, applied
    # to `reviewed_at`. A document without a level has no level deadline; `review_stale_days` stays the general limit
    # for it. Off: the pre-M12 rule (`review_stale_days` for every document), no `freshness` in the API, 503 routes.
    freshness_enabled: bool = True
    freshness_policy_days: str = "t1=90,t2=180,t3=365,t4=730"
    # M12-G2 «Влияние изменений» (docs/DOCUMENT_IMPACT.md): a read-only preview of what a proposed text may affect.
    # Off: the routes answer 503 feature_disabled and the UI hides «Посмотреть влияние»; nothing is stored either way.
    impact_preview_enabled: bool = True
    # M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md): findings a person decides; nothing is written to a
    # document. Off: the routes answer 503 feature_disabled and the UI hides the section (stored reviews stay unused).
    quality_review_enabled: bool = True
    # The optional model layer of the review. Off by default: only the deterministic rules run. On, it still needs an
    # AIProvider with the capability (the mock has none) and a SYNTHETIC document (DEF-06): nothing else is ever sent.
    quality_review_model_enabled: bool = False
    # M12-G5 «История решений» (docs/DECISION_HISTORY.md): read-only, nothing stored. Off: 503 feature_disabled.
    decision_history_enabled: bool = True
    repository_refresh_seconds: float = Field(default=2.0, ge=0.0)
    # Directory with document templates (*.md). Empty: the built-in app/document_templates.
    document_templates_dir: str = ""

    gitlab_url: str = ""
    gitlab_project_id: str = ""
    gitlab_default_branch: str = "main"
    gitlab_token: SecretStr = SecretStr("")
    # Preferred: path to a file with the token (Docker/Kubernetes secret, vault agent). Never in git.
    gitlab_token_file: str = ""
    # PEM bundle with the corporate CA for TLS to GitLab (empty = system trust store).
    gitlab_ca_bundle: str = ""
    gitlab_proposals_enabled: bool = False
    # Batch approval (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): the bounds of ONE multi-file commit. GitLab ≥ 18.7 caps a
    # commit request at 300 MB and throttles requests over 20 MB; a larger batch is refused, never split silently.
    gitlab_batch_max_files: int = Field(default=200, ge=1, le=1000)
    gitlab_batch_max_mb: int = Field(default=10, ge=1, le=100)
    # Numeric IDs of the only GitLab projects SKH may write to (branches, commits, MRs). Required for a real
    # GitLab (live_write_staging): GITLAB_PROPOSALS_ENABLED alone never authorises writes. The publisher
    # resolves GITLAB_PROJECT_ID to its numeric ID before every submission and refuses anything else.
    gitlab_write_allowed_project_ids: str = ""
    gitlab_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    gitlab_knowledge_path: str = ""
    gitlab_allow_insecure_http: bool = False
    gitlab_refresh_seconds: float = Field(default=60.0, ge=0)
    gitlab_max_files: int = Field(default=2000, ge=1, le=20000)

    # --- search / derived state ----------------------------------------------------------------
    search_backend: Literal["sqlite_fts"] = "sqlite_fts"
    search_index_path: Path = Path("./workspace/search.sqlite3")
    app_state_path: Path = Path("./workspace/app_state.sqlite3")
    publication_state_path: Path = Path("./workspace/publications.sqlite3")

    # --- AI ----------------------------------------------------------------------------------
    ai_provider: Literal["mock", "internal_api", "claude_cli", "disabled"] = "mock"
    ai_base_url: str = ""
    ai_model: str = ""
    ai_api_key: SecretStr = SecretStr("")
    ai_api_key_file: str = ""
    ai_ca_bundle: str = ""
    ai_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    ai_allowed_hosts: str = ""
    ai_allow_insecure_http: bool = False
    ai_max_context_chars: int = Field(default=12000, ge=1000, le=200_000)
    ai_max_response_bytes: int = Field(default=256 * 1024, ge=1024)
    # EXPERIMENTAL personal-test provider (AI_PROVIDER=claude_cli): the backend calls an isolated worker that
    # runs the Claude Code CLI with the owner's subscription. Never a multi-user service
    # (docs/CLAUDE_CODE_CLI_INTEGRATION.md). The backend itself never holds Claude credentials.
    claude_cli_worker_url: str = ""
    claude_cli_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    claude_cli_draft_timeout_seconds: float = Field(default=240.0, gt=0, le=600)
    claude_cli_personal_use_ack: bool = False
    # M5.7 (docs/AI_NATIVE_TOOLS.md): the bounded model → tool → model loop of providers that support it
    # (internal_api, claude_cli; the mock keeps the content-only answer). Guardrails, not tuning knobs.
    ai_tools_enabled: bool = True
    ai_tools_max_rounds: int = Field(default=4, ge=2, le=8)
    ai_tools_max_calls_per_round: int = Field(default=4, ge=1, le=8)
    ai_tools_max_calls_total: int = Field(default=10, ge=1, le=24)
    ai_tools_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    ai_tools_budget_seconds: float = Field(default=300.0, gt=0, le=900)
    ai_tools_result_chars: int = Field(default=4000, ge=500, le=20_000)
    ai_tools_transcript_chars: int = Field(default=24_000, ge=2000, le=100_000)
    # M13 (docs/ADR_M13_ORCHESTRATION.md): AI Assistant 2.0 — the bounded workflow orchestrator behind explicit M13
    # skills. Off: the M13 skills are not listed and the assistant behaves exactly as in M12. The wall budget is the
    # stricter of the M13 limit (45 s) and the existing loop budget: it can never exceed AI_TOOLS_BUDGET_SECONDS' default.
    m13_orchestration_enabled: bool = False
    m13_orchestration_wall_seconds: float = Field(default=45.0, gt=0, le=300)
    # M14 (docs/ADR_M14_GRAPH_EVIDENCE.md): graph intelligence and evidence reasoning inside the M13 orchestrator —
    # typed graph operations of graph_inspect over the document AND the entity graph, edge provenance and eligibility
    # in answers, derived flows, claim–evidence mapping. Off: the assistant behaves as in M13.1 (plus the M14 fixes
    # that are not behind a flag: PRE-05, PRE-08…PRE-12). Has effect only while M13_ORCHESTRATION_ENABLED is on.
    m14_graph_evidence_enabled: bool = False
    # M14 ablation B_graph (docs/m14/04 §4): false keeps the graph specialist and the re-check but turns the evidence
    # reasoning off (question frame and its model planning, T20 negation conflicts, claim mapping). Evaluation only:
    # keep it true on a stand. No effect while M14 is off.
    m14_evidence_reasoning_enabled: bool = True
    # M14.E1 Semantic Profiles (docs/m14/09 §3; experiment): extractive derived passports of the projection's systems and
    # experimental domains, shown as «производное знание», never as citations. Has effect only with M14 (and M13).
    m14_semantic_profiles_enabled: bool = False
    # M14.1 SM-05: a YAML file of experimental domain scopes people declared (id, label, names, documents ≤ 8); unset:
    # no domain profiles. The synthetic demo scopes are fixtures/m14/profile_scopes.yaml.
    m14_semantic_profile_scopes_file: Path | None = None
    # M14.1 SM-03 (experiment `llm/1`): POST /api/semantic-profiles/{id}/generate — ONE model call on an explicit request,
    # over the verified quotes of the reader's own extractive build. Off: no model call for profiles at all.
    m14_semantic_profile_generation_enabled: bool = False
    # Assistant attachments (UI v2): how long the extracted text of a file attached to a conversation is kept.
    # Limits (10 files per conversation, 20 MB each) are fixed by docs/ui-v2/specs/02_ASSISTANT.md §3.
    attachments_ttl_hours: int = Field(default=24, ge=1, le=24 * 7)
    # DEF-53 feature gates: switch a feature off on a stand without a release. A disabled feature answers
    # 503 `feature_disabled` naming its flag; the document graph (/api/graph) is not affected. M10 needs M9.
    onboarding_enabled: bool = True  # M8 «Массовый импорт»
    entity_graph_enabled: bool = True  # M9 «Предметные сущности»
    relationship_discovery_enabled: bool = True  # M10 «Связи на проверке»
    # M12-G4 structured tables (docs/ADR_M12_STRUCTURED_TABLES.md): a ```skh-table block is shown as a table with
    # merged cells (app, editor preview, Confluence) and the editor offers «Объединить» / «Разъединить». Off: the
    # block is an ordinary code block and the editor offers no merge — the validator and the search text are the same.
    structured_tables_enabled: bool = False
    # M8 knowledge onboarding (docs/KNOWLEDGE_ONBOARDING.md): bounded batch upload of a ZIP / folder / files, staged
    # as extracted TEXT in the app-state SQLite until the person confirms drafts or the TTL ends.
    onboarding_upload_mb: int = Field(
        default=20, ge=1, le=200
    )  # the whole request (ZIP or files), compressed
    onboarding_expanded_mb: int = Field(default=100, ge=1, le=1000)  # all files after unpacking
    onboarding_max_files: int = Field(default=200, ge=1, le=2000)
    onboarding_file_mb: int = Field(default=10, ge=1, le=100)  # one file
    onboarding_max_ratio: int = Field(default=50, ge=2, le=1000)  # compression ratio of one ZIP entry
    onboarding_ttl_hours: int = Field(default=72, ge=1, le=24 * 30)
    onboarding_ai_items: int = Field(default=20, ge=0, le=200)
    # semantic import: model calls at once in a batch's AI analysis (the Claude worker serves one by default) and
    # the batch-review calls one run may make (groups of ≤ 6 compact profiles; an unchanged group is never re-sent)
    onboarding_ai_concurrency: int = Field(default=1, ge=1, le=8)
    onboarding_batch_review_calls: int = Field(default=6, ge=0, le=50)
    # DEF-07: worker threads that unpack / parse / analyse uploads (= uploads analysed at once; the next one waits up
    # to 10 s, then 503 onboarding_busy) and the per-file analysis deadline in seconds (a slower file is refused).
    onboarding_analysis_workers: int = Field(default=2, ge=1, le=16)
    onboarding_file_seconds: float = Field(default=20.0, ge=0.1, le=600)
    # DEF-08: staged bytes (text + analysis) of open batches per person and for everyone (MB), and the days a closed
    # (cancelled / expired) batch's row is kept after its TTL before it is deleted.
    onboarding_user_quota_mb: int = Field(default=300, ge=1, le=100_000)
    onboarding_total_quota_mb: int = Field(default=1000, ge=1, le=1_000_000)
    onboarding_retention_days: int = Field(default=30, ge=1, le=3650)
    # M10 relationship discovery (docs/RELATIONSHIP_DISCOVERY.md): documents per run, model calls per run (bounded)
    relationship_discovery_max_documents: int = Field(default=200, ge=1, le=1000)
    relationship_discovery_model_calls: int = Field(
        default=40, ge=0, le=500
    )  # model suggestions per batch (bounded calls)
    # Assistant chat history (docs/API_CONTRACTS.md v0.7, docs/SECURITY.md «Chat history»): completed turns of a
    # conversation per user AND browser (`X-SKH-Browser`) in the app-state SQLite. A convenience scope, not
    # authentication. Oldest conversations / turns are pruned beyond the limits; nothing older than the retention.
    assistant_history_enabled: bool = True
    assistant_history_retention_days: int = Field(default=30, ge=1, le=365)
    assistant_history_max_conversations: int = Field(default=100, ge=1, le=1000)  # per user and browser
    assistant_history_max_turns: int = Field(default=50, ge=2, le=500)  # per conversation
    assistant_history_max_answer_kb: int = Field(default=512, ge=16, le=8192)  # one stored answer (JSON)

    # --- Confluence ----------------------------------------------------------------------------
    confluence_connector: Literal["disabled", "mock", "mcp"] = "disabled"
    confluence_mcp_url: str = ""
    confluence_mcp_auth_token: SecretStr = SecretStr("")
    confluence_mcp_auth_token_file: str = ""
    confluence_mcp_ca_bundle: str = ""
    # How the MCP server authorizes reads. "service_account": one shared token — per-user Confluence
    # ACLs are NOT enforced, so only a single-user test contour is acceptable. "per_user" needs SSO
    # token propagation, which is not implemented (refused at startup).
    confluence_mcp_auth_model: Literal["service_account", "per_user"] = "service_account"
    confluence_allowlisted_spaces: str = ""
    # JSON mapping business capabilities to discovered MCP tools (never guessed), e.g.
    # {"search": {"tool": "<name>", "query_arg": "query", "limit_arg": "limit", "spaces_arg": "spaces"},
    #  "read": {"tool": "<name>", "id_arg": "page_id"}}
    confluence_mcp_tool_map: str = ""
    confluence_mcp_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    # How long a successful tools/list discovery and the status are reused (0 = always re-check).
    confluence_mcp_status_ttl_seconds: float = Field(default=60.0, ge=0, le=3600)
    confluence_mcp_allow_insecure_http: bool = False
    confluence_link_hosts: str = ""
    confluence_max_body_chars: int = Field(default=4000, ge=200, le=50_000)
    # Optional JSON overriding where page fields are found in tool results, e.g.
    # {"items": "results", "id": "content.id", "space": "content.space.key", "url": "_links.webui"}
    confluence_mcp_result_map: str = ""
    # Base for relative links returned by Confluence (e.g. /display/TEAM/Page); its host must be in
    # CONFLUENCE_LINK_HOSTS.
    confluence_web_base_url: str = ""
    # --- Confluence Data Center REST publisher (M5; separate from the read-only MCP connector) ---
    # Empty URL: publication disabled. URL without CONFLUENCE_PUBLISH_ENABLED: jobs + dry-run only (reads).
    confluence_publish_enabled: bool = False
    confluence_rest_url: str = ""  # base URL incl. context path, e.g. https://confluence.example/confluence
    confluence_rest_token: SecretStr = SecretStr("")  # dedicated publishing PAT; never the MCP token
    confluence_rest_token_file: str = ""
    confluence_rest_ca_bundle: str = ""
    confluence_rest_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    confluence_rest_allow_insecure_http: bool = False
    confluence_target_space: str = ""
    confluence_parent_page_id: str = ""
    confluence_publish_statuses: str = "approved"
    # live_write_staging only: must repeat CONFLUENCE_TARGET_SPACE to acknowledge real writes.
    confluence_publish_staging_ack: str = ""

    # --- tasks: M6 native Work Management (docs/WORK_MANAGEMENT.md) ----------------------------------
    # native: the built-in projects/tasks/Gantt module · disabled: no task module (routes answer 503).
    task_system: Literal["native", "disabled"] = "native"
    work_state_path: Path = Path("./workspace/work.sqlite3")
    # The backend is reachable through a shared/public link (set by docker-compose.claude-public.yml). A shared Basic
    # Auth password is not a user identity: the work module becomes READ-ONLY.
    work_public_exposure: bool = False
    # Owner-approved deviation for the personal demo stand (2026-11-25): behind the LOGIN gateway the one shared
    # super-user login may change tasks, as the single server-defined operator (mode `shared_login`). The open
    # public link stays read-only; WORK_WRITES_ENABLED=false still wins. Off by default.
    work_shared_login_writes: bool = False
    # Explicit kill switch for task writes (false = read-only work module everywhere).
    work_writes_enabled: bool = True
    # Synthetic demo projects on first start (single-operator modes only; never in the team membership mode).
    work_seed_demo: bool = True
    work_default_timezone: str = "Europe/Moscow"
    work_preview_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    # A consistent backup of work.sqlite3 before any schema migration of an existing database.
    work_backup_on_migrate: bool = True

    # --- Optional module Tracker Sync (docs/OPTIONAL_MODULES.md, docs/M11_TRACKER_SYNC_ARCHITECTURE.md) -------------
    # Read only by the module (package `skh_tracker_sync`); the core acts on TRACKER_SYNC only to refuse the start when
    # it enables a module that is not installed. disabled (default): no observer, no worker, no schema change ·
    # fake: synthetic «Тестовый трекер A/B» only (FAKE_ONLY). There is deliberately no value for a real tracker.
    # The VALUES belong to the module (it refuses a mode it does not have at start), so a new mode — e.g. a real adapter
    # later — needs no core change; the core only keeps the value a plain token.
    tracker_sync: str = Field(default="disabled", pattern=r"^[a-z][a-z0-9_]{0,31}$")
    # Background sync interval in the backend process (fake mode); 0 = only the operator's «Синхронизировать сейчас».
    tracker_sync_interval_seconds: float = Field(default=30.0, ge=0, le=3600)
    # Where the synthetic trackers keep their own state (one file per connection; never inside work.sqlite3).
    tracker_fake_state_dir: Path = Path("./workspace/tracker-fakes")

    # --- voice dictation in the assistant composer (docs/SPEECH_TO_TEXT.md) ---------------------------------------
    # Speech is recognised IN THE BROWSER; the backend never receives audio or a transcript. This only picks the
    # browser adapter the composer uses: disabled (default, no microphone), web_speech (the Web Speech API, Chrome
    # first), sber_browser (the corporate Chromium browser — for now the same Web Speech API, NOT VERIFIED there).
    # Independent of AI_PROVIDER.
    stt_adapter: Literal["disabled", "web_speech", "sber_browser"] = "disabled"
    # The browser recognises on the device when it can. Its CLOUD service (audio leaves for the browser vendor) is
    # used only when this is explicitly true.
    stt_allow_cloud: bool = False

    @model_validator(mode="after")
    def _load_secret_files(self) -> Settings:
        """Read `*_FILE` secrets. A value and a file for the same secret are rejected as ambiguous."""
        for name in ("gitlab_token", "ai_api_key", "confluence_mcp_auth_token", "confluence_rest_token"):
            file_value: str = getattr(self, f"{name}_file")
            if not file_value:
                continue
            if getattr(self, name).get_secret_value():
                raise ValueError(f"{name.upper()} и {name.upper()}_FILE заданы одновременно; оставьте один.")
            setattr(self, name, SecretStr(read_secret_file(self.resolve_path(Path(file_value)))))
        return self

    @field_validator("freshness_policy_days")
    @classmethod
    def _valid_freshness_policy(cls, value: str) -> str:
        from app.domain.freshness import parse_policy_days

        parse_policy_days(value)  # ValueError: a partial or invalid policy is refused at start
        return value

    def freshness_policy(self) -> FreshnessPolicy:
        """`freshness_policy/1` with this deployment's intervals; the pre-M12 rule when freshness is off."""
        from app.domain.freshness import legacy_policy, parse_policy_days, policy_for

        if not self.freshness_enabled:
            return legacy_policy(self.review_stale_days)
        return policy_for(parse_policy_days(self.freshness_policy_days), self.review_stale_days)

    @field_validator("log_level")
    @classmethod
    def _upper_level(cls, value: str) -> str:
        return value.upper()

    # Directory with the in-app assistant's runtime policy (empty: app/assistant_instructions).
    assistant_instructions_dir: str = ""

    # --- external (Confluence MCP) evidence, discovery memory (M5.6.2 §G, docs/EXTERNAL_RAG.md) ----
    # Synthetic corpus of the MOCK connector and its scenario state (revoke / delete / new version).
    confluence_mock_pages_path: Path = Path("./fixtures/confluence_mock/pages.yaml")
    confluence_mock_state_path: Path = Path("./workspace/mock_confluence_state.json")
    external_candidates: int = Field(default=10, ge=1, le=50)
    external_fetches: int = Field(default=3, ge=0, le=10)
    external_fragments: int = Field(default=6, ge=1, le=20)
    external_context_chars: int = Field(default=16_000, ge=1000, le=100_000)  # ≈ 4 000 tokens
    external_cache_pages: int = Field(default=100, ge=0, le=5000)
    external_cache_ttl_seconds: int = Field(default=24 * 3600, ge=0, le=7 * 24 * 3600)
    external_concurrency: int = Field(default=2, ge=1, le=8)
    external_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    external_deadline_seconds: float = Field(default=12.0, gt=0, le=120)
    external_breaker_failures: int = Field(default=5, ge=1, le=100)
    external_breaker_reset_seconds: float = Field(default=60.0, ge=1, le=3600)
    # Adaptive RAG (docs/ADAPTIVE_RAG.md): the local-first evidence gate decides whether «Оба» consults Confluence.
    # semantic: ONE small decision of the AI provider (if it supports it; the mock does not) — lexical: the
    # deterministic LOCAL_SUFFICIENCY v2 rule (the previous behaviour; A/B and rollback).
    external_gate: Literal["semantic", "lexical"] = "semantic"
    external_gate_timeout_seconds: float = Field(default=20.0, gt=0, le=120)  # model call(s), repair included
    external_gate_cards: int = Field(default=5, ge=1, le=5)  # evidence cards shown to the model
    external_gate_card_chars: int = Field(default=600, ge=200, le=2000)
    external_gate_context_chars: int = Field(default=3500, ge=800, le=12_000)
    external_gate_repair: bool = True  # one repair request after a reply that is not a JSON object
    # A reply that is invalid, late or failed: lexical — the v2 rule decides (visibly); local — answer locally.
    # Either way a local-only answer is marked incomplete; sufficiency is never assumed.
    external_gate_invalid_fallback: Literal["lexical", "local"] = "lexical"
    external_gate_max_searches: int = Field(default=2, ge=1, le=2)  # focused searches per answer
    # Gate-decided external searches per ACL scope and window (a weak model that always asks for more); 0 = off.
    external_gate_rate_limit: int = Field(default=30, ge=0, le=10_000)
    external_gate_rate_window_seconds: int = Field(default=600, ge=10, le=86_400)
    # Ask the model for the optional `known` list (never evidence; only output tokens and a source of format errors).
    # false: the lean prompt without it; replies that still carry it are accepted (backward compatible).
    external_gate_request_known: bool = True
    # Adaptive RAG, query rewrite (docs/ADAPTIVE_RAG.md §Query rewrite): the model's phrasings of a question asked in
    # other words than the documents, searched in the same index. absent_terms — when a word of the question is in no
    # eligible document or nothing was found; always — every question; off. The mock never rewrites.
    query_rewrite: Literal["off", "absent_terms", "always"] = "absent_terms"
    query_rewrite_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    query_rewrite_max_queries: int = Field(default=3, ge=1, le=3)
    query_rewrite_vocabulary: int = Field(default=12, ge=0, le=30)  # document titles shown to the model
    # Discovery memory: query→source links, traces and relevance feedback (never the answer text).
    discovery_enabled: bool = True
    discovery_retention_hours: int = Field(default=24, ge=1, le=24 * 90)
    # Plain query text is NOT stored unless explicitly allowed (synthetic demo only).
    discovery_store_query_text: bool = False
    # Key for the query fingerprint (HMAC). Empty: a random key is created next to the app state.
    discovery_hmac_key_file: str = ""

    # --- derived helpers -----------------------------------------------------------------------
    def resolve_path(self, path: Path) -> Path:
        return path if path.is_absolute() else (self.project_root / path).resolve()

    @cached_property
    def knowledge_root(self) -> Path:
        return self.resolve_path(self.local_knowledge_dir)

    @cached_property
    def fixtures_root(self) -> Path:
        return self.resolve_path(self.fixtures_dir)

    @cached_property
    def search_index_file(self) -> Path:
        return self.resolve_path(self.search_index_path)

    @cached_property
    def app_state_file(self) -> Path:
        return self.resolve_path(self.app_state_path)

    @cached_property
    def publication_state_file(self) -> Path:
        return self.resolve_path(self.publication_state_path)

    @cached_property
    def work_state_file(self) -> Path:
        return self.resolve_path(self.work_state_path)

    @cached_property
    def tracker_fake_state_path(self) -> Path:
        return self.resolve_path(self.tracker_fake_state_dir)

    @cached_property
    def confluence_mock_pages_file(self) -> Path:
        return self.resolve_path(self.confluence_mock_pages_path)

    @cached_property
    def confluence_mock_state_file(self) -> Path:
        return self.resolve_path(self.confluence_mock_state_path)

    @property
    def allowed_host_list(self) -> list[str]:
        return _split_csv(self.allowed_hosts)

    @property
    def cors_origin_list(self) -> list[str]:
        return _split_csv(self.cors_origins)

    @property
    def ai_allowed_host_list(self) -> list[str]:
        return [h.lower() for h in _split_csv(self.ai_allowed_hosts)]

    @property
    def gitlab_write_allowed_project_id_list(self) -> list[str]:
        return _split_csv(self.gitlab_write_allowed_project_ids)

    @property
    def confluence_space_list(self) -> list[str]:
        return _split_csv(self.confluence_allowlisted_spaces)

    @property
    def confluence_link_host_list(self) -> list[str]:
        return [h.lower() for h in _split_csv(self.confluence_link_hosts)]

    @property
    def mock_service_host_list(self) -> list[str]:
        return [h.lower() for h in _split_csv(self.mock_service_hosts)]

    @property
    def confluence_publish_status_list(self) -> list[str]:
        return _split_csv(self.confluence_publish_statuses)

    def target_kind(self, url: str) -> TargetKind:
        """none (not configured) · mock (a declared local TEST DOUBLE) · real (anything else)."""
        if not url:
            return "none"
        host = (urlsplit(url).hostname or "").lower()
        if self.integration_profile == "integration_mock" and (
            is_loopback_host(host) or host in self.mock_service_host_list
        ):
            return "mock"
        return "real"


MAX_SECRET_FILE_BYTES = 16 * 1024


def read_secret_file(path: Path) -> str:
    """Read a secret from a regular file. Errors never include the file content."""
    try:
        if not path.is_file():
            raise ValueError(f"Файл секрета не найден или не является файлом: {path}")
        if path.stat().st_size > MAX_SECRET_FILE_BYTES:
            raise ValueError(f"Файл секрета слишком большой: {path}")
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError(f"Не удалось прочитать файл секрета: {path}") from exc
    if not value:
        raise ValueError(f"Файл секрета пуст: {path}")
    return value


def tls_verify(settings: Settings, bundle: str) -> ssl.SSLContext | bool:
    """System trust store by default; a corporate CA bundle when configured (fails if unreadable)."""
    if not bundle:
        return True
    path = settings.resolve_path(Path(bundle))
    if not path.is_file():
        raise ValueError(f"Файл CA-сертификатов не найден: {path}")
    return ssl.create_default_context(cafile=str(path))


class InsecureConfigurationError(RuntimeError):
    """Raised at startup when the configuration would expose demo mode or break policy."""


def running_in_container() -> bool:
    """Best-effort detection; APP_CONTAINER is honoured only when this is true."""
    return (
        Path("/.dockerenv").exists()
        or Path("/run/.containerenv").exists()
        or bool(os.environ.get("container"))  # noqa: SIM112 - lowercase is the podman/systemd convention
    )


def security_violations(
    settings: Settings, *, in_container: bool | None = None, extensions: Sequence[Discovered] | None = None
) -> list[str]:
    """Return human-readable reasons why this configuration must not start (fail closed)."""
    problems: list[str] = []
    container = running_in_container() if in_container is None else in_container
    if settings.relationship_discovery_enabled and not settings.entity_graph_enabled:
        problems.append(
            "RELATIONSHIP_DISCOVERY_ENABLED=true требует ENTITY_GRAPH_ENABLED=true: кандидаты связей разрешаются в "
            "сущности графа. Включите граф или выключите и поиск связей (RELATIONSHIP_DISCOVERY_ENABLED=false)."
        )
    if settings.auth_mode == "local_demo":
        if settings.app_env in ("staging", "production"):
            problems.append(f"AUTH_MODE=local_demo is not allowed with APP_ENV={settings.app_env}.")
        if settings.app_container and container:
            if not is_loopback_host(settings.app_published_host):
                problems.append(
                    "AUTH_MODE=local_demo requires the container port to be published on a loopback "
                    f"interface only (APP_PUBLISHED_HOST={settings.app_published_host!r})."
                )
        elif not is_loopback_host(settings.app_host):
            problems.append(f"AUTH_MODE=local_demo requires a loopback APP_HOST (got {settings.app_host!r}).")
        non_local_allowed = [h for h in settings.allowed_host_list if not is_loopback_host(h)]
        if non_local_allowed or "*" in settings.allowed_host_list:
            problems.append(
                "AUTH_MODE=local_demo only accepts loopback ALLOWED_HOSTS "
                f"(got {', '.join(non_local_allowed or ['*'])})."
            )
        for origin in settings.cors_origin_list:
            parsed = urlsplit(origin)
            if (
                origin == "*"
                or parsed.scheme not in ("http", "https")
                or not is_loopback_host(parsed.hostname or "")
            ):
                problems.append(f"AUTH_MODE=local_demo only accepts loopback CORS_ORIGINS (got {origin!r}).")
    if settings.auth_mode == "sso":
        problems.append(
            "AUTH_MODE=sso is not implemented in this MVP; corporate SSO/RBAC must be integrated "
            "and security-reviewed before multiuser deployment."
        )
    if settings.gitlab_proposals_enabled and settings.knowledge_backend != "gitlab":
        problems.append(
            "GITLAB_PROPOSALS_ENABLED=true требует KNOWLEDGE_BACKEND=gitlab: ревизии предложений должны быть "
            "commit SHA из GitLab."
        )
    if settings.confluence_connector == "mcp" and settings.confluence_mcp_auth_model == "per_user":
        problems.append(
            "CONFLUENCE_MCP_AUTH_MODEL=per_user требует SSO и передачи пользовательского токена — не реализовано."
        )
    if settings.confluence_connector == "mcp":
        mcp = urlsplit(settings.confluence_mcp_url)
        if not mcp.hostname or mcp.scheme not in ("https", "http"):
            problems.append("CONFLUENCE_MCP_URL должен быть абсолютным адресом утверждённого MCP-сервера.")
        elif mcp.scheme == "http" and not settings.confluence_mcp_allow_insecure_http:
            problems.append("CONFLUENCE_MCP_URL использует http без CONFLUENCE_MCP_ALLOW_INSECURE_HTTP=true.")
        elif mcp.scheme == "http" and settings.target_kind(settings.confluence_mcp_url) != "mock":
            problems.append(
                "CONFLUENCE_MCP_URL с http допустим только для loopback-адреса или объявленного тестового mock."
            )
        elif mcp.username or mcp.password:
            problems.append("CONFLUENCE_MCP_URL не должен содержать учётные данные.")
    if settings.app_public_url:
        public = urlsplit(settings.app_public_url)
        if (
            public.scheme not in ("http", "https")
            or not public.hostname
            or public.username
            or public.password
        ):
            problems.append("APP_PUBLIC_URL должен быть абсолютным http(s)-адресом без учётных данных.")
        elif settings.auth_mode == "local_demo" and not is_loopback_host(public.hostname):
            problems.append("AUTH_MODE=local_demo допускает только loopback APP_PUBLIC_URL.")
    if settings.confluence_web_base_url:
        base = urlsplit(settings.confluence_web_base_url)
        if base.scheme != "https" or (base.hostname or "").lower() not in settings.confluence_link_host_list:
            problems.append(
                "CONFLUENCE_WEB_BASE_URL должен быть https-адресом с хостом из CONFLUENCE_LINK_HOSTS."
            )
    problems.extend(_profile_violations(settings))
    # Optional modules (docs/OPTIONAL_MODULES.md): an installed one checks its own settings (e.g. Tracker Sync is
    # never enabled on a public stand); one the configuration enables but that is not installed refuses the start.
    from app.extensions.registry import ExtensionHost, discover

    problems.extend(ExtensionHost(settings, extensions if extensions is not None else discover()).problems())
    problems.extend(_publisher_violations(settings))
    problems.extend(_gitlab_write_violations(settings))
    problems.extend(_claude_cli_violations(settings))
    # TLS is never switched off for real hosts: plain http is accepted only for declared test doubles.
    for name, url, enabled in (
        ("AI_BASE_URL", settings.ai_base_url, settings.ai_provider == "internal_api"),
        ("GITLAB_URL", settings.gitlab_url, settings.knowledge_backend == "gitlab"),
        ("CONFLUENCE_REST_URL", settings.confluence_rest_url, bool(settings.confluence_rest_url)),
    ):
        parts = urlsplit(url)
        if enabled and parts.scheme == "http" and settings.target_kind(url) != "mock":
            problems.append(
                f"{name} с http допустим только для loopback-адреса или объявленного тестового mock; нужен https."
            )
    if settings.ai_provider == "internal_api" and settings.ai_base_url:
        host = (urlsplit(settings.ai_base_url).hostname or "").lower()
        if host and host not in settings.ai_allowed_host_list:
            problems.append(
                "AI_BASE_URL host is not in AI_ALLOWED_HOSTS; outbound AI traffic must be allowlisted."
            )
    return problems


def _integration_urls(settings: Settings) -> list[tuple[str, str]]:
    urls: list[tuple[str, str]] = []
    if settings.knowledge_backend == "gitlab":
        urls.append(("GITLAB_URL", settings.gitlab_url))
    if settings.confluence_connector == "mcp":
        urls.append(("CONFLUENCE_MCP_URL", settings.confluence_mcp_url))
    if settings.ai_provider == "internal_api":
        urls.append(("AI_BASE_URL", settings.ai_base_url))
    if settings.confluence_rest_url:
        urls.append(("CONFLUENCE_REST_URL", settings.confluence_rest_url))
    return urls


def _profile_violations(settings: Settings) -> list[str]:
    """The run mode bounds what may be addressed and written (docs/M4_M5_INTEGRATION_READINESS.md)."""
    problems: list[str] = []
    profile = settings.integration_profile
    urls = _integration_urls(settings)
    configured = [(n, u) for n, u in urls if u]  # a missing URL is reported by the adapter's own check
    bad_mocks = [h for h in settings.mock_service_host_list if not valid_mock_host(h)]
    if bad_mocks:
        problems.append(
            "MOCK_SERVICE_HOSTS допускает только loopback, домены *.example/*.test/*.invalid или имена "
            f"Docker-сервисов вида <name>-mock (получено: {', '.join(bad_mocks)})."
        )
    if settings.mock_service_host_list and profile != "integration_mock":
        problems.append("MOCK_SERVICE_HOSTS используется только с INTEGRATION_PROFILE=integration_mock.")
    if profile == "offline":
        if urls:
            names = ", ".join(n for n, _ in urls)
            problems.append(
                f"INTEGRATION_PROFILE=offline: интеграции не используются ({names}). Для локальных тестовых "
                "дублей задайте integration_mock, для тестового контура — live_read_only/live_write_staging."
            )
    elif profile == "integration_mock":
        real = [n for n, url in configured if settings.target_kind(url) != "mock"]
        if real:
            problems.append(
                f"INTEGRATION_PROFILE=integration_mock адресует только объявленные тестовые дубли; не mock: "
                f"{', '.join(real)}."
            )
    else:  # live_read_only / live_write_staging: real test systems, https only, no test doubles
        mocks = [n for n, url in configured if urlsplit(url).scheme != "https"]
        if mocks:
            problems.append(f"INTEGRATION_PROFILE={profile} требует https для: {', '.join(mocks)}.")
        if profile == "live_read_only":
            if settings.gitlab_proposals_enabled:
                problems.append("INTEGRATION_PROFILE=live_read_only запрещает GITLAB_PROPOSALS_ENABLED=true.")
            if settings.confluence_publish_enabled:
                problems.append(
                    "INTEGRATION_PROFILE=live_read_only запрещает CONFLUENCE_PUBLISH_ENABLED=true."
                )
    return problems


def _claude_cli_violations(settings: Settings) -> list[str]:
    """AI_PROVIDER=claude_cli is an experimental single-owner provider: explicit acknowledgement, one local
    operator, never in the network-free offline profile, worker reachable only on a private hop."""
    if settings.ai_provider != "claude_cli":
        return []
    from app.adapters.ai.claude_cli import validate_worker_url  # local import: adapters depend on config

    problems: list[str] = []
    if not settings.claude_cli_personal_use_ack:
        problems.append(
            "AI_PROVIDER=claude_cli — экспериментальный провайдер для личного тестирования владельцем подписки; "
            "подтвердите это явно: CLAUDE_CLI_PERSONAL_USE_ACK=true."
        )
    if settings.auth_mode != "local_demo":
        problems.append(
            "AI_PROVIDER=claude_cli допускается только для одного оператора (AUTH_MODE=local_demo)."
        )
    if settings.integration_profile == "offline":
        problems.append(
            "INTEGRATION_PROFILE=offline не обращается к внешним сервисам, а Claude Code CLI отправляет запросы "
            "в Anthropic. Для личного теста задайте live_read_only (или integration_mock с mock CLI)."
        )
    problem = validate_worker_url(settings.claude_cli_worker_url)
    if problem:
        problems.append(problem)
    return problems


def _publisher_violations(settings: Settings) -> list[str]:
    problems: list[str] = []
    url = settings.confluence_rest_url
    if settings.confluence_publish_enabled and not url:
        problems.append("CONFLUENCE_PUBLISH_ENABLED=true требует CONFLUENCE_REST_URL тестового Confluence.")
    if not url:
        return problems
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        problems.append("CONFLUENCE_REST_URL должен быть абсолютным https-адресом Confluence Data Center.")
        return problems
    if parts.username or parts.password or parts.query or parts.fragment:
        problems.append("CONFLUENCE_REST_URL не должен содержать учётные данные, query или fragment.")
    if parts.scheme == "http" and not settings.confluence_rest_allow_insecure_http:
        problems.append("CONFLUENCE_REST_URL использует http без CONFLUENCE_REST_ALLOW_INSECURE_HTTP=true.")
    if settings.knowledge_backend != "gitlab":
        problems.append(
            "Публикация в Confluence требует KNOWLEDGE_BACKEND=gitlab: публикуются только подтверждённые "
            "merge-ревизии GitLab."
        )
    if not re.fullmatch(r"[A-Za-z0-9_~]{1,255}", settings.confluence_target_space or ""):
        problems.append("CONFLUENCE_TARGET_SPACE должен быть ключом тестового пространства.")
    if not re.fullmatch(r"\d{1,20}", settings.confluence_parent_page_id or ""):
        problems.append("CONFLUENCE_PARENT_PAGE_ID должен быть числовым ID родительской страницы.")
    if not settings.confluence_rest_token.get_secret_value():
        problems.append("Не задан токен публикации CONFLUENCE_REST_TOKEN(_FILE).")
    elif (
        settings.confluence_rest_token.get_secret_value()
        == settings.confluence_mcp_auth_token.get_secret_value()
    ):
        problems.append("Токен публикации не должен совпадать с токеном MCP: нужны отдельные учётные данные.")
    unknown = [
        s for s in settings.confluence_publish_status_list if s not in ("approved", "in_review", "draft")
    ]
    if unknown or not settings.confluence_publish_status_list:
        problems.append("CONFLUENCE_PUBLISH_STATUSES допускает только approved, in_review, draft.")
    if settings.confluence_publish_enabled:
        profile = settings.integration_profile
        if profile == "integration_mock":
            pass  # the target is a declared local test double (checked by the profile rules)
        elif profile == "live_write_staging":
            if settings.confluence_publish_staging_ack != settings.confluence_target_space:
                problems.append(
                    "Запись в реальный Confluence: CONFLUENCE_PUBLISH_STAGING_ACK должен повторять ключ "
                    "тестового пространства CONFLUENCE_TARGET_SPACE."
                )
            if not settings.confluence_rest_ca_bundle:
                problems.append(
                    "Запись в реальный Confluence требует корпоративный CA (CONFLUENCE_REST_CA_BUNDLE)."
                )
        else:
            problems.append(
                f"CONFLUENCE_PUBLISH_ENABLED=true недопустим при INTEGRATION_PROFILE={profile}: запись разрешена "
                "только в локальный mock (integration_mock) или в согласованный staging (live_write_staging)."
            )
    return problems


def _gitlab_write_violations(settings: Settings) -> list[str]:
    """Writes to a real GitLab need an explicit project allowlist (fail closed; integration_mock only
    addresses declared test doubles, live_read_only refuses writes altogether)."""
    allowed = settings.gitlab_write_allowed_project_id_list
    problems: list[str] = []
    if any(not re.fullmatch(r"\d{1,20}", item) for item in allowed):
        problems.append(
            "GITLAB_WRITE_ALLOWED_PROJECT_IDS — список числовых ID проектов GitLab через запятую."
        )
        return problems
    if not settings.gitlab_proposals_enabled or settings.integration_profile != "live_write_staging":
        return problems
    if not allowed:
        problems.append(
            "Запись в реальный GitLab: GITLAB_PROPOSALS_ENABLED=true требует GITLAB_WRITE_ALLOWED_PROJECT_IDS — "
            "числовой ID тестового проекта, в который разрешено создавать ветки, коммиты и MR."
        )
    elif settings.gitlab_project_id.isdigit() and settings.gitlab_project_id not in allowed:
        problems.append(
            f"GITLAB_PROJECT_ID={settings.gitlab_project_id} не входит в GITLAB_WRITE_ALLOWED_PROJECT_IDS: "
            "запись в этот проект не разрешена."
        )
    return problems


def get_settings() -> Settings:
    return Settings()
