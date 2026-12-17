from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .config import Settings, get_settings
from .observability import instrument_app, setup_logging
from .openapi import OpenAPIAggregator
from .proxy import ProxyService
from .routing import ServiceRoute, build_service_routes, find_service
from .security import AuthenticationFailed, AuthVerifier
from .store import GatewayStore

setup_logging("api-gateway")
logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    service_routes = build_service_routes(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store = GatewayStore(
            settings.redis_url, redis_required=settings.redis_required
        )
        await store.initialize()
        timeout = httpx.Timeout(
            settings.request_timeout_seconds,
            connect=settings.connect_timeout_seconds,
        )
        client = httpx.AsyncClient(
            timeout=timeout,
            transport=http_transport,
            follow_redirects=False,
        )
        verifier = AuthVerifier(client, settings.users_service_url)
        app.state.settings = settings
        app.state.service_routes = service_routes
        app.state.store = store
        app.state.http_client = client
        app.state.verifier = verifier
        app.state.proxy = ProxyService(client, store, verifier, settings)
        app.state.openapi_aggregator = OpenAPIAggregator(
            client,
            store,
            service_routes,
            lambda: _gateway_openapi(app, settings),
            settings.openapi_cache_ttl_seconds,
        )
        logger.info("api-gateway ready: state=%s", store.backend_name)
        try:
            yield
        finally:
            await client.aclose()
            await store.close()

    app = FastAPI(
        title=settings.service_name,
        version=settings.service_version,
        description="BFF и единая публичная точка API ИРИП24.",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    _register_operational_routes(app, settings, service_routes)
    _register_docs_routes(app, settings)
    instrument_app(app)
    _register_proxy_route(app, service_routes)
    return app


def _register_operational_routes(
    app: FastAPI,
    settings: Settings,
    service_routes: tuple[ServiceRoute, ...],
) -> None:
    """Регистрирует корневой редирект и проверки состояния шлюза."""

    @app.exception_handler(AuthenticationFailed)
    async def authentication_failed_handler(
        _request: Request, exc: AuthenticationFailed
    ) -> Response:
        return Response(
            content=exc.body,
            status_code=exc.status_code,
            media_type=exc.content_type,
        )

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/api/docs")

    @app.get("/api/gateway/health", tags=["api-gateway"])
    async def health(request: Request) -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "api-gateway",
            "version": settings.service_version,
            "state_backend": request.app.state.store.backend_name,
        }

    @app.get("/api/gateway/services/health", tags=["api-gateway"])
    async def services_health(request: Request) -> JSONResponse:
        await request.app.state.verifier.verify(request)
        results = await asyncio.gather(
            *(
                _probe_service(request.app.state.http_client, route, settings)
                for route in service_routes
            )
        )
        healthy = all(item["status"] == "ok" for item in results)
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "services": results},
            status_code=200 if healthy else 503,
        )


def _register_docs_routes(app: FastAPI, settings: Settings) -> None:
    """Регистрирует объединённую OpenAPI-схему и страницы документации."""

    # Документация шлюза живёт под /api, а не в корне: публично корневой /docs
    # занят сайтом документации платформы (iris-platform). Префикс задан здесь, а
    # не rewrite'ом на edge, чтобы ссылка на схему внутри страницы совпадала с
    # публичным адресом и Swagger работал одинаково снаружи и на 127.0.0.1:8080.
    @app.get("/api/openapi.json", include_in_schema=False)
    async def combined_openapi(request: Request) -> JSONResponse:
        schema = await request.app.state.openapi_aggregator.aggregate()
        return JSONResponse(schema)

    @app.get("/api/docs", include_in_schema=False)
    async def swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url="/api/openapi.json",
            title=f"{settings.service_name} — Swagger UI",
        )

    @app.get("/api/redoc", include_in_schema=False)
    async def redoc() -> HTMLResponse:
        return get_redoc_html(
            openapi_url="/api/openapi.json",
            title=f"{settings.service_name} — ReDoc",
        )


def _register_proxy_route(
    app: FastAPI, service_routes: tuple[ServiceRoute, ...]
) -> None:
    """Регистрирует catch-all последним, после маршрутов самого шлюза."""

    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        include_in_schema=False,
    )
    async def proxy(path: str, request: Request) -> Response:
        del path
        route = find_service(service_routes, request.url.path)
        raw_path = request.scope.get(
            "raw_path", request.url.path.encode("utf-8")
        ).decode("ascii", errors="backslashreplace")
        if route is None or route.is_blocked(request.url.path, raw_path=raw_path):
            raise HTTPException(status_code=404, detail="Маршрут не найден")
        return await request.app.state.proxy.forward(request, route)


async def _probe_service(
    client: httpx.AsyncClient, route: ServiceRoute, settings: Settings
) -> dict[str, Any]:
    try:
        response = await client.get(
            f"{route.upstream}/health", timeout=settings.health_timeout_seconds
        )
        return {
            "service": route.name,
            "status": "ok" if response.is_success else "error",
            "http_status": response.status_code,
        }
    except httpx.HTTPError as exc:
        return {"service": route.name, "status": "error", "detail": str(exc)}


def _gateway_openapi(app: FastAPI, settings: Settings) -> dict[str, Any]:
    return get_openapi(
        title=settings.service_name,
        version=settings.service_version,
        description=app.description,
        routes=app.routes,
    )


app = create_app()
