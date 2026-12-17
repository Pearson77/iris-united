from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from src.repositories.role_repository import RoleRepository

logger = logging.getLogger(__name__)

INITIAL_ROLES = [
    "Ответственный секретарь",
    "Технический секретарь",
    "Оператор",
    "Волонтёр",
    "Администратор",
]


def seed_initial_roles(db: Session) -> dict[str, int]:
    repo = RoleRepository(db)
    created = 0
    for name in INITIAL_ROLES:
        role = repo.get_or_create(name)
        if role:
            created += 1
    db.commit()
    logger.info("Seeded %d initial roles", created)
    return {"seeded": created}
