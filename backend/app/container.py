"""Composition root: selects adapters from configuration. Switching providers never needs code changes."""

from __future__ import annotations

import logging
import ssl
from dataclasses import dataclass
from pathlib import Path

from app.adapters.ai.base import AIProvider
from app.adapters.ai.claude_cli import ClaudeCodeCLIProvider
from app.adapters.ai.mock import DisabledAIProvider, MockAIProvider
from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
from app.adapters.confluence_rest.client import ConfluenceDCClient
from app.adapters.confluence_rest.publisher import ConfluenceRESTPublisher
from app.adapters.corporate.base import CorporateKnowledgeConnector
from app.adapters.corporate.confluence_mcp import ConfluenceMCPConnector, parse_result_map, parse_tool_map
from app.adapters.corporate.disabled import DisabledCorporateConnector
from app.adapters.corporate.mcp_client import McpClient
from app.adapters.corporate.mock import MockCorporateConnector
from app.adapters.gitlab.client import GitLabClient, validate_gitlab_config
from app.adapters.gitlab.publisher import GitLabMRPublisher
from app.adapters.gitlab.repository import GitLabKnowledgeRepository
from app.adapters.knowledge.base import KnowledgeRepository, KnowledgeSnapshot
from app.adapters.knowledge.local import LocalKnowledgeRepository, seed_from_fixtures
from app.adapters.publishers.base import ConfluencePublisher, ProposalPublisher
from app.adapters.publishers.disabled import DisabledConfluencePublisher, DisabledProposalPublisher
from app.adapters.search.sqlite_fts import SqliteFtsSearchProvider
from app.adapters.tasks.base import DisabledTaskSystem, TaskSystemAdapter
from app.adapters.tasks.native import NativeTaskSystem
from app.authz import Action, AuthorizationPolicy, DenyAllPolicy, IdentityProvider, LocalDemoPolicy
from app.config import Settings, tls_verify
from app.domain.instructions import DEFAULT_INSTRUCTIONS_DIR, RuntimeInstructions, load_instructions
from app.domain.models import DocumentRecord, UserContext
from app.domain.template_registry import TemplateRegistry
from app.domain.templates import DEFAULT_TEMPLATES_DIR
from app.extensions.registry import ExtensionHost, discover
from app.orchestration.engine import WorkflowOrchestrator
from app.orchestration.keys import ProposalKeyStore, lease_for
from app.orchestration.limits import WorkflowLimits
from app.services.actuality import ActualityService, ActualityStore
from app.services.ai_workflows import AiProposalStore, AiWorkflowService
from app.services.assistant import AssistantService
from app.services.assistant_loop import ToolLoop, ToolLoopLimits
from app.services.assistant_tools import SystemToolExecutor
from app.services.attachments import AttachmentService, AttachmentStore
from app.services.authoring import AuthoringService
from app.services.conversations import ConversationLimits, ConversationService, ConversationStore
from app.services.discovery import DiscoveryStore
from app.services.entity_graph import EntityGraphService
from app.services.evidence_gate import EvidenceGate, GateSettings
from app.services.external import ExternalEvidenceService, ExternalLimits
from app.services.graph import GraphService
from app.services.integrations import IntegrationService
from app.services.knowledge import KnowledgeService
from app.services.links import LinkService
from app.services.metadata import MetadataService
from app.services.onboarding.ingest import IngestLimits
from app.services.onboarding.service import OnboardingService
from app.services.onboarding.store import OnboardingStore
from app.services.onboarding.suggest import OnboardingSuggester
from app.services.proposal_batches import ProposalBatchService
from app.services.proposals import ProposalService, ProposalStore
from app.services.publications import PublicationService, PublicationStore
from app.services.quality_review import QualityReviewService, QualityReviewStore
from app.services.query_rewrite import QueryRewriter, RewriteSettings
from app.services.relationship_discovery.service import DiscoveryLimits, RelationshipDiscoveryService
from app.services.relationship_discovery.store import DiscoveryCandidateStore
from app.services.search import SearchService
from app.services.semantic_profiles import ProfileStore, load_scopes
from app.services.skills import AssistantSkillService
from app.services.template_hub import TemplateHubService
from app.services.template_studio import TemplateStudioService
from app.services.work_skills import WorkChatSkills
from app.work.ai import WorkAiService
from app.work.changes import WorkChangeService
from app.work.db import WorkDatabase
from app.work.drafts import TaskDraftService
from app.work.inspect import WorkInspector
from app.work.permissions import WorkAccessMode, build_gate
from app.work.seed import seed_demo, seed_demo_links
from app.work.service import WorkService

