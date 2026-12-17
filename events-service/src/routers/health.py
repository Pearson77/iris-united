from __future__ import annotations

from fastapi import APIRouter, Depends

from src.config import Settings, get_settings
from src.services.academic_year import current_academic_year

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(settings: Settings = Depends(get_settings)):
    return {
        "status": "ok",
        "academic_year": current_academic_year(),
        # Соседи не пингуются: health должен отвечать быстро и говорить о себе.
        # Их настроенность — это «адрес задан», а не «сосед жив».
        "users_service": bool(settings.users_service_url),
        "files_service": bool(settings.files_service_url),
    }
