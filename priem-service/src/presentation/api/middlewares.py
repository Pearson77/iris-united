from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.responses import JSONResponse

from config import get_settings

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


CSRF_EXEMPT_PREFIXES = ("/internal/",)


def _origin_base(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip()
    if not text or "://" not in text:
        return None
    parts = text.split("/", 3)
    return (
        (parts[0] + "//" + parts[2]).rstrip("/")
        if len(parts) >= 3
        else text.rstrip("/")
    )


def _netloc(origin_base: str | None) -> str | None:
    if not origin_base or "://" not in origin_base:
        return None
    netloc = origin_base.split("://", 1)[1].strip("/").lower()
    return netloc or None


def _request_host(request: Request) -> str | None:
    host = request.headers.get("host")
    if host:
        return host.strip().strip("/").lower() or None
    return request.url.netloc.strip("/").lower() or None


def _same_origin(request: Request, origin: str) -> bool:

    candidate_host = _netloc(origin)
    request_host = _request_host(request)
    return bool(candidate_host and request_host and candidate_host == request_host)


async def csrf_origin_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Проверяет источник изменяющего HTTP-запроса."""
    if request.method in UNSAFE_METHODS and not request.url.path.startswith(
        CSRF_EXEMPT_PREFIXES
    ):
        candidate = _origin_base(request.headers.get("origin"))
        if candidate is None:
            candidate = _origin_base(request.headers.get("referer"))
            if candidate is None:
                return JSONResponse(
                    status_code=403, content={"detail": "cross-site request blocked"}
                )
        settings = get_settings()
        if not (
            _same_origin(request, candidate) or settings.is_trusted_origin(candidate)
        ):
            return JSONResponse(
                status_code=403, content={"detail": "cross-site request blocked"}
            )
    return await call_next(request)


async def security_headers_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Добавляет защитные заголовки HTTP-ответа."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'",
    )
    return response
