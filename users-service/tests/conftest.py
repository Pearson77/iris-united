import os
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.database import make_engine
from src.db.models import Base

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"

os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")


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


@pytest.fixture
def personal_fields_visible(monkeypatch):
    """Снимает на время теста временное сокрытие персональных данных.

    По умолчанию `USERS_HIDE_PERSONAL_FIELDS` включён, и контакты, дата рождения
    и личный номер не отдаются и не принимаются на запись. Тесты, которые
    проверяют саму логику этих полей — маску прав, семантику «стереть/оставить»,
    замену контактов, — должны пережить возврат сокрытия, поэтому не удалены, а
    прогоняются с выключённым флагом.

    Хватает переменной окружения: `USERS_HIDE_PERSONAL_FIELDS` перечислен в
    `_settings_cache_key()`, поэтому `get_settings()` подхватывает её сам, без
    ручного сброса `lru_cache`.
    """
    monkeypatch.setenv("USERS_HIDE_PERSONAL_FIELDS", "false")
