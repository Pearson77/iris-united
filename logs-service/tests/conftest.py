import os
from pathlib import Path

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"


os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")

from src.core.database import make_engine  # noqa: E402
from src.db.models import Base  # noqa: E402


@pytest_asyncio.fixture
async def db_session():
    TEST_DB_PATH.unlink(missing_ok=True)
    engine = make_engine(os.environ["DATABASE_URL"])
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()
    TEST_DB_PATH.unlink(missing_ok=True)
