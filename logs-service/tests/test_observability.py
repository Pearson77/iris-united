"""Контракт JSON-журнала и request-id для Dozzle."""

from __future__ import annotations

import io
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.observability import (
    JsonLogFormatter,
    current_request_id,
    instrument_app,
    redact,
    setup_logging,
)


def _format(record: logging.LogRecord) -> dict:
    formatter = JsonLogFormatter("test-service", "test-instance")
    rendered = formatter.format(record)
    assert "\n" not in rendered
    return json.loads(rendered)


def _record(message: str, **kwargs) -> logging.LogRecord:
    return logging.LogRecord(
        name="test.logger",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=kwargs.pop("exc_info", None),
        **kwargs,
    )


def _access_record(path: str, *, status_code: int = 200) -> logging.LogRecord:
    return logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:12345", "GET", path, "1.1", status_code),
        exc_info=None,
    )


def _client() -> TestClient:
    app = FastAPI()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "request_id": current_request_id()}

    instrument_app(app)
    return TestClient(app)


def test_json_log_has_required_fields() -> None:
    payload = _format(_record("сервис поднялся"))

    assert payload["level"] == "INFO"
    assert payload["service"] == "test-service"
    assert payload["instance"] == "test-instance"
    assert payload["logger"] == "test.logger"
    assert payload["message"] == "сервис поднялся"
    assert payload["timestamp"].endswith("Z")


def test_access_log_has_structured_http_fields() -> None:
    payload = _format(_access_record("/api/items?page=2", status_code=204))

    assert payload["http"] == {
        "client": "127.0.0.1:12345",
        "method": "GET",
        "path": "/api/items?page=2",
        "http_version": "1.1",
        "status_code": 204,
    }


def test_traceback_stays_inside_one_json_record() -> None:
    try:
        raise ValueError("что-то пошло не так")
    except ValueError:
        import sys

        record = _record("обработка упала", exc_info=sys.exc_info())

    payload = _format(record)
    assert "Traceback" in payload["traceback"]
    assert "ValueError: что-то пошло не так" in payload["traceback"]


def test_request_id_is_a_json_field() -> None:
    record = _record("запрос обработан")
    record.request_id = "abc-123"

    assert _format(record)["request_id"] == "abc-123"


@pytest.mark.parametrize(
    "raw",
    [
        "postgresql+asyncpg://priem:sup3rs3cret@postgres:5432/db",
        "redis://:sup3rs3cret@redis:6379/0",
        "token=sup3rs3cret",
        'password: "sup3rs3cret"',
        "Authorization: Bearer sup3rs3cretsup3rs3cret",
        "cookie: session=sup3rs3cret; other=sup3rs3cret",
        "api_key=sup3rs3cret&page=2",
    ],
)
def test_secrets_never_reach_stdout(raw: str) -> None:
    assert "sup3rs3cret" not in redact(raw)


def test_secrets_in_extra_are_redacted() -> None:
    record = _record("вызов внешнего API")
    record.payload = {"user": "ivanov", "password": "sup3rs3cret"}

    rendered = json.dumps(_format(record), ensure_ascii=False)
    assert "sup3rs3cret" not in rendered
    assert "ivanov" in rendered


@pytest.mark.parametrize("path", ["/health", "/verify", "/api/users/health"])
def test_service_access_path_is_lowered_to_debug(path: str) -> None:
    setup_logging("test-service")
    access = logging.getLogger("uvicorn.access")
    record = _access_record(path)

    assert all(item.filter(record) for item in access.filters)
    assert record.levelno == logging.DEBUG
    assert record.levelname == "DEBUG"


def test_regular_access_path_stays_at_info() -> None:
    setup_logging("test-service")
    access = logging.getLogger("uvicorn.access")
    record = _access_record("/api/items")

    assert all(item.filter(record) for item in access.filters)
    assert record.levelno == logging.INFO


def test_service_access_is_hidden_at_info_and_available_at_debug() -> None:
    access = logging.getLogger("uvicorn.access")

    info_stream = io.StringIO()
    info_handler = setup_logging("test-service", level=logging.INFO)
    info_handler.setStream(info_stream)
    access.handle(_access_record("/health"))
    assert info_stream.getvalue() == ""

    debug_stream = io.StringIO()
    debug_handler = setup_logging("test-service", level=logging.DEBUG)
    debug_handler.setStream(debug_stream)
    access.handle(_access_record("/verify"))
    assert json.loads(debug_stream.getvalue())["level"] == "DEBUG"


def test_every_response_carries_request_id() -> None:
    response = _client().get("/health", headers={"x-request-id": "rid-canary"})

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "rid-canary"
    assert response.json()["request_id"] == "rid-canary"


def test_metrics_endpoint_is_absent() -> None:
    assert _client().get("/metrics").status_code == 404
