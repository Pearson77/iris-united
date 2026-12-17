from __future__ import annotations

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from config import get_settings
from .api.middlewares import csrf_origin_middleware, security_headers_middleware
from .api.router import api_router
from .lifespan import lifespan


class AppCreator:
    def __init__(self) -> None:
        self._app = FastAPI(
            title="priem-iptip", root_path="/api/priem", lifespan=lifespan
        )

    def register_routers(self) -> "AppCreator":
        self._app.include_router(api_router)
        return self

    def register_cors_middleware(self) -> "AppCreator":
        settings = get_settings()
        self._app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.frontend_origins(),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type"],
        )
        return self

    def register_security_middleware(self) -> "AppCreator":
        self._app.middleware("http")(csrf_origin_middleware)
        self._app.middleware("http")(security_headers_middleware)
        return self

    def get_app(self) -> FastAPI:
        return self._app
