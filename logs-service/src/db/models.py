from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "logs"


BigId = BigInteger().with_variant(Integer, "sqlite")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ActionLog(Base):

    __tablename__ = "action_logs"
    __table_args__ = (
        Index("ix_action_logs_created_id", "created_at", "id"),
        Index("ix_action_logs_service_created", "service", "created_at", "id"),
        Index("ix_action_logs_action_created", "action", "created_at", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    service: Mapped[str] = mapped_column(
        String(32), nullable=False, default=""
    )
    actor_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", index=True
    )
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    actor_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", index=True
    )
    action: Mapped[str] = mapped_column(
        String(120), nullable=False, default=""
    )
    entity_type: Mapped[str] = mapped_column(
        String(120), nullable=False, default="", index=True
    )
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )


class WebhookEvent(Base):

    __tablename__ = "webhook_events"
    __table_args__ = (
        Index("ix_webhook_events_received_id", "received_at", "id"),
        Index("ix_webhook_events_service_received", "service", "received_at", "id"),
        Index(
            "ix_webhook_events_type_received", "update_type", "received_at", "id"
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    service: Mapped[str] = mapped_column(
        String(32), nullable=False, default=""
    )
    update_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default=""
    )
    update_key: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", index=True
    )
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_json: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
