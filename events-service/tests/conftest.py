import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"

os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "")

from src.main import app  # noqa: E402
from src.services.responsible import clear_miss_cache  # noqa: E402
from tests.fakes import (  # noqa: E402
    FakeAiClient,
    FakeFilesClient,
    FakeLogsClient,
    FakeProactiveClient,
    FakeUsersClient,
)


# Заведующий кафедрой: ведёт свою кафедру, отчётов института не видит.
HEAD = {
    "X-User-Id": "10",
    "X-User-Name": "zuev",
    "X-User-Permissions": "events.view.unit,events.manage.unit",
}
# Заместитель заведующего другой кафедры — для проверки, что чужое не видно.
OTHER_HEAD = {
    "X-User-Id": "11",
    "X-User-Name": "ivanov",
    "X-User-Permissions": "events.view.unit,events.manage.unit",
}
# Дирекция: видит институт целиком, принимает мероприятия, правит план.
DIRECTOR = {
    "X-User-Id": "20",
    "X-User-Name": "director",
    "X-User-Permissions": (
        "events.view.global,events.manage.global,events.plan.manage.global,"
        "events.review.global,events.reports.view.global"
    ),
}
# Учебный отдел: смотрит всё, но ничего не меняет.
OFFICE = {
    "X-User-Id": "21",
    "X-User-Name": "office",
    "X-User-Permissions": "events.view.global,events.reports.view.global",
}
# Преподаватель без прав раздела.
OUTSIDER = {
    "X-User-Id": "30",
    "X-User-Name": "petrov",
    "X-User-Permissions": "accounts.manage.self",
}

# Какие кафедры users-service отдаёт для каждого профиля.
SUBDIVISIONS_BY_PROFILE = {
    10: [1],
    11: [2],
    20: [],
    21: [],
    30: [],
}


def _grant_header_permissions(test_client: TestClient, users: FakeUsersClient) -> None:
    """Права события берутся из снимка users-service, а не из заголовков шлюза.
    Перед каждым запросом передаём фейку права из X-User-Permissions."""
    send = test_client.request

    def request(method, url, *args, **kwargs):
        headers = {str(k).lower(): str(v) for k, v in (kwargs.get("headers") or {}).items()}
        if headers.get("x-user-id", "").isdigit():
            users.granted[int(headers["x-user-id"])] = [
                code.strip() for code in headers.get("x-user-permissions", "").split(",") if code.strip()
            ]
        return send(method, url, *args, **kwargs)

    test_client.request = request


@pytest.fixture
def client():
    TEST_DB_PATH.unlink(missing_ok=True)
    clear_miss_cache()
    with TestClient(app) as test_client:
        app.state.users_client = FakeUsersClient(SUBDIVISIONS_BY_PROFILE)
        app.state.files_client = FakeFilesClient()
        app.state.logs_client = FakeLogsClient()
        app.state.ai_client = FakeAiClient()
        app.state.proactive_client = FakeProactiveClient()
        _grant_header_permissions(test_client, app.state.users_client)
        yield test_client
    TEST_DB_PATH.unlink(missing_ok=True)


@pytest.fixture
def users(client) -> FakeUsersClient:
    return app.state.users_client


@pytest.fixture
def files(client) -> FakeFilesClient:
    return app.state.files_client


@pytest.fixture
def logs(client) -> FakeLogsClient:
    return app.state.logs_client


@pytest.fixture
def ai(client) -> FakeAiClient:
    return app.state.ai_client


@pytest.fixture
def proactive(client) -> FakeProactiveClient:
    return app.state.proactive_client
