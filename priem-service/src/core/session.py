from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from .database import DB, database_kind


def db_backend_kind() -> str:
    """Возвращает тип серверной базы данных."""
    return database_kind()


@contextmanager
def memory_session() -> Iterator[object]:
    """Создаёт сессию встроенного хранилища."""
    yield DB


def get_db_session():
    return None, None, None
