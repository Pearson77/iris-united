import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"

os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "")
os.environ.setdefault("PROACTIVE_PUBLIC_BASE_URL", "https://portal.test")

from src.main import app  # noqa: E402
from tests.fakes import FakeFilesClient, FakeSenderClient, FakeUsersClient  # noqa: E402


def _headers(profile_id: int, login: str, roles: str, permissions: str) -> dict[str, str]:
    return {
        "X-User-Id": str(profile_id),
        "X-User-Name": login,
        "X-User-Roles": roles,
        "X-User-Permissions": permissions,
    }


# Студенты: копят баллы, подают достижения, видят рейтинг и каталог.
STUDENT = _headers(11, "ivanov", "student", "accounts.manage.self,proactive.view.own")
STUDENT_2 = _headers(12, "sidorova", "student", "accounts.manage.self,proactive.view.own")
# Преподаватель: итоги семестра и категории.
TEACHER = _headers(10, "zuev", "teacher", "accounts.manage.self,proactive.reports.view.global")
# Заместитель директора: проверка, выдача и настройки раздела.
DEPUTY = _headers(
    20,
    "deputy",
    "deputy_director",
    "proactive.reports.view.global,proactive.achievements.review.global,"
    "proactive.prizes.issue.global,proactive.manage.global",
)
ADMIN = _headers(1, "admin", "admin", "system.admin")
# Без прав раздела.
OUTSIDER = _headers(30, "petrov", "employee", "accounts.manage.self")

PEOPLE = {
    1: {"full_name": "Администратор Портала"},
    10: {"full_name": "Зуев Иван Петрович"},
    11: {"full_name": "Иванов Пётр Сергеевич", "study_group_id": 5, "study_group_title": "БИСО-01-24"},
    12: {"full_name": "Сидорова Мария Андреевна", "study_group_id": 6, "study_group_title": "БИСО-02-24"},
    13: {"full_name": "Кузнецов Олег Игоревич", "study_group_id": 5, "study_group_title": "БИСО-01-24"},
    20: {"full_name": "Смирнова Анна Олеговна"},
    30: {"full_name": "Петров Олег Ильич"},
}


def _grant_header_permissions(test_client: TestClient, users: FakeUsersClient) -> None:
    """Права раздела берутся из снимка users-service, а не из заголовков шлюза.
    Перед каждым запросом передаём фейку права и роли из заголовков."""
    send = test_client.request

    def split(value: str) -> list[str]:
        return [code.strip() for code in value.split(",") if code.strip()]

    def request(method, url, *args, **kwargs):
        headers = {str(k).lower(): str(v) for k, v in (kwargs.get("headers") or {}).items()}
        if headers.get("x-user-id", "").isdigit():
            profile_id = int(headers["x-user-id"])
            users.granted[profile_id] = split(headers.get("x-user-permissions", ""))
            users.roles[profile_id] = split(headers.get("x-user-roles", ""))
        return send(method, url, *args, **kwargs)

    test_client.request = request


@pytest.fixture
def client():
    TEST_DB_PATH.unlink(missing_ok=True)
    with TestClient(app) as test_client:
        app.state.users_client = FakeUsersClient(PEOPLE)
        app.state.files_client = FakeFilesClient()
        app.state.sender_client = FakeSenderClient()
        _grant_header_permissions(test_client, app.state.users_client)
        yield test_client
    TEST_DB_PATH.unlink(missing_ok=True)


@pytest.fixture
def files(client) -> FakeFilesClient:
    return app.state.files_client


@pytest.fixture
def sender(client) -> FakeSenderClient:
    return app.state.sender_client


@pytest.fixture
def semester(client) -> dict:
    response = client.post(
        "/semesters",
        json={"title": "Осень 2026", "starts_on": "2026-09-01", "ends_on": "2027-01-31"},
        headers=DEPUTY,
    )
    assert response.status_code == 201, response.text
    return response.json()
