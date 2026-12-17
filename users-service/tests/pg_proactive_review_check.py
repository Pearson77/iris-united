"""Isolated acceptance of the departmental review grants migration."""
import asyncio
import importlib.util
import os
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

URL = "postgresql+asyncpg://iris_test:iris_test@127.0.0.1:55479/iris_test"
assert os.environ.get("DATABASE_URL") == URL, "Use the isolated rubric test database"


def run_migration(connection):
    file = Path(__file__).parents[1] / "alembic/versions/20261025_0044_proactive_review_unit.py"
    spec = importlib.util.spec_from_file_location("proactive_grants", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(connection))
    module.upgrade()


async def check():
    engine = create_async_engine(URL)
    async with engine.begin() as connection:
        for sql in ["CREATE SCHEMA users",
                    "CREATE TABLE users.roles (id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,code varchar UNIQUE)",
                    "CREATE TABLE users.permissions (id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,code varchar UNIQUE,description varchar)",
                    "CREATE TABLE users.role_permissions (role_id integer REFERENCES users.roles(id),permission_id integer REFERENCES users.permissions(id),PRIMARY KEY(role_id,permission_id))",
                    "INSERT INTO users.roles(code) VALUES ('department_head'),('deputy_department_head'),('educational_work_responsible'),('teacher')"]:
            await connection.execute(text(sql))
        await connection.run_sync(run_migration)
        await connection.run_sync(run_migration)
        roles = set((await connection.execute(text("""SELECT r.code FROM users.roles r
            JOIN users.role_permissions rp ON rp.role_id=r.id
            JOIN users.permissions p ON p.id=rp.permission_id
            WHERE p.code='proactive.achievements.review.unit'"""))).scalars())
        assert roles == {"department_head", "deputy_department_head", "educational_work_responsible"}
    await engine.dispose()
    print("PostgreSQL role migration is idempotent and grants only the three departmental roles")


asyncio.run(check())
