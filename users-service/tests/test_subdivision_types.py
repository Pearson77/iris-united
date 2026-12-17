import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from src.api.routers.subdivisions import _validate_type
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES


@pytest.mark.parametrize("kind", ["base_department", "laboratory"])
def test_new_types_are_accepted(kind):
    assert _validate_type(kind) is None


def test_base_departments_keep_department_semantics():
    assert "base_department" in SUBDIVISION_DEPARTMENT_TYPES
    assert "laboratory" not in SUBDIVISION_DEPARTMENT_TYPES


def test_migration_classifies_names_and_preserves_parents():
    path = (
        Path(__file__).parents[1]
        / "alembic/versions/20261026_0046_subdivision_types.py"
    )
    spec = importlib.util.spec_from_file_location("subdivision_types", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS users")
        connection.exec_driver_sql(
            "CREATE TABLE users.subdivisions "
            "(id INTEGER, name TEXT, type TEXT, parent_id INTEGER, updated_at DATETIME)"
        )
        names = [
            "Базовая кафедра № 130 - твердотельной электроники",
            "БАЗОВАЯ КАФЕДРА связи",
            "Научно-учебная лаборатория индустриального программирования",
            "Учебная лаборатория",
            "Мегалаборатория новых материалов",
            "Кафедра индустриального программирования",
            "Космоцентр",
        ]
        for i, name in enumerate(names):
            connection.execute(
                sa.text(
                    "INSERT INTO users.subdivisions (id, name, type, parent_id) VALUES (:id, :name, :type, 47)"
                ),
                {
                    "id": i,
                    "name": name,
                    "type": "department" if i in (0, 1, 5) else "unit",
                },
            )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()  # Safe if the classification is replayed.
        rows = connection.exec_driver_sql(
            "SELECT type, parent_id FROM users.subdivisions ORDER BY id"
        ).all()
        assert rows == [
            (kind, 47)
            for kind in [
                "base_department",
                "base_department",
                "laboratory",
                "laboratory",
                "laboratory",
                "department",
                "unit",
            ]
        ]
    engine.dispose()


@pytest.mark.asyncio
async def test_base_department_keeps_event_head_resolution(db_session):
    from src.api.routers.internal import DepartmentPeopleIn, event_department_people
    from src.db.models import EMPLOYEE_ROLE
    from tests.test_directory_access import _person, _seed

    _, department = await _seed(db_session)
    department.type = "base_department"
    head = await _person(
        db_session, "Иванов Иван Иванович", EMPLOYEE_ROLE, department.id
    )
    department.head_profile_id = head.id
    await db_session.commit()
    result = await event_department_people(
        DepartmentPeopleIn(subdivision_ids=[department.id]), db_session
    )
    assert result["items"][0]["head"]["profile_id"] == head.id


@pytest.mark.parametrize("file_id", [None, 123])
def test_subdivision_head_exposes_avatar_presence_without_probing(file_id):
    from src.api.routers.subdivisions import _serialize
    from src.db.models import Profile, Subdivision

    head = Profile(id=10, full_name="Иванов Иван Иванович", avatar_file_id=file_id)
    subdivision = Subdivision(id=1, name="Кафедра", type="department", slug="dept")
    serialized = _serialize(subdivision, head)
    assert serialized["head"]["avatar_url"] == (
        "/api/users/profiles/10/avatar?v=123" if file_id else None
    )
