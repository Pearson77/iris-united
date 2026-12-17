from __future__ import annotations

from fastapi import APIRouter, Depends

from src.config import Settings, get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(settings: Settings = Depends(get_settings)):
    return {
        "status": "ok",
        "storage": bool(
            settings.s3_endpoint and settings.s3_access_key and settings.s3_bucket
        ),
    }
