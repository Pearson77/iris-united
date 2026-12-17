from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


SCHEMA = "bot"


VERSION_TABLE = f"alembic_version_{SCHEMA}"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class WebhookConfig(Base):

    __tablename__ = "webhook_configs"
    __table_args__ = {"schema": SCHEMA}

    channel: Mapped[str] = mapped_column(String(20), primary_key=True)
    url: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", server_default=""
    )
    secret: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    update_types: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    last_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="never", server_default="never"
    )
    last_error: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    last_registered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    updated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
