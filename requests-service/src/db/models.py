"""Модель раздела «Заявки».

Заявка — обращение студента или сотрудника к должностным лицам института:
опубликовать новость, позже — другие виды. Общее у всех видов — номер, автор,
статус, ответ и история; поля, свои у каждого вида, лежат в `payload` и
проверяются модулем вида (`src/request_types`).

Сервис владеет схемой `requests` и не читает чужие таблицы: профили живут в
users-service, файлы — в files-service. Ссылки наружу «мягкие»: идентификатор
без внешнего ключа и рядом снимок строкой (ФИО на момент действия).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SCHEMA = "requests"


# BigInteger не существует как автоинкремент в SQLite, а тесты гоняются на ней.
BigId = BigInteger().with_variant(Integer, "sqlite")
JsonDoc = JSON().with_variant(JSONB(), "postgresql")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# Статусы
#
# Минимальный набор из постановки. «Выполнено» и «Отменено» — решение по
# заявке: о них, как и о взятии в работу, автору приходит уведомление.
# --------------------------------------------------------------------------

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_DONE = "done"
STATUS_CANCELLED = "cancelled"
STATUSES: tuple[str, ...] = (
    STATUS_PENDING,
    STATUS_IN_PROGRESS,
    STATUS_DONE,
    STATUS_CANCELLED,
)
STATUS_TITLES: dict[str, str] = {
    STATUS_PENDING: "В ожидании",
    STATUS_IN_PROGRESS: "В работе",
    STATUS_DONE: "Выполнено",
    STATUS_CANCELLED: "Отменено",
}
CLOSED_STATUSES: frozenset[str] = frozenset({STATUS_DONE, STATUS_CANCELLED})

# Кто подал: в списке рассматривающего это отдельный фильтр. Снимок на момент
# подачи — студент, ставший сотрудником, не переписывает старые заявки.
AUTHOR_STUDENT = "student"
AUTHOR_EMPLOYEE = "employee"
AUTHOR_KINDS: tuple[str, ...] = (AUTHOR_STUDENT, AUTHOR_EMPLOYEE)
AUTHOR_KIND_TITLES: dict[str, str] = {
    AUTHOR_STUDENT: "Студент",
    AUTHOR_EMPLOYEE: "Сотрудник",
}


class Base(DeclarativeBase):
    pass


class Request(Base):
    __tablename__ = "requests"
    __table_args__ = (
        Index("ix_requests_author_created", "author_profile_id", "created_at"),
        Index("ix_requests_status_created", "status", "created_at"),
        {"schema": SCHEMA},
    )

    # Он же номер заявки для людей: «№ 42».
    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=STATUS_PENDING, server_default=STATUS_PENDING
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    # Поля вида заявки: у новости — текст.
    payload: Mapped[dict[str, Any]] = mapped_column(JsonDoc, nullable=False, default=dict)

    author_profile_id: Mapped[int] = mapped_column(Integer, nullable=False)
    author_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    author_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AUTHOR_EMPLOYEE, server_default=AUTHOR_EMPLOYEE
    )

    # Ответ по заявке. У новости `result_url` — ссылка на опубликованную новость.
    result_url: Mapped[str] = mapped_column(
        String(1000), nullable=False, default="", server_default=""
    )
    resolution_comment: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    # Кто последним менял статус: в списке видно, кто заявкой занимается.
    assignee_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assignee_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    attachments: Mapped[list["RequestAttachment"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="RequestAttachment.id",
    )
    history: Mapped[list["RequestStatusChange"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="RequestStatusChange.id",
    )


class RequestAttachment(Base):
    """Файл заявки. Содержимое — в files-service, здесь id и снимок метаданных."""

    __tablename__ = "request_attachments"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )

    request: Mapped[Request] = relationship(back_populates="attachments")


class RequestStatusChange(Base):
    """История заявки: создание и каждая смена статуса с комментарием."""

    __tablename__ = "request_status_changes"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Пусто у первой записи — заявку только что подали.
    from_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )

    request: Mapped[Request] = relationship(back_populates="history")
