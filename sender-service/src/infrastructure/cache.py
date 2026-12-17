from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import wraps
from typing import Any, Awaitable, Callable

try:
    from fastapi_cache import FastAPICache
except ModuleNotFoundError:

    class _FastAPICacheShim:
        @classmethod
        def init(cls, backend, prefix: str = "", key_builder=None):
            cls.backend = backend
            cls.prefix = prefix
            cls.key_builder = key_builder

        @classmethod
        async def clear(cls, namespace: str = "") -> None:
            return None

    FastAPICache = _FastAPICacheShim

try:
    from fastapi_cache.types import Backend
except ModuleNotFoundError:
    from typing import Callable

    Backend = Any

    def cache(namespace: str = "", expire: int | None = None, **_kwargs):
        """Создаёт декоратор кэширования."""

        def decorator(func):
            """Оборачивает функцию кэшированием."""

            @wraps(func)
            async def wrapper(*args, **kwargs):
                """Выполняет обёрнутую функцию с кэшированием."""
                return await func(*args, **kwargs)

            return wrapper

        return decorator
else:
    try:
        from fastapi_cache.decorator import cache  # type: ignore
    except ModuleNotFoundError:

        def cache(namespace: str = "", expire: int | None = None, **_kwargs):
            """Создаёт декоратор кэширования."""

            def decorator(func):
                """Оборачивает функцию кэшированием."""

                @wraps(func)
                async def wrapper(*args, **kwargs):
                    """Выполняет обёрнутую функцию с кэшированием."""
                    return await func(*args, **kwargs)

                return wrapper

            return decorator


from starlette.requests import Request
from starlette.responses import Response

USERS_NAMESPACE = "users"
EMPLOYEES_NAMESPACE = "employees"
ROLES_NAMESPACE = "roles"
CONVERSATIONS_NAMESPACE = "conversations"
BROADCASTS_NAMESPACE = "broadcasts"
LOGS_NAMESPACE = "logs"
ACTION_LOGS_NAMESPACE = "action_logs"


@dataclass(slots=True)
class CacheHandle:
    backend: Backend
    close: Callable[[], Awaitable[None]] | None = None


def _build_payload(
    request: Request | None, func: Any, namespace: str
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "namespace": namespace,
        "module": func.__module__,
        "name": func.__qualname__,
    }
    if request is not None:
        payload["path"] = request.url.path
        query_items = sorted(request.query_params.multi_items())
        if func.__name__ == "list_results":
            params = dict(request.query_params.multi_items())
            try:
                limit = max(1, int(params.get("limit", 20)))
            except (TypeError, ValueError):
                limit = 20
            page = params.get("page")
            offset = params.get("offset")
            try:
                if page is not None:
                    normalized_page = max(1, int(page))
                    query_items = [
                        (key, value)
                        for key, value in query_items
                        if key not in {"page", "offset"}
                    ]
                    query_items.extend(
                        [
                            ("page", normalized_page),
                            ("offset", (normalized_page - 1) * limit),
                        ]
                    )
                elif offset is not None:
                    normalized_offset = max(0, int(offset))
                    query_items = [
                        (key, value)
                        for key, value in query_items
                        if key not in {"page", "offset"}
                    ]
                    query_items.extend(
                        [
                            ("page", normalized_offset // limit + 1),
                            ("offset", normalized_offset),
                        ]
                    )
            except (TypeError, ValueError):
                pass
        payload["query"] = sorted(query_items)
        payload["admin_session"] = request.cookies.get("admin_session", "")
        payload["admin_secret"] = request.headers.get("x-admin-secret", "")
    return payload


def cache_key_builder(
    func: Any,
    namespace: str = "",
    *,
    request: Request | None = None,
    response: Response | None = None,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> str:
    """Формирует ключ кэша для вызова функции."""
    del response, args, kwargs
    payload = _build_payload(request, func, namespace)
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode(
        "utf-8"
    )
    digest = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
    return f"{namespace}:{digest}"


async def build_cache_handle(redis_url: str) -> CacheHandle:
    try:
        from fastapi_cache.backends.redis import RedisBackend
        from redis.asyncio import from_url as redis_from_url
    except Exception:

        class _InMemoryBackend:
            pass

        return CacheHandle(backend=_InMemoryBackend())

    client = redis_from_url(redis_url, encoding=None, decode_responses=False)
    try:
        await client.ping()
    except Exception:
        await client.aclose()

        class _InMemoryBackend:
            pass

        return CacheHandle(backend=_InMemoryBackend())

    return CacheHandle(backend=RedisBackend(client), close=client.aclose)


async def invalidate_cache_namespaces(*namespaces: str) -> None:
    for namespace in namespaces:
        try:
            await FastAPICache.clear(namespace=namespace)
        except Exception:
            continue
