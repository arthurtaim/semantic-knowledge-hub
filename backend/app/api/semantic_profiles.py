"""M14.E1 Semantic Profiles API (docs/m14/09 §3; experiment). Read-only; computed from the reader's own snapshot.

503 `feature_disabled` unless M14_SEMANTIC_PROFILES_ENABLED, M14 and M13 are on. A profile of a subject the reader
cannot see answers 404 exactly like an unknown id (no trace of its existence, counts or sources)."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Path

from app.adapters.ai.base import AIProviderError, ProfileGenerationAIProvider
from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.profiles import ProfileInfo, ProfileListItem
from app.errors import ApiError
from app.services import semantic_profiles as sp

router = APIRouter(prefix="/api/semantic-profiles", tags=["semantic-profiles"])


def _store(container: Annotated[Container, Depends(get_container)]) -> sp.ProfileStore:
    if container.semantic_profiles is None:
        raise ApiError(
            503,
            "feature_disabled",
            "Раздел «Семантические паспорта» (M14.E1) выключен: нужны M14_SEMANTIC_PROFILES_ENABLED=true, "
            "M14_GRAPH_EVIDENCE_ENABLED=true и M13_ORCHESTRATION_ENABLED=true.",
        )
    return container.semantic_profiles


@router.get("", response_model=list[ProfileListItem])
async def list_profiles(
    # the permission is checked first: a reader without it learns nothing, not even whether the experiment is on
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    container: Annotated[Container, Depends(get_container)],
    store: Annotated[sp.ProfileStore, Depends(_store)],
) -> list[ProfileListItem]:
    snapshot = await container.knowledge.snapshot(user)
    # M14.1 GR-09: a profile never stands on an older generation's projection
    egraph = await container.entity_graph.current_for(
        snapshot, container.knowledge.generation_label(snapshot)
    )
    return await store.fetch_all(snapshot, egraph)


@router.get("/{profile_id}", response_model=ProfileInfo)
async def get_profile(
    # the permission is checked first: a reader without it learns nothing, not even whether the experiment is on
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    container: Annotated[Container, Depends(get_container)],
    store: Annotated[sp.ProfileStore, Depends(_store)],
    profile_id: Annotated[str, Path(max_length=80)],
) -> ProfileInfo:
    not_found = ApiError(404, "profile_not_found", "Паспорт не найден.")
    snapshot = await container.knowledge.snapshot(user)
    # M14.1 GR-09: a profile never stands on an older generation's projection
    egraph = await container.entity_graph.current_for(
        snapshot, container.knowledge.generation_label(snapshot)
    )
    subject = store.subject(
        profile_id, egraph
    )  # M14.1 SM-05: subjects come from the projection and declared scopes
    if subject is None:
        raise not_found
    profile = await store.fetch(subject, snapshot, egraph)
    if profile is None:
        raise not_found
    return profile


@router.post("/{profile_id}/generate", response_model=ProfileInfo)
async def generate_profile(
    # generation costs a model call: the permission of asking the assistant, checked first
    user: Annotated[UserContext, Depends(require(Action.ask_assistant))],
    container: Annotated[Container, Depends(get_container)],
    store: Annotated[sp.ProfileStore, Depends(_store)],
    profile_id: Annotated[str, Path(max_length=80)],
) -> ProfileInfo:
    """M14.1 SM-03 (experiment `llm/1`): ONE model call over the verified quotes of the reader's own extractive build.
    The result is kept only if every input is still what the reader sees after the call (fail-closed)."""
    if not container.settings.m14_semantic_profile_generation_enabled:
        raise ApiError(
            503,
            "feature_disabled",
            "Генерация паспорта моделью (M14.1, эксперимент) выключена: M14_SEMANTIC_PROFILE_GENERATION_ENABLED=false.",
        )
    provider = container.ai
    if not getattr(provider, "supports_profile_generation", False):
        raise ApiError(503, "generation_unsupported", "Текущий провайдер модели не составляет паспорта.")
    not_found = ApiError(404, "profile_not_found", "Паспорт не найден.")
    snapshot = await container.knowledge.snapshot(user)
    egraph = await container.entity_graph.current_for(
        snapshot, container.knowledge.generation_label(snapshot)
    )
    subject = store.subject(profile_id, egraph)
    if subject is None:
        raise not_found
    try:
        profile, key = await store.generate(
            subject, snapshot, egraph, cast(ProfileGenerationAIProvider, provider)
        )
    except AIProviderError as exc:
        raise ApiError(
            502, "generation_failed", "Модель не составила паспорт; показан извлечённый паспорт."
        ) from exc
    if profile is None:
        raise not_found
    if key is not None:
        fresh = await container.knowledge.snapshot(
            user
        )  # access and actuality re-checked before the result is kept
        if not sp.still_visible(profile, fresh, store.actuality):
            raise ApiError(
                409, "sources_changed", "Источники паспорта изменились во время генерации; повторите."
            )
        store.keep(key, profile)
    return profile