logger = logging.getLogger("skh.container")


class ConfigurationError(RuntimeError):
    pass


@dataclass
class Container:
    settings: Settings
    repository: KnowledgeRepository
    search_provider: SqliteFtsSearchProvider
    ai: AIProvider
    corporate: CorporateKnowledgeConnector
    proposal_publisher: ProposalPublisher
    confluence_publisher: ConfluencePublisher
    tasks: TaskSystemAdapter
    proposal_store: ProposalStore
    knowledge: KnowledgeService
    search: SearchService
    assistant: AssistantService
    proposals: ProposalService
    authoring: AuthoringService
    integrations: IntegrationService
    policy: AuthorizationPolicy
    publication_store: PublicationStore
    publications: PublicationService
    graph: GraphService
    links: LinkService
    metadata: MetadataService
    template_hub: TemplateHubService
    ai_workflows: AiWorkflowService
    attachments: AttachmentService
    skills: AssistantSkillService
    template_studio: TemplateStudioService
    work: WorkService
    work_ai: WorkAiService
    work_changes: WorkChangeService
    work_drafts: TaskDraftService
    onboarding: OnboardingService
    proposal_batches: ProposalBatchService
    entity_graph: EntityGraphService
    relationship_discovery: RelationshipDiscoveryService
    conversations: ConversationService
    quality_review: QualityReviewService
    actuality: ActualityService  # «Актуальность»: the analyst's assessment (docs/DOCUMENT_ACTUALITY.md)
    # Optional modules (docs/OPTIONAL_MODULES.md): the allowlisted ones that are installed, and the enabled runtimes.
    extensions: ExtensionHost
    discovery: DiscoveryStore | None = None
    external: ExternalEvidenceService | None = None
    instructions: RuntimeInstructions | None = None
    # Server-side identity provider (the SSO seam; tests install a fake-but-server-side one). None = local demo.
    identity: IdentityProvider | None = None
    # M13 (docs/ADR_M13_ORCHESTRATION.md): the workflow orchestrator of the M13 skills; None = flag off (exactly M12).
    orchestrator: WorkflowOrchestrator | None = None
    # M14.E1 (docs/m14/09 §3): the derived semantic profiles; None = the experiment is off (the API answers 503).
    semantic_profiles: ProfileStore | None = None

    def demo_user(self) -> UserContext:
        return demo_operator()

    def close(self) -> None:
        self.search_provider.close()
        self.proposal_store.close()
        self.publication_store.close()
        self.attachments.close()
        self.conversations.close()
        self.quality_review.store.close()
        if self.knowledge.actuality_store is not None:
            self.knowledge.actuality_store.close()


async def _reader_document(
    knowledge: KnowledgeService, user: UserContext, document_id: str
) -> DocumentRecord | None:
    """A document of the READER's snapshot (None: missing or hidden — answered alike)."""
    return (await knowledge.snapshot(user)).get(document_id)


def demo_operator() -> UserContext:
    return UserContext(
        user_id="local-demo-user",
        display_name="Демо-пользователь (localhost)",
        roles=["reader", "editor"],
        allowed_spaces=None,
        is_demo=True,
    )


def build_work(settings: Settings) -> WorkService:
    """M6 Work Management: the access gate from configuration, the work database (migrated, backed up before a
    migration), and the synthetic demo projects in the single-operator modes."""
    gate = build_gate(
        task_system=settings.task_system,
        auth_mode=settings.auth_mode,
        public_exposure=settings.work_public_exposure,
        writes_enabled=settings.work_writes_enabled,
        shared_login_writes=settings.work_shared_login_writes,
    )
    timezone = settings.work_default_timezone
    if not WorkService.valid_timezone(timezone):
        logger.warning("WORK_DEFAULT_TIMEZONE=%s is not a known IANA zone here; using UTC", timezone)
        timezone = "UTC"
    db = (
        WorkDatabase(settings.work_state_file, backup_before_migrate=settings.work_backup_on_migrate)
        if gate.mode != WorkAccessMode.disabled
        else None
    )
    service = WorkService(
        db,
        gate,
        operator=demo_operator(),
        default_timezone=timezone,
        preview_ttl_seconds=settings.work_preview_ttl_seconds,
    )
    if db is not None and settings.work_seed_demo and gate.mode != WorkAccessMode.membership:
        report = seed_demo(db, now=service.now(), timezone=timezone)
        if report.created or report.skipped_key_conflict:
            logger.info(
                "work demo seed created=%s skipped_key_conflict=%s tasks=%s",
                report.created,
                report.skipped_key_conflict,
                report.tasks_created,
            )
    return service


def seed_work_links(container: Container, snapshot: KnowledgeSnapshot) -> None:
    """Demo task ↔ document links (single-operator modes with WORK_SEED_DEMO=true), against the operator's knowledge
    snapshot read at start-up: only documents present in the base, with the revision seen now."""
    settings, work = container.settings, container.work
    if not settings.work_seed_demo or work.gate.mode in (WorkAccessMode.membership, WorkAccessMode.disabled):
        return

    def document(doc_id: str) -> tuple[str, str] | None:
        doc = None if doc_id.lower() in snapshot.duplicates else snapshot.get(doc_id)
        return (doc.id, doc.revision) if doc is not None else None

    report = seed_demo_links(work.db, document=document, now=work.now())
    if report.created or report.missing_documents:
        logger.info(
            "work demo links created=%s existing=%s missing_documents=%s",
            report.created,
            report.existing,
            report.missing_documents,
        )


def build_repository(settings: Settings) -> KnowledgeRepository:
    if settings.knowledge_backend == "local":
        if settings.seed_fixtures:
            seed_from_fixtures(settings.fixtures_root, settings.knowledge_root)
        else:
            settings.knowledge_root.mkdir(parents=True, exist_ok=True)
        return LocalKnowledgeRepository(
            settings.knowledge_root,
            max_document_bytes=settings.max_document_bytes,
            content_is_demo=settings.local_content_is_demo,
            refresh_seconds=settings.repository_refresh_seconds,
        )
    problem = validate_gitlab_config(
        settings.gitlab_url,
        settings.gitlab_project_id,
        settings.gitlab_token,
        settings.gitlab_allow_insecure_http,
        frozenset(settings.mock_service_host_list)
        if settings.integration_profile == "integration_mock"
        else frozenset(),
    )
    if problem:
        raise ConfigurationError(f"KNOWLEDGE_BACKEND=gitlab: {problem}")
    client = GitLabClient(
        base_url=settings.gitlab_url,
        project_id=settings.gitlab_project_id,
        token=settings.gitlab_token,
        timeout_seconds=settings.gitlab_timeout_seconds,
        verify=_verify(settings, settings.gitlab_ca_bundle),
    )
    return GitLabKnowledgeRepository(
        client,
        project_id=settings.gitlab_project_id,
        branch=settings.gitlab_default_branch,
        knowledge_path=settings.gitlab_knowledge_path,
        max_document_bytes=settings.max_document_bytes,
        max_files=settings.gitlab_max_files,
        refresh_seconds=settings.gitlab_refresh_seconds,
    )


def build_ai(settings: Settings, instructions: RuntimeInstructions | None = None) -> AIProvider:
    if settings.ai_provider == "mock":
        return MockAIProvider()
    if settings.ai_provider == "disabled":
        return DisabledAIProvider()
    if settings.ai_provider == "claude_cli":
        return ClaudeCodeCLIProvider(
            worker_url=settings.claude_cli_worker_url,
            timeout_seconds=settings.claude_cli_timeout_seconds,
            draft_timeout_seconds=settings.claude_cli_draft_timeout_seconds,
            max_context_chars=settings.ai_max_context_chars,
            instructions=instructions,
        )
    return OpenAICompatibleAIProvider(
        base_url=settings.ai_base_url,
        model=settings.ai_model,
        api_key=settings.ai_api_key,
        timeout_seconds=settings.ai_timeout_seconds,
        allowed_hosts=settings.ai_allowed_host_list,
        allow_insecure_http=settings.ai_allow_insecure_http,
        max_context_chars=settings.ai_max_context_chars,
        max_response_bytes=settings.ai_max_response_bytes,
        verify=_verify(settings, settings.ai_ca_bundle),
        instructions=instructions,
    )


