"""Optional modules as the frontend sees them (docs/OPTIONAL_MODULES.md): which allowlisted modules are installed,
enabled, and which UI slots they serve. Readable by every viewer (also through the read-only gateway); no secrets."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext

router = APIRouter(prefix="/api", tags=["extensions"])


class ExtensionItem(BaseModel):
    id: str
    title: str
    installed: bool
    enabled: bool
    state: Literal["not_installed", "disabled", "enabled", "error"]
    version: str | None
    capabilities: list[str]
    message: str


class ExtensionsResponse(BaseModel):
    items: list[ExtensionItem]


@router.get("/extensions", response_model=ExtensionsResponse)
def list_extensions(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.view_system))],
) -> ExtensionsResponse:
    return ExtensionsResponse(
        items=[
            ExtensionItem(
                id=info.id,
                title=info.title,
                installed=info.installed,
                enabled=info.enabled,
                state=info.state,
                version=info.version,
                capabilities=list(info.capabilities),
                message=info.message,
            )
            for info in container.extensions.info()
        ]
    )
