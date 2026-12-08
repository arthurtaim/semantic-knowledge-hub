"""Health, session and integration status."""

from __future__ import annotations

from contextlib import suppress
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import __version__
from app.adapters.knowledge.base import RepositoryUnavailableError
from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import IntegrationsResponse, SyncStatus, UserContext
from app.errors import ApiError

router = APIRouter(prefix="/api", tags=["system"])


class HealthResponse(BaseModel):
    status: str
    mode: str
    version: str


class SpeechToTextFeature(BaseModel):
    """Which browser adapter the composer's microphone uses (STT_ADAPTER) and whether the browser may fall back to
    its cloud recognition (STT_ALLOW_CLOUD). The server itself never sees audio or a transcript."""

    adapter: Literal["disabled", "web_speech", "sber_browser"] = "disabled"
    allow_cloud: bool = False


class SessionFeatures(BaseModel):
    ai_mode: str
    ai_provider: str
    ai_edit_suggestions: bool
    ai_authoring: bool
    corporate_search: str
    gitlab_proposals: bool
    confluence_publish: bool
    # M6: local_operator | read_only | membership | disabled (details: GET /api/work/capabilities)
    work_management: str = "disabled"
    # DEF-53 feature gates (the UI hides disabled sections; their routes answer 503 feature_disabled)
    onboarding: bool = True
    entity_graph: bool = True
    relationship_discovery: bool = True
    freshness: bool = True  # M12-G1 «Актуальность»
    impact_preview: bool = True  # M12-G2 «Влияние изменений»
    quality_review: bool = True  # M12-G3 «Проверка качества»
    decision_history: bool = True  # M12-G5 «История решений»
    # M12-G4: merged cells (```skh-table) rendered and editable; off by default (STRUCTURED_TABLES_ENABLED)
    structured_tables: bool = False
    # M13: AI Assistant 2.0 workflow skills (M13_ORCHESTRATION_ENABLED); off by default
    orchestration: bool = False
    # Voice dictation (docs/SPEECH_TO_TEXT.md): recognised in the browser; `disabled` = no microphone in the composer
    speech_to_text: SpeechToTextFeature = Field(default_factory=lambda: SpeechToTextFeature())


class SessionResponse(BaseModel):
    user: UserContext
    auth_mode: str
    demo_content: bool
    knowledge_backend: str
    authorization_policy: str
    features: SessionFeatures


@router.get("/health", response_model=HealthResponse)
async def health(container: Annotated[Container, Depends(get_container)]) -> HealthResponse:
    return HealthResponse(status="ok", mode=container.settings.auth_mode, version=__version__)


@router.get("/session", response_model=SessionResponse)
async def session(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.view_system))],
) -> SessionResponse:
    settings = container.settings
    corporate_status = await container.corporate.status()
    return SessionResponse(
        user=user,
        auth_mode=settings.auth_mode,
        demo_content=settings.knowledge_backend == "local" and settings.local_content_is_demo,
        knowledge_backend=settings.knowledge_backend,
        authorization_policy=container.policy.name,
        features=SessionFeatures(
            ai_mode=container.ai.mode,
            ai_provider=container.settings.ai_provider,
            ai_edit_suggestions=container.ai.supports_edit_suggestions,
            ai_authoring=container.ai.mode != "disabled" and container.ai.supports_authoring,
            corporate_search=corporate_status.state,
            gitlab_proposals=container.proposal_publisher.enabled,
            confluence_publish=container.confluence_publisher.enabled,
            work_management=container.work.gate.mode.value,
            onboarding=container.settings.onboarding_enabled,
            entity_graph=container.settings.entity_graph_enabled,
            relationship_discovery=container.settings.relationship_discovery_enabled,
            freshness=container.settings.freshness_enabled,
            impact_preview=container.settings.impact_preview_enabled,
            quality_review=container.settings.quality_review_enabled,
            decision_history=container.settings.decision_history_enabled,
            structured_tables=container.settings.structured_tables_enabled,
            orchestration=container.settings.m13_orchestration_enabled,
            speech_to_text=SpeechToTextFeature(
                adapter=container.settings.stt_adapter, allow_cloud=container.settings.stt_allow_cloud
            ),
        ),
    )


@router.get("/integrations/status", response_model=IntegrationsResponse)
async def integrations_status(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.view_system))],
) -> IntegrationsResponse:
    # Fail closed for knowledge, not for diagnostics: every integration still reports its own state, and
    # the repository's status says what is wrong and what to fix.
    with suppress(RepositoryUnavailableError):
        await container.knowledge.snapshot(user)  # make document counts current
    return await container.integrations.status()


@router.get("/index/status", response_model=SyncStatus)
async def index_status(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.view_system))],
) -> SyncStatus:
    return await container.knowledge.sync_status(user)


@router.post("/index/sync", response_model=SyncStatus)
async def index_sync(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.sync_knowledge))],
    rebuild: bool = False,
) -> SyncStatus:
    """Manual re-synchronisation of the knowledge source and the search index (`rebuild`: repair by a full
    index rebuild). The response carries the structured result: added / updated / renamed / deleted /
    rejected, generation, checksum, elapsed time."""
    try:
        await container.knowledge.refresh(full=True, rebuild_index=rebuild)
    except RepositoryUnavailableError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message) from exc
    return await container.knowledge.sync_status(user)