def _verify(settings: Settings, bundle: str) -> ssl.SSLContext | bool:
    try:
        return tls_verify(settings, bundle)
    except (ValueError, ssl.SSLError) as exc:
        raise ConfigurationError(str(exc)) from exc


def build_corporate(settings: Settings) -> CorporateKnowledgeConnector:
    if settings.confluence_connector == "disabled":
        return DisabledCorporateConnector()
    if settings.confluence_connector == "mock":
        return MockCorporateConnector(
            settings.confluence_space_list or None,
            corpus_path=settings.confluence_mock_pages_file,
            state_path=settings.confluence_mock_state_file,
        )
    result_map = parse_result_map(settings.confluence_mcp_result_map)
    return ConfluenceMCPConnector(
        McpClient(
            url=settings.confluence_mcp_url,
            token=settings.confluence_mcp_auth_token,
            timeout_seconds=settings.confluence_mcp_timeout_seconds,
            verify=_verify(settings, settings.confluence_mcp_ca_bundle),
        ),
        tool_map=parse_tool_map(settings.confluence_mcp_tool_map),
        allowlisted_spaces=settings.confluence_space_list,
        link_hosts=settings.confluence_link_host_list,
        max_body_chars=settings.confluence_max_body_chars,
        result_map=result_map,
        result_map_valid=result_map is not None,
        web_base_url=settings.confluence_web_base_url,
        status_ttl_seconds=settings.confluence_mcp_status_ttl_seconds,
    )


def build_proposal_publisher(settings: Settings, repository: KnowledgeRepository) -> ProposalPublisher:
    if not settings.gitlab_proposals_enabled:
        return DisabledProposalPublisher()
    if not isinstance(repository, GitLabKnowledgeRepository):
        raise ConfigurationError("GITLAB_PROPOSALS_ENABLED=true требует KNOWLEDGE_BACKEND=gitlab.")
    allowed = settings.gitlab_write_allowed_project_id_list
    if not allowed and settings.integration_profile == "integration_mock":
        return GitLabMRPublisher(repository)  # declared test doubles only (enforced by the profile rules)
    return GitLabMRPublisher(repository, allowed_project_ids=frozenset(allowed))


def build_confluence_publisher(settings: Settings) -> ConfluencePublisher:
    """disabled (no REST URL) · dry_run_only (URL, write off) · write (only where the profile allows it;
    `security_violations` has already refused every other combination at startup)."""
    if not settings.confluence_rest_url:
        return DisabledConfluencePublisher()
    client = ConfluenceDCClient(
        base_url=settings.confluence_rest_url,
        token=settings.confluence_rest_token,
        timeout_seconds=settings.confluence_rest_timeout_seconds,
        verify=_verify(settings, settings.confluence_rest_ca_bundle),
    )
    target = settings.target_kind(settings.confluence_rest_url)
    write = settings.confluence_publish_enabled and (
        (settings.integration_profile == "integration_mock" and target == "mock")
        or settings.integration_profile == "live_write_staging"
    )
    return ConfluenceRESTPublisher(
        client,
        space_key=settings.confluence_target_space,
        parent_id=settings.confluence_parent_page_id,
        write_enabled=write,
        target_kind=target,
    )


