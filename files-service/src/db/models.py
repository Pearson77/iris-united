from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, Index, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "files"


BigId = BigInteger().with_variant(Integer, "sqlite")


CATEGORY_AVATAR = "avatar"
CATEGORY_BROADCAST = "broadcast"
CATEGORY_EVENT = "event"
# Служебные записки и распоряжения мероприятий. Отдельно от `event`, потому что
# живут в другом месте: в общих папках дирекции на cloud.mirea.ru, откуда
# ссылки уходят в отчётные выгрузки, а остальные документы — в папке мероприятия.
CATEGORY_EVENT_OFFICIAL = "event_official"
# Вложения заявок (фото к новостям и т. п.), папка `request/<номер заявки>`.
CATEGORY_REQUEST = "request"
# Подтверждения достижений «Инициативного студента» и фото призов каталога,
# папки `proactive/achievement-<номер>` и `proactive/prizes`.
CATEGORY_PROACTIVE = "proactive"
CATEGORY_GENERAL = "general"
CATEGORIES: tuple[str, ...] = (
    CATEGORY_AVATAR,
    CATEGORY_BROADCAST,
    CATEGORY_EVENT,
    CATEGORY_EVENT_OFFICIAL,
    CATEGORY_REQUEST,
    CATEGORY_PROACTIVE,
    CATEGORY_GENERAL,
)


# Где физически лежит файл. S3 приватен, и содержимое из него отдаёт сам сервис;
# NextCloud -- корпоративное облако, куда люди ходят глазами через браузер.
BACKEND_S3 = "s3"
BACKEND_NEXTCLOUD = "nextcloud"
BACKENDS: tuple[str, ...] = (BACKEND_S3, BACKEND_NEXTCLOUD)

# Какие категории уезжают в NextCloud вместо S3, задаёт FILES_NEXTCLOUD_CATEGORIES.
# По умолчанию -- никакие: документы мероприятий пока лежат в нашем S3, а
# бэкенд NextCloud остаётся готовым к включению одной переменной.


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class StoredFile(Base):

    __tablename__ = "stored_files"
    __table_args__ = (
        Index("ix_files_owner_created", "owner_profile_id", "created_at", "id"),
        Index(
            "ix_files_owner_category_created",
            "owner_profile_id",
            "category",
            "created_at",
            "id",
        ),
        Index("ix_files_category_created", "category", "created_at", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)

    object_key: Mapped[str] = mapped_column(
        String(512), unique=True, nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(
        String(255), nullable=False, default=""
    )
    content_type: Mapped[str] = mapped_column(
        String(255), nullable=False, default="application/octet-stream"
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    category: Mapped[str] = mapped_column(
        String(32), nullable=False, default=CATEGORY_GENERAL
    )

    # Бэкенд хранения. Существующие строки заведены до появления NextCloud и
    # остаются в S3 -- отсюда значение по умолчанию, а не NULL.
    backend: Mapped[str] = mapped_column(
        String(16), nullable=False, default=BACKEND_S3, server_default=BACKEND_S3
    )
    # Ссылка, по которой файл открывается вне портала. Есть только у NextCloud:
    # приватный S3 публичных ссылок не выдаёт и не должен.
    external_url: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )

    owner_service: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    owner_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )
