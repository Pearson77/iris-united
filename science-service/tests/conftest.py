import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"

os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "")

from src.main import app  # noqa: E402
from tests.fakes import FakeUsersClient  # noqa: E402

# Кафедры: 1 -- ВМ-3, 2 -- соседняя кафедра.
STAFF = [
    {"profile_id": 10, "surname": "Иванов", "first_name": "Иван", "patronymic": "Иванович",
     "full_name": "Иванов Иван Иванович", "subdivision_ids": [1]},
    {"profile_id": 11, "surname": "Петрова", "first_name": "Анна", "patronymic": "Сергеевна",
     "full_name": "Петрова Анна Сергеевна", "subdivision_ids": [1]},
    {"profile_id": 12, "surname": "Кузнецов", "first_name": "Олег", "patronymic": "Павлович",
     "full_name": "Кузнецов Олег Павлович", "subdivision_ids": [2]},
    {"profile_id": 20, "surname": "Смирнов", "first_name": "Пётр", "patronymic": "Андреевич",
     "full_name": "Смирнов Пётр Андреевич", "subdivision_ids": [1]},
    {"profile_id": 30, "surname": "Орлова", "first_name": "Мария", "patronymic": "Олеговна",
     "full_name": "Орлова Мария Олеговна", "subdivision_ids": []},
]
NAMES = {p["profile_id"]: p["full_name"] for p in STAFF}
# Роли и подразделения в снимке users-service: заведующий ВМ-3 видит и
# подтверждает свою кафедру, дирекция -- весь институт.
ACCESS = {
    20: {"roles": ["department_head"], "managed": [1], "confirm": [1]},
    30: {"roles": ["director"]},
}


def headers(profile_id: int, *perms: str) -> dict[str, str]:
    return {
        "X-User-Id": str(profile_id),
        "X-User-Name": f"user{profile_id}",
        "X-User-Permissions": ",".join(perms),
    }


# Преподаватели кафедры ВМ-3 и соседней кафедры: только своё.
TEACHER = headers(10, "accounts.manage.self", "science.publications.manage.own")
TEACHER_2 = headers(11, "accounts.manage.self", "science.publications.manage.own")
OTHER_TEACHER = headers(12, "accounts.manage.self", "science.publications.manage.own")
# Заведующий ВМ-3 (раскрытые права, как их отдаёт шлюз).
HEAD = headers(
    20,
    "science.publications.manage.unit",
    "science.publications.view.unit",
    "science.publications.manage.own",
)
# Дирекция: весь институт.
DIRECTOR = headers(
    30,
    "science.publications.search.global",
    "science.publications.manage.global",
    "science.publications.view.global",
    "science.publications.manage.unit",
    "science.publications.view.unit",
    "science.publications.manage.own",
)
# Студент: раздела нет.
STUDENT = headers(40, "accounts.manage.self", "proactive.view.own")


def _truncate_postgres() -> None:
    """Прогон тестов поверх PostgreSQL (DATABASE_URL=postgresql...): схема -- из
    миграций, между тестами таблицы очищаются."""
    import asyncio

    from sqlalchemy import text

    from src.core.database import Database

    async def go() -> None:
        database = Database(os.environ["DATABASE_URL"])
        async with database.engine.begin() as conn:
            await conn.execute(text(
                "TRUNCATE science.publication_authors, science.found_publications, "
                "science.publications, science.staff_identifiers, science.search_jobs "
                "RESTART IDENTITY CASCADE"
            ))
        await database.dispose()

    asyncio.run(go())


@pytest.fixture
def client():
    TEST_DB_PATH.unlink(missing_ok=True)
    if os.environ["DATABASE_URL"].startswith("postgresql"):
        _truncate_postgres()
    with TestClient(app) as test_client:
        app.state.users_client = FakeUsersClient(STAFF, NAMES, ACCESS)
        yield test_client
    TEST_DB_PATH.unlink(missing_ok=True)


@pytest.fixture
def users(client) -> FakeUsersClient:
    return app.state.users_client


@pytest.fixture
def database(client):
    return app.state.database
