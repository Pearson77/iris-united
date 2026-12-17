"""Структурированный stdout-журнал и request-id для HTTP-запросов.

Все сервисы пишут однострочный JSON в stdout. Dozzle читает Docker logs
напрямую, поэтому секреты маскируются до записи строки в локальный журнал.
Бизнес-аудит и хуки ботов по-прежнему публикуются отдельно через RabbitMQ.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import uuid
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "JsonLogFormatter",
    "RequestContextMiddleware",
    "current_request_id",
    "instrument_app",
    "redact",
    "redact_value",
    "setup_logging",
]

_REQUEST_ID: ContextVar[str] = ContextVar("iris_request_id", default="")


# --------------------------------------------------------------------------
# Маскирование секретов
# --------------------------------------------------------------------------

# Имена, значение при которых считается секретом в любом контексте.
_SECRET_KEYS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "secret_key",
    "client_secret",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "credential",
    "credentials",
    "authorization",
    "auth",
    "signature",
    "session",
    "dsn",
    "database_url",
    "webhook_url",
)

_KEYS_ALTERNATION = "|".join(sorted(_SECRET_KEYS, key=len, reverse=True))

_MASK = "***"

# `cookie: a=b; c=d` — вырезаем всё до конца строки: разбирать состав куки
# бессмысленно, любой её кусок годится для угона сессии.
_COOKIE_RE = re.compile(
    r"(?i)(\b(?:set-cookie|cookie)\"?\s*[=:]\s*)(?:\"[^\"\n]*\"|'[^'\n]*'|[^\n\r]*)"
)

# `postgresql://user:пароль@host/db`, `redis://:пароль@host` и любой другой DSN.
_URL_CREDENTIALS_RE = re.compile(
    r"(?i)([a-z][a-z0-9+.\-]*://[^:/?#\s]*:)[^@\s/]+(@)"
)

# `token=...`, `"password": "..."`, `Authorization: Bearer ...`.
_ASSIGNMENT_RE = re.compile(
    r"(?i)(?<![\w.-])(" + _KEYS_ALTERNATION + r")(\"?\s*[=:]\s*\"?)"
    r"(?:(?:Bearer|Basic|Token|Digest)\s+)?[^\s,;&\"'}\]]+"
)

# Заголовок без имени поля рядом: `... Bearer eyJhbGciOi...`.
_AUTH_SCHEME_RE = re.compile(
    r"(?i)\b(Bearer|Basic|Token|Digest)\s+[A-Za-z0-9._~+/=\-]{8,}"
)

# Токен бота Telegram: и сам по себе, и внутри URL api.telegram.org.
_BOT_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_\-]{20,}\b")


def redact(text: str) -> str:
    """Вырезает пароли, токены, cookie и DSN из строки."""
    if not text:
        return text
    try:
        text = _COOKIE_RE.sub(r"\1" + _MASK, text)
        text = _URL_CREDENTIALS_RE.sub(r"\1" + _MASK + r"\2", text)
        text = _ASSIGNMENT_RE.sub(r"\1\2" + _MASK, text)
        text = _AUTH_SCHEME_RE.sub(r"\1 " + _MASK, text)
        text = _BOT_TOKEN_RE.sub(_MASK, text)
    except Exception:  # noqa: BLE001 — журнал не должен падать из-за маскирования
        return _MASK
    return text


def _is_secret_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(secret in lowered for secret in _SECRET_KEYS)


def redact_value(value: Any, *, _depth: int = 0) -> Any:
    """Рекурсивно маскирует структуру: секретные ключи целиком, строки — по тексту."""
    if _depth > 6:
        return _MASK
    if isinstance(value, Mapping):
        return {
            key: (
                _MASK
                if _is_secret_key(key)
                else redact_value(item, _depth=_depth + 1)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact_value(item, _depth=_depth + 1) for item in value]
    if isinstance(value, str):
        return redact(value)
    return value


# --------------------------------------------------------------------------
# JSON-журнал в stdout
# --------------------------------------------------------------------------

# Штатные поля LogRecord: всё остальное считаем пользовательским `extra`.
_RESERVED_RECORD_FIELDS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "getMessage",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
        # Uvicorn добавляет уже отформатированную цветную копию сообщения.
        # В JSON она дублирует `message` и может содержать ANSI-коды.
        "color_message",
    }
)

_ACCESS_LOGGERS = frozenset({"uvicorn.access", "gunicorn.access"})


def _access_fields(record: logging.LogRecord) -> dict[str, Any] | None:
    """Возвращает структурированные поля штатной access-записи Uvicorn."""
    if record.name not in _ACCESS_LOGGERS or not isinstance(record.args, tuple):
        return None
    if len(record.args) < 5:
        return None

    client, method, target, version, status_code = record.args[:5]
    try:
        status_code = int(status_code)
    except (TypeError, ValueError):
        pass
    return {
        "client": str(client),
        "method": str(method),
        "path": redact(str(target)),
        "http_version": str(version),
        "status_code": status_code,
    }


def current_request_id() -> str:
    """Идентификатор текущего запроса или пустая строка вне запроса."""
    return _REQUEST_ID.get("")


class JsonLogFormatter(logging.Formatter):
    """Однострочный JSON: `timestamp`, `level`, `service`, `instance`, ...

    Traceback кладётся отдельным полем `traceback`. Переводы строк внутри него
    экранирует сам `json.dumps`, поэтому запись остаётся однострочной и Dozzle
    показывает одно событие вместо набора несвязанных строк.
    """

    def __init__(self, service: str, instance: str) -> None:
        super().__init__()
        self._service = service
        self._instance = instance

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "service": self._service,
            "instance": self._instance,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }

        request_id = getattr(record, "request_id", "") or _REQUEST_ID.get("")
        if request_id:
            payload["request_id"] = str(request_id)[:64]

        access = _access_fields(record)
        if access:
            payload["http"] = access

        if record.levelno >= logging.WARNING:
            payload["source"] = {
                "module": record.module,
                "function": record.funcName,
                "line": record.lineno,
            }

        if record.exc_info:
            payload["traceback"] = redact(self.formatException(record.exc_info))
        elif record.exc_text:
            payload["traceback"] = redact(record.exc_text)
        if record.stack_info:
            payload["stack"] = redact(self.formatStack(record.stack_info))

        extra = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _RESERVED_RECORD_FIELDS
            and key != "request_id"
            and not key.startswith("_")
        }
        if extra:
            payload["extra"] = redact_value(extra)

        try:
            return json.dumps(payload, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001 — лучше усечённая запись, чем потерянная
            return json.dumps(
                {
                    "timestamp": payload["timestamp"],
                    "level": payload["level"],
                    "service": self._service,
                    "instance": self._instance,
                    "logger": record.name,
                    "message": "log record is not serializable",
                },
                ensure_ascii=False,
            )


class _DebugPathFilter(logging.Filter):
    """Понижает служебные access-записи до DEBUG, не теряя их полностью."""

    def __init__(self, paths: Sequence[str]) -> None:
        super().__init__()
        self._paths = tuple(path.rstrip("/") or "/" for path in paths)

    def filter(self, record: logging.LogRecord) -> bool:
        fields = _access_fields(record)
        if not fields:
            return True

        request_path = str(fields["path"]).partition("?")[0].rstrip("/") or "/"
        if any(
            request_path == path or request_path.endswith(path)
            for path in self._paths
        ):
            record.levelno = logging.DEBUG
            record.levelname = logging.getLevelName(logging.DEBUG)
        return True


def setup_logging(
    service: str,
    *,
    instance: str | None = None,
    level: int | str | None = None,
    debug_paths: Sequence[str] = ("/health", "/verify"),
) -> logging.Handler:
    """Переводит stdout на JSON и понижает служебный access до DEBUG.

    Идемпотентна. Снимает только обычные `StreamHandler`, которые ставит
    `logging.basicConfig`, и устанавливает единый JSON-handler stdout.
    """
    instance = instance or os.getenv("LOG_INSTANCE") or service
    if level is None:
        level = os.getenv("LOG_LEVEL", "INFO")
    if isinstance(level, str):
        level = logging.getLevelName(level.upper())
    if not isinstance(level, int):
        level = logging.INFO

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter(service, instance))
    handler.setLevel(level)
    handler.set_name("iris-json-stdout")

    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == "iris-json-stdout" or type(existing) is logging.StreamHandler:
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    # Uvicorn и TaskIQ ставят свои handler'ы с человекочитаемым форматом.
    # Без этого одна запись уходила бы в stdout дважды: JSON и текстом.
    for name in (
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "gunicorn.error",
        "gunicorn.access",
        "taskiq",
        "taskiq.worker",
        "taskiq.receiver",
        "taskiq.scheduler",
    ):
        managed = logging.getLogger(name)
        managed.handlers = []
        managed.propagate = True

    access = logging.getLogger("uvicorn.access")
    for existing_filter in list(access.filters):
        if isinstance(existing_filter, _DebugPathFilter):
            access.removeFilter(existing_filter)
    if debug_paths:
        access.addFilter(_DebugPathFilter(debug_paths))

    return handler

# --------------------------------------------------------------------------
# Request-id HTTP-запросов
# --------------------------------------------------------------------------


class RequestContextMiddleware:
    """Добавляет request-id в контекст логов и заголовок каждого HTTP-ответа."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = self._request_id(scope)
        token = _REQUEST_ID.set(request_id)

        async def send_with_request_id(message: Any) -> None:
            if message.get("type") == "http.response.start":
                headers = message.setdefault("headers", [])
                headers.append((b"x-request-id", request_id.encode("latin-1")))
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            _REQUEST_ID.reset(token)

    @staticmethod
    def _request_id(scope: Any) -> str:
        for name, value in scope.get("headers", ()):
            if name == b"x-request-id":
                candidate = value.decode("latin-1", "replace").strip()[:64]
                if candidate and candidate.isprintable():
                    return candidate
        return uuid.uuid4().hex


def instrument_app(app: Any) -> None:
    """Подключает middleware request-id к FastAPI-приложению."""
    app.add_middleware(RequestContextMiddleware)