def tool_limits(settings: Settings) -> ToolLoopLimits:
    # drafts_propose runs the existing workflow, which calls the model itself: its own (longer) deadline.
    model_timeout = (
        settings.claude_cli_draft_timeout_seconds
        if settings.ai_provider == "claude_cli"
        else settings.ai_timeout_seconds * 2
    )
    return ToolLoopLimits(
        max_rounds=settings.ai_tools_max_rounds,
        max_calls_per_round=settings.ai_tools_max_calls_per_round,
        max_calls_total=settings.ai_tools_max_calls_total,
        tool_timeout_seconds=settings.ai_tools_timeout_seconds,
        proposal_timeout_seconds=min(model_timeout, settings.ai_tools_budget_seconds),
        budget_seconds=settings.ai_tools_budget_seconds,
        result_chars=settings.ai_tools_result_chars,
        transcript_chars=settings.ai_tools_transcript_chars,
    )


def build_policy(settings: Settings) -> AuthorizationPolicy:
    # local_demo: one operator on loopback (enforced at startup). Anything else fails closed until a
    # corporate SSO/RBAC policy exists (docs/SSO_RBAC_REQUIREMENTS.md).
    return LocalDemoPolicy() if settings.auth_mode == "local_demo" else DenyAllPolicy()


def build_container(settings: Settings, extensions: ExtensionHost | None = None) -> Container:
    repository = build_repository(settings)
    search_provider = SqliteFtsSearchProvider(settings.search_index_file)
    instructions = load_instructions(
        settings.resolve_path(Path(settings.assistant_instructions_dir))
        if settings.assistant_instructions_dir
        else DEFAULT_INSTRUCTIONS_DIR
    )
    ai = build_ai(settings, instructions)
    corporate = build_corporate(settings)
    proposal_publisher = build_proposal_publisher(settings, repository)
    confluence_publisher = build_confluence_publisher(settings)
    work = build_work(settings)
    # Optional modules: an enabled one brings its own schema in work.sqlite3 up to date, then may attach its task-write
    # observer to WorkService (the generic seam); an installed but disabled one only serves its «выключено» routes.
    host = extensions if extensions is not None else ExtensionHost(settings, discover())
    host.activate(work, work_enabled=work.gate.mode != WorkAccessMode.disabled)
    tasks: TaskSystemAdapter = (
        DisabledTaskSystem() if work.gate.mode == WorkAccessMode.disabled else NativeTaskSystem(work.gate)
    )
    store = ProposalStore(settings.app_state_file)
    discovery = (
        DiscoveryStore(
            settings.app_state_file,
            retention_hours=settings.discovery_retention_hours,
            store_query_text=settings.discovery_store_query_text,
            key_file=(
                settings.resolve_path(Path(settings.discovery_hmac_key_file))
                if settings.discovery_hmac_key_file
                else settings.app_state_file.parent / "discovery.key"
            ),
        )
        if settings.discovery_enabled
        else None
    )
    external = (
        ExternalEvidenceService(
            corporate,
            discovery,
            ExternalLimits(
                candidates=settings.external_candidates,
                fetches=settings.external_fetches,
                fragments=settings.external_fragments,
                context_chars=settings.external_context_chars,
                cache_pages=settings.external_cache_pages,
                cache_ttl_seconds=settings.external_cache_ttl_seconds,
                concurrency=settings.external_concurrency,
                timeout_seconds=settings.external_timeout_seconds,
                deadline_seconds=settings.external_deadline_seconds,
                breaker_failures=settings.external_breaker_failures,
                breaker_reset_seconds=settings.external_breaker_reset_seconds,
            ),
        )
        if corporate.enabled
        else None
    )
    knowledge = KnowledgeService(
        repository,
        search_provider,
        review_stale_days=settings.review_stale_days,
        freshness_policy=settings.freshness_policy() if settings.freshness_enabled else None,
        structured_tables=settings.structured_tables_enabled,
    )
    knowledge.actuality_store = ActualityStore(settings.app_state_file)
    knowledge_prefix = settings.gitlab_knowledge_path if settings.knowledge_backend == "gitlab" else ""
    templates_dir = (
        settings.resolve_path(Path(settings.document_templates_dir))
        if settings.document_templates_dir
        else DEFAULT_TEMPLATES_DIR
    )
    publication_store = PublicationStore(settings.publication_state_file)
    publications = PublicationService(
        store=publication_store,
        publisher=confluence_publisher,
        repository=repository,
        knowledge=knowledge,
        merge_evidence=repository.merged_merge_request
        if isinstance(repository, GitLabKnowledgeRepository)
        else None,
        project_id=settings.gitlab_project_id if settings.knowledge_backend == "gitlab" else "local",
        publish_statuses=settings.confluence_publish_status_list,
    )
    publications.recover()
    templates = TemplateRegistry(templates_dir, settings.app_state_file)
    knowledge.on_refresh(lambda: templates.reload())
    knowledge.template_registry_label = lambda: templates.label
    authoring = AuthoringService(
        templates=templates,
        repository=repository,
        knowledge=knowledge,
        store=store,
        ai=ai,
        knowledge_prefix=knowledge_prefix,
        max_document_bytes=settings.max_document_bytes,
    )
    assistant_service = AssistantService(
        knowledge,
        corporate,
        ai,
        max_context_chars=settings.ai_max_context_chars,
        external=external,
        discovery=discovery,
        instructions_version=lambda: instructions.version,
        gate=EvidenceGate(
            GateSettings(
                policy=settings.external_gate,
                timeout_seconds=settings.external_gate_timeout_seconds,
                cards=settings.external_gate_cards,
                card_chars=settings.external_gate_card_chars,
                context_chars=settings.external_gate_context_chars,
                repair=settings.external_gate_repair,
                invalid_fallback=settings.external_gate_invalid_fallback,
                max_searches=settings.external_gate_max_searches,
                rate_limit=settings.external_gate_rate_limit,
                rate_window_seconds=settings.external_gate_rate_window_seconds,
                ask_known=settings.external_gate_request_known,
            )
        ),
        rewriter=QueryRewriter(
            RewriteSettings(
                mode=settings.query_rewrite,
                timeout_seconds=settings.query_rewrite_timeout_seconds,
                max_queries=settings.query_rewrite_max_queries,
                vocabulary=settings.query_rewrite_vocabulary,
            )
        ),
    )
    proposal_service = ProposalService(
        store,
        repository,
        proposal_publisher,
        ai,
        max_document_bytes=settings.max_document_bytes,
        knowledge_prefix=knowledge_prefix,
        app_public_url=settings.app_public_url,
        on_merged=lambda: knowledge.refresh(),
        authoring=authoring,
        after_sync=publications.on_document_merged,
        structured_tables=settings.structured_tables_enabled,
    )
    graph_service = GraphService(knowledge, templates.graph_entries)
    entity_graph = EntityGraphService(knowledge)
    link_service = LinkService(knowledge)
    metadata_service = MetadataService(knowledge, authoring, repository)
    onboarding = OnboardingService(
        OnboardingStore(settings.app_state_file),
        knowledge=knowledge,
        metadata=metadata_service,
        proposals=proposal_service,
        limits=IngestLimits(
            upload_bytes=settings.onboarding_upload_mb * 1024 * 1024,
            expanded_bytes=settings.onboarding_expanded_mb * 1024 * 1024,
            max_files=settings.onboarding_max_files,
            file_bytes=settings.onboarding_file_mb * 1024 * 1024,
            max_ratio=settings.onboarding_max_ratio,
        ),
        ttl_hours=settings.onboarding_ttl_hours,
        ai_items=settings.onboarding_ai_items,
        workers=settings.onboarding_analysis_workers,
        file_seconds=settings.onboarding_file_seconds,
        user_quota_mb=settings.onboarding_user_quota_mb,
        total_quota_mb=settings.onboarding_total_quota_mb,
        retention_days=settings.onboarding_retention_days,
    )
    onboarding.suggester = OnboardingSuggester(ai, authoring.registry)
    onboarding.runner.concurrency = settings.onboarding_ai_concurrency
    onboarding.runner.review_calls = settings.onboarding_batch_review_calls
    # DEF-53: the import's relation hypotheses are M10 rule extraction and follow its feature gate
    onboarding.relation_hypotheses = settings.relationship_discovery_enabled and settings.entity_graph_enabled
    onboarding.entity_graph = entity_graph  # M10: relation hypotheses across the staged files
    relationship_discovery = RelationshipDiscoveryService(
        DiscoveryCandidateStore(settings.app_state_file),
        knowledge=knowledge,
        entity_graph=entity_graph,
        proposals=proposal_service,
        provider=ai,
        limits=DiscoveryLimits(
            max_documents=settings.relationship_discovery_max_documents,
            model_calls=settings.relationship_discovery_model_calls,
        ),
    )
    # M12-G3 «Проверка качества»: rules over the reader's snapshot; the optional model only when switched on, capable
    # and the documents are synthetic (DEF-06). Nothing is written to a document. Switched off, not even its tables
    # are created (DEF-M12-016); its routes answer 503 before reaching the store.
    quality_review = QualityReviewService(
        QualityReviewStore(settings.app_state_file, create_schema=settings.quality_review_enabled),
        knowledge=knowledge,
        proposals=proposal_service,
        templates=templates,
        provider=ai,
        model_enabled=settings.quality_review_model_enabled,
    )
    ai_workflows = AiWorkflowService(
        store=AiProposalStore(settings.app_state_file),
        ai=ai,
        knowledge=knowledge,
        authoring=authoring,
        proposals=proposal_service,
        metadata=metadata_service,
        links=link_service,
        graph=graph_service,
        assistant=assistant_service,
    )
    attachments = AttachmentService(
        AttachmentStore(settings.app_state_file), ttl_seconds=settings.attachments_ttl_hours * 3600.0
    )
    skills = AssistantSkillService(
        assistant=assistant_service, workflows=ai_workflows, attachments=attachments, knowledge=knowledge
    )
    template_hub = TemplateHubService(authoring, knowledge)
    policy = build_policy(settings)
    proposal_batches = ProposalBatchService(
        proposal_service,
        policy,
        refresh_knowledge=lambda: knowledge.refresh(),
        max_files=settings.gitlab_batch_max_files,
        max_bytes=settings.gitlab_batch_max_mb * 1024 * 1024,
    )
    proposal_batches.import_notes = onboarding.import_notes
    onboarding.attach_drafts = proposal_batches.attach_import
    onboarding.proposal_batch_of = proposal_batches.batch_of_source
    template_studio = TemplateStudioService(
        registry=templates, knowledge=knowledge, ai=ai, workflows=ai_workflows, policy=policy
    )
    # M6 «AI план»: typed task-plan proposals through the configured AIProvider (an optional capability; the mock and
    # the disabled provider have none, so the feature says it is unavailable instead of faking a plan).
    work_ai = WorkAiService(work, knowledge, ai)
    work.ai_planning = work_ai.available
    # M7: change-set proposals for existing tasks (same optional-capability rule as «AI план») and the chat work skills
    # over the SAME work services; one WorkInspector serves the `work_inspect` tool and `analyze_project` alike.
    work_changes = WorkChangeService(work, knowledge, ai)
    work_drafts = TaskDraftService(work, ai)
    work_inspector = WorkInspector(work, may_view=lambda user: policy.allows(user, Action.view_tasks))
    skills.attach_work(
        WorkChatSkills(
            work=work,
            work_ai=work_ai,
            changes=work_changes,
            drafts=work_drafts,
            inspector=work_inspector,
            knowledge=knowledge,
            assistant=assistant_service,
            policy=policy,
        )
    )
    conversations = ConversationService(
        ConversationStore(
            settings.app_state_file,
            ConversationLimits(
                retention_seconds=settings.assistant_history_retention_days * 86400.0,
                max_conversations=settings.assistant_history_max_conversations,
                max_turns=settings.assistant_history_max_turns,
                max_answer_chars=settings.assistant_history_max_answer_kb * 1024,
            ),
        ),
        knowledge=knowledge,
        attachments=attachments,
        policy=policy,
        external=external,
        enabled=settings.assistant_history_enabled,
    )
    # M14 (ADR-M14-01): the typed graph operations of graph_inspect over both graphs — only together with M13.
    m14 = settings.m14_graph_evidence_enabled and settings.m13_orchestration_enabled
    m14_entity_graph = entity_graph if m14 and settings.entity_graph_enabled else None
    profiles = (
        ProfileStore(
            actuality=knowledge.actuality_store,
            scopes=load_scopes(settings.m14_semantic_profile_scopes_file),
        )
        if m14_entity_graph is not None and settings.m14_semantic_profiles_enabled
        else None
    )
    # M5.7: the tool loop. Off when disabled by configuration or when the runtime policy fell back to the built-in
    # safe text (which forbids tools): fail closed, never a tool loop under a weaker prompt.
    if settings.ai_tools_enabled and not instructions.fallback:
        assistant_service.attach_tools(
            ToolLoop(
                SystemToolExecutor(
                    knowledge=knowledge,
                    links=link_service,
                    graph=graph_service,
                    templates=template_hub,
                    workflows=ai_workflows,
                    # M6: read-only work facts; the global policy decides who may view tasks at all.
                    work=work_inspector,
                    entity_graph=m14_entity_graph,
                    m14=m14,
                ),
                tool_limits(settings),
            ),
            can_propose=lambda user: policy.allows(user, Action.create_proposal),
        )
    # M13: the orchestrator of the explicit M13 skills (off by default). Fail closed like the tool loop: no M13 under the
    # built-in fallback policy. Its executor is the same read-only executor class; each step narrows it to the skill.
    orchestrator: WorkflowOrchestrator | None = None
    if settings.m13_orchestration_enabled and not instructions.fallback:
        orchestrator = WorkflowOrchestrator(
            assistant=assistant_service,
            knowledge=knowledge,
            executor=SystemToolExecutor(
                knowledge=knowledge,
                links=link_service,
                graph=graph_service,
                templates=template_hub,
                entity_graph=m14_entity_graph,
                m14=m14,
            ),
            settings=settings,
            services={
                "graph": graph_service,
                "links": link_service,
                # M14: graph intelligence and evidence reasoning (None / False while M14 is off)
                "entity_graph": m14_entity_graph,
                "m14": m14,
                "m14_evidence": m14 and settings.m14_evidence_reasoning_enabled,  # False: ablation B_graph
                "profiles": profiles,  # M14.E1: None while the experiment is off
                "templates": templates,
                "template_hub": template_hub,
                "workflows": ai_workflows,
                # A3: server-derived idempotency keys of the coauthor's draft proposals (one small table, additive)
                "proposal_keys": ProposalKeyStore(
                    settings.app_state_file,
                    lease=lease_for(WorkflowLimits.from_settings(settings).wall_seconds),
                ),
                "can_propose": lambda user: policy.allows(user, Action.create_proposal),
            },
        )
        skills.attach_orchestrator(orchestrator)
    return Container(
        settings=settings,
        repository=repository,
        search_provider=search_provider,
        ai=ai,
        corporate=corporate,
        proposal_publisher=proposal_publisher,
        confluence_publisher=confluence_publisher,
        tasks=tasks,
        proposal_store=store,
        knowledge=knowledge,
        search=SearchService(knowledge, corporate),
        assistant=assistant_service,
        proposals=proposal_service,
        authoring=authoring,
        publication_store=publication_store,
        publications=publications,
        integrations=IntegrationService(
            settings=settings,
            repository=repository,
            search=search_provider,
            ai=ai,
            corporate=corporate,
            proposal_publisher=proposal_publisher,
            confluence_publisher=confluence_publisher,
            tasks=tasks,
            extension_rows=host.status_rows,
        ),
        policy=policy,
        graph=graph_service,
        links=link_service,
        metadata=metadata_service,
        ai_workflows=ai_workflows,
        attachments=attachments,
        skills=skills,
        template_hub=template_hub,
        template_studio=template_studio,
        work=work,
        work_ai=work_ai,
        work_changes=work_changes,
        work_drafts=work_drafts,
        onboarding=onboarding,
        proposal_batches=proposal_batches,
        entity_graph=entity_graph,
        relationship_discovery=relationship_discovery,
        quality_review=quality_review,
        actuality=ActualityService(
            knowledge.actuality_store,
            document=lambda user, document_id: _reader_document(knowledge, user, document_id),
            audit=store.audit,
        ),
        conversations=conversations,
        discovery=discovery,
        external=external,
        instructions=instructions,
        extensions=host,
        orchestrator=orchestrator,
        semantic_profiles=profiles,
    )
