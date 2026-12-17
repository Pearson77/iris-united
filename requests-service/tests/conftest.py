import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"

os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "")
os.environ.setdefault("REQUESTS_PUBLIC_BASE_URL", "https://portal.test")

from src.main import app  # noqa: E402
from tests.fakes import (  # noqa: E402
    FakeFilesClient,
    FakeProactiveClient,
    FakeSenderClient,
    FakeUsersClient,
)


# Сотрудник кафедры: подаёт заявки, видит только свои.
EMPLOYEE = {
    "X-User-Id": "10",
    "X-User-Name": "zuev",
    "X-User-Roles": "teacher,department_head",
    "X-User-Permissions": "accounts.manage.self,requests.create.own",
}
# Студент.
STUDENT = {
    "X-User-Id": "11",
    "X-User-Name": "ivanov",
    "X-User-Roles": "student",
    "X-User-Permissions": "accounts.manage.self,requests.create.own",
}
# Заместитель директора: рассматривает все заявки.
DEPUTY = {
    "X-User-Id": "20",
    "X-User-Name": "deputy",
    "X-User-Roles": "deputy_director",
    "X-User-Permissions": "requests.create.own,requests.manage.global",
}
# Администратор: всё через system.admin.
ADMIN = {
    "X-User-Id": "1",
    "X-User-Name": "admin",
    "X-User-Roles": "admin",
    "X-User-Permissions": "system.admin",
}
# Студент «Инициативного студента»: может менять баллы на призы.
ACTIVE_STUDENT = {
    "X-User-Id": "12",
    "X-User-Name": "sidorova",
    "X-User-Roles": "student",
    "X-User-Permissions": "accounts.manage.self,requests.create.own,proactive.view.own",
}
# Выдаёт призы: рассматривает только заявки на обмен.
ISSUER = {
    "X-User-Id": "21",
    "X-User-Name": "issuer",
    "X-User-Roles": "employee",
    "X-User-Permissions": "requests.create.own,proactive.prizes.issue.global",
}
# Без прав раздела.
OUTSIDER = {
    "X-User-Id": "30",
    "X-User-Name": "petrov",
    "X-User-Roles": "employee",
    "X-User-Permissions": "accounts.manage.self",
}

NAMES = {
    1: "Администратор Портала",
    10: "Зуев Иван Петрович",
    11: "Иванов Пётр Сергеевич",
    12: "Сидорова Мария Андреевна",
    20: "Смирнова Анна Олеговна",
    21: "Орлова Вера Павловна",
    30: "Петров Олег Ильич",
}


@pytest.fixture
def client():
    TEST_DB_PATH.unlink(missing_ok=True)
    with TestClient(app) as test_client:
        app.state.users_client = FakeUsersClient(NAMES)
        app.state.files_client = FakeFilesClient()
        app.state.sender_client = FakeSenderClient()
        app.state.proactive_client = FakeProactiveClient()
        yield test_client
    TEST_DB_PATH.unlink(missing_ok=True)


@pytest.fixture
def files(client) -> FakeFilesClient:
    return app.state.files_client


@pytest.fixture
def sender(client) -> FakeSenderClient:
    return app.state.sender_client


@pytest.fixture
def proactive(client) -> FakeProactiveClient:
    return app.state.proactive_client
