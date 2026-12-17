from __future__ import annotations

from fastapi import APIRouter, Depends

from src.api.dependencies import require_roles_view
from src.permissions.catalog import (
    CATEGORIES,
    CATEGORY_TITLES,
    DOMAIN_TITLES,
    DOMAINS,
    catalog_payload,
)

router = APIRouter(
    prefix="/permissions",
    tags=["permissions"],
    dependencies=[Depends(require_roles_view)],
)


@router.get("")
async def list_permissions():
    return {
        "items": catalog_payload(),
        "categories": [
            {"key": key, "title": CATEGORY_TITLES[key]} for key in CATEGORIES
        ],
        "domains": [{"key": key, "title": DOMAIN_TITLES[key]} for key in DOMAINS],
    }
