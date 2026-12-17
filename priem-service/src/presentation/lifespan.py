from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from config import get_settings
from infrastructure.cache import NamespaceCache


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings().validate_startup_security()
    cache = NamespaceCache()
    await cache.initialize()
    app.state.namespace_cache = cache
    try:
        yield
    finally:
        await cache.close()
