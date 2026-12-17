"""Модель раздела «Наука»: научные статьи сотрудников.

Сервис владеет схемой `science` и не читает чужие таблицы: профили и
подразделения живут в users-service. Ссылки наружу «мягкие» -- хранится
`profile_id` без внешнего ключа, а рядом снимок ФИО: статья, найденная или
добавленная при одном ФИО, не переписывается задним числом.

Персональных данных здесь нет: ни дат рождения, ни должностей, ни контактов.
Единственное, что сервис хранит о человеке, -- публичные научные
идентификаторы (ORCID, Scopus Author ID и т.п.), без них поиск статей
невозможен.

Происхождение: таблицы перенесены из портала отчётности кафедры
(nug-portal, Go + Ent): `publications`, `publication_authors`,
`sync_inbox_items` -> `found_publications`, научные ID из `professor_profiles`
-> `staff_identifiers`. Отчётная часть (периоды, индексации для форм,
журналы) не переносилась.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SCHEMA = "science"

# BigInteger не существует как автоинкремент в SQLite, а тесты гоняются на ней.
BigId = BigInteger().with_variant(Integer, "sqlite")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime:
    """Приводит момент времени к UTC-aware (SQLite отдаёт naive)."""
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Справочники (закрытые списки, как в портале)
# --------------------------------------------------------------------------

PUBLICATION_TYPES: dict[str, str] = {
    "ARTICLE": "Статья",
    "CONF_PAPER": "Материалы конференции",
    "MONOGRAPH": "Монография",
    "PREPRINT": "Препринт",
    "COLLECTION": "Сборник",
    "ABSTRACT": "Тезисы",
    "OTHER": "Другое",
}

# Базы индексации, которые человек отмечает при ручном добавлении.
INDEXING_DATABASES: dict[str, str] = {
    "VAK": "ВАК",
    "RINC": "РИНЦ",
    "SCOPUS": "Scopus",
    "WOS": "WoS",
    "DOAJ": "DOAJ",
    "ZBMATH": "zbMATH",
    "WHITE_LIST": "Белый список",
}

DATA_SOURCES = ("MANUAL", "OPENALEX", "CROSSREF", "ORCID")

SOURCE_OPENALEX = "OPENALEX"
SOURCE_ORCID = "ORCID"
SOURCE_CROSSREF = "CROSSREF"
SOURCE_CYBERLENINKA = "CYBERLENINKA"
SOURCE_MANUAL = "MANUAL"

FOUND_PENDING = "PENDING"
FOUND_CONFIRMED = "CONFIRMED"
FOUND_REJECTED = "REJECTED"
FOUND_STATUSES = (FOUND_PENDING, FOUND_CONFIRMED, FOUND_REJECTED)

JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"

JOB_OPENALEX = "openalex"
JOB_ORCID = "orcid"          # ORCID одного сотрудника
JOB_ORCID_ALL = "orcid_all"  # ORCID всех сотрудников с идентификатором
JOB_CROSSREF = "crossref"    # дополнение статьи по DOI
JOB_CROSSREF_SEARCH = "crossref_search"
JOB_CYBERLENINKA = "cyberleninka"
JOB_ENRICH = "enrich"
JOB_KINDS = (JOB_OPENALEX, JOB_ORCID, JOB_ORCID_ALL, JOB_CROSSREF, JOB_CROSSREF_SEARCH, JOB_CYBERLENINKA, JOB_ENRICH)


class Base(DeclarativeBase):
    pass


class Publication(Base):
    """Подтверждённая научная статья (бывш. `publications` портала)."""

    __tablename__ = "publications"
    __table_args__ = (
        Index("ix_publications_year_created", "year", "created_at"),
        Index("ix_publications_doi", "doi"),
        Index("ix_publications_openalex", "openalex_id"),
        # Дубли DOI / OpenAlex ID запрещены базой; пустые значения не конфликтуют.
        Index(
            "uq_publications_doi",
            "doi",
            unique=True,
            postgresql_where=text("doi <> ''"),
            sqlite_where=text("doi <> ''"),
        ),
        Index(
            "uq_publications_openalex",
            "openalex_id",
            unique=True,
            postgresql_where=text("openalex_id <> ''"),
            sqlite_where=text("openalex_id <> ''"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    title_en: Mapped[str] = mapped_column(Text, nullable=False, default="")
    publication_type: Mapped[str] = mapped_column(String(20), nullable=False, default="OTHER")
    # Полная строка авторов, как в источнике или как её ввёл человек.
    authors: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    journal: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    volume: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    issue: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    pages_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pages_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    publisher: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    doi: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    openalex_id: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    issn: Mapped[str] = mapped_column(String(9), nullable=False, default="")
    isbn: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    full_citation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    annotation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Коды баз индексации (`INDEXING_DATABASES`) и свои названия.
    indexing: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    data_source: Mapped[str] = mapped_column(String(20), nullable=False, default=SOURCE_MANUAL)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Durable confirmation survives clearing the discovery inbox and job history.
    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by_profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )

    authors_links: Mapped[list["PublicationAuthor"]] = relationship(
        back_populates="publication",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="PublicationAuthor.id",
    )


class PublicationAuthor(Base):
    """Сотрудник института среди авторов статьи (бывш. `publication_authors`)."""

    __tablename__ = "publication_authors"
    __table_args__ = (
        UniqueConstraint("publication_id", "profile_id", name="uq_publication_author_profile"),
        Index("ix_publication_authors_profile", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    publication_id: Mapped[int] = mapped_column(
        BigId, ForeignKey(f"{SCHEMA}.publications.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Снимок ФИО на момент привязки.
    full_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)

    publication: Mapped[Publication] = relationship(back_populates="authors_links")


class FoundPublication(Base):
    """Статья, найденная поиском и ждущая подтверждения автором.

    Бывш. `sync_inbox_items`. Отличие от портала: находка заводится на каждого
    сопоставленного сотрудника отдельно, и каждый подтверждает только своё
    авторство. В «Все статьи» работа попадает с первым подтверждением.
    """

    __tablename__ = "found_publications"
    __table_args__ = (
        Index("ix_found_status_created", "status", "created_at"),
        Index("ix_found_profile_status", "profile_id", "status"),
        Index("ix_found_doi", "doi"),
        Index("ix_found_openalex", "openalex_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    # Сотрудник, с которым сопоставлен автор работы.
    profile_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    full_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[str] = mapped_column(Text, nullable=False, default="")
    doi: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    openalex_id: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    match_method: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=FOUND_PENDING)
    publication_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey(f"{SCHEMA}.publications.id", ondelete="SET NULL"), nullable=True
    )
    decided_by_profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


class StaffIdentifiers(Base):
    """Публичные научные идентификаторы сотрудника (из `professor_profiles`)."""

    __tablename__ = "staff_identifiers"
    __table_args__ = ({"schema": SCHEMA},)

    profile_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    orcid: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    scopus_author_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    elibrary_author_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    wos_researcher_id: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    spin_code: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    rinc_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    google_scholar_id: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    zbmath_id: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    arxiv_id: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    researchgate_id: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


IDENTIFIER_FIELDS: tuple[str, ...] = (
    "orcid",
    "scopus_author_id",
    "elibrary_author_id",
    "wos_researcher_id",
    "spin_code",
    "rinc_id",
    "google_scholar_id",
    "zbmath_id",
    "arxiv_id",
    "researchgate_id",
)


class SearchJob(Base):
    """Задание воркеру поиска статей (вместо очереди Asynq портала)."""

    __tablename__ = "search_jobs"
    __table_args__ = (
        Index("ix_search_jobs_status_created", "status", "created_at"),
        Index("ix_search_jobs_kind_created", "kind", "created_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=JOB_QUEUED)
    requested_by_profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
