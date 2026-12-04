"""DEF-53 feature gates for M8 / M9 / M10 / M12 routes (applied where the routers are included, see app/main.py)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends

from app.api.deps import get_container
from app.container import Container
from app.errors import ApiError

FEATURES: dict[str, tuple[str, str]] = {
    "onboarding": ("onboarding_enabled", "«Массовый импорт» (M8)"),
    "entity_graph": ("entity_graph_enabled", "«Предметные сущности» (M9)"),
    "relationship_discovery": ("relationship_discovery_enabled", "«Связи на проверке» (M10)"),
    "freshness": ("freshness_enabled", "«Актуальность документов» (M12)"),
    "impact_preview": ("impact_preview_enabled", "«Влияние изменений» (M12)"),
    "quality_review": ("quality_review_enabled", "«Проверка качества» (M12)"),
    "decision_history": ("decision_history_enabled", "«История решений» (M12)"),
}


def feature_gate(feature: str) -> Callable[[Container], None]:
    """A dependency refusing every route of a disabled feature with an honest 503 that names its flag."""
    attribute, title = FEATURES[feature]

    def gate(container: Annotated[Container, Depends(get_container)]) -> None:
        if not getattr(container.settings, attribute):
            raise ApiError(
                503,
                "feature_disabled",
                f"Раздел {title} выключен настройкой {attribute.upper()}=false на этом стенде.",
            )

    return gate
