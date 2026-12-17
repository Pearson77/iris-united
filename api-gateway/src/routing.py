from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote

from .config import Settings


@dataclass(frozen=True, slots=True)
class ServiceRoute:
    name: str
    title: str
    prefix: str
    upstream: str
    authenticate: bool = True
    public_paths: frozenset[str] = frozenset()
    cache_ttl_seconds: int = 0

    def matches(self, path: str) -> bool:
        return path == self.prefix or path.startswith(f"{self.prefix}/")

    def upstream_path(self, path: str) -> str:
        suffix = path[len(self.prefix) :]
        return suffix or "/"

    def is_blocked(self, path: str, *, raw_path: str | None = None) -> bool:
        candidate = raw_path or path
        # Decode repeatedly so double-encoded dot segments cannot be normalized by
        # another HTTP hop after the gateway has already approved the request.
        for _ in range(8):
            decoded = unquote(candidate)
            if decoded == candidate:
                break
            candidate = decoded
        else:
            if unquote(candidate) != candidate:
                return True
        if not self.matches(candidate):
            return True
        upstream_path = self.upstream_path(candidate)
        normalized = upstream_path.replace("\\", "/")
        segments = normalized.split("/")
        if (
            any(ord(char) < 32 for char in normalized)
            or "//" in normalized
            or any(segment in {".", ".."} for segment in segments)
        ):
            return True
        return (
            normalized == "/internal"
            or normalized.startswith("/internal/")
            or normalized in {"/docs", "/redoc", "/openapi.json"}
        )

    def requires_auth(self, path: str) -> bool:
        return self.authenticate and self.upstream_path(path) not in self.public_paths


def build_service_routes(settings: Settings) -> tuple[ServiceRoute, ...]:
    cache_ttl = settings.cache_ttl_seconds
    return (
        ServiceRoute(
            name="users",
            title="Пользователи и доступ",
            prefix="/api/users",
            upstream=settings.users_service_url.rstrip("/"),
            # users-service owns login/refresh/logout and validates all protected
            # endpoints itself. The gateway must not make login depend on /verify.
            authenticate=False,
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="priem",
            title="Приёмная кампания",
            prefix="/api/priem",
            upstream=settings.priem_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="sender",
            title="Рассылки",
            prefix="/api/sender",
            upstream=settings.sender_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="bot",
            title="Боты",
            prefix="/api/bot",
            upstream=settings.bot_service_url.rstrip("/"),
            public_paths=frozenset({"/webhook", "/webhook/telegram"}),
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="logs",
            title="Журналы",
            prefix="/api/logs",
            upstream=settings.logs_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="files",
            title="Файлы",
            prefix="/api/files",
            upstream=settings.files_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            # Binary downloads are bypassed by content type. JSON file metadata can
            # still be cached safely per authenticated principal.
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="events",
            title="Мероприятия",
            prefix="/api/events",
            upstream=settings.events_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="requests",
            title="Заявки",
            prefix="/api/requests",
            upstream=settings.requests_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            # Любая запись в разделе сбрасывает кэш маршрута целиком, так что
            # автор увидит новый статус сразу после решения рассматривающего.
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="proactive",
            title="Инициативный студент",
            prefix="/api/proactive",
            upstream=settings.proactive_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            cache_ttl_seconds=cache_ttl,
        ),
        ServiceRoute(
            name="science",
            title="Наука",
            prefix="/api/science",
            upstream=settings.science_service_url.rstrip("/"),
            public_paths=frozenset({"/health"}),
            # Подтверждение найденной статьи сбрасывает кэш маршрута целиком:
            # она сразу уходит из «Найденных» и появляется в «Моих статьях».
            cache_ttl_seconds=cache_ttl,
        ),
    )


def find_service(routes: tuple[ServiceRoute, ...], path: str) -> ServiceRoute | None:
    return next((route for route in routes if route.matches(path)), None)
