from __future__ import annotations

from fastapi import APIRouter

from .routes.bot import router as bot_router
from .routes.comparison import router as comparison_router
from .routes.exports import router as exports_router
from .routes.health import router as health_router
from .routes.historical import router as historical_router
from .routes.internal import router as internal_router
from .routes.site_updates import router as site_updates_router
from .routes.sources import router as sources_router
from .routes.stats import router as stats_router
from .routes.sync import router as sync_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(sources_router)
api_router.include_router(stats_router)
api_router.include_router(comparison_router)
api_router.include_router(exports_router)
api_router.include_router(site_updates_router)
api_router.include_router(historical_router)
api_router.include_router(bot_router)
api_router.include_router(sync_router)
api_router.include_router(internal_router)
