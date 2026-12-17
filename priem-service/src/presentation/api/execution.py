from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from starlette.concurrency import run_in_threadpool

T = TypeVar("T")


async def run_sync(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Выполняет синхронную операцию вне event loop API."""
    return await run_in_threadpool(func, *args, **kwargs)
