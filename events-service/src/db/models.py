"""Модель раздела «Мероприятия института».

Сервис владеет схемой `events` и не читает чужие таблицы: профили, учебные
группы и кафедры живут в users-service, файлы — в files-service. Поэтому все
ссылки наружу «мягкие»: хранится идентификатор без внешнего ключа, а рядом —
снимок значимых полей строкой.

Снимок не дублирование, а фиксация факта: группа студента меняется каждый год,
и отчёт за прошлый учебный год не должен переписываться задним числом при
переводе человека на следующий курс.
"""

from __future__ import annotations

import json

from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import false as sa_false

SCHEMA = "events"


# BigInteger не существует как автоинкремент в SQLite, а тесты гоняются на ней.
BigId = BigInteger().with_variant(Integer, "sqlite")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime:
    """Приводит момент времени к UTC-aware.

    PostgreSQL отдаёт timestamptz с зоной, SQLite (тесты) — без неё, а рядом в
    той же сессии лежат объекты, только что созданные с `now_utc()`. Сравнивать
    их напрямую нельзя: Python падает на «offset-naive and offset-aware». Здесь
    единственное место, где это лечится.
    """
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Справочники
#
# Закрытые списки, а не свободный текст: иначе разрез статистики по
# направленности разваливается на варианты написания одного и того же.
# Коды латиницей, русские подписи живут в интерфейсе — так же, как
# `funding_type` и `education_level` в users-service.
# --------------------------------------------------------------------------

DIRECTION_COMPETITIVE = "competitive"
DIRECTION_EDUCATIONAL = "educational"
DIRECTIONS: tuple[str, ...] = (DIRECTION_COMPETITIVE, DIRECTION_EDUCATIONAL)

DIRECTION_TITLES: dict[str, str] = {
    DIRECTION_COMPETITIVE: "конкурсное",
    DIRECTION_EDUCATIONAL: "обучающее",
}

LEVEL_INTERNATIONAL = "international"
LEVEL_NATIONAL = "national"
LEVEL_REGIONAL = "regional"
LEVEL_UNIVERSITY = "university"
LEVELS: tuple[str, ...] = (
    LEVEL_INTERNATIONAL,
    LEVEL_NATIONAL,
    LEVEL_REGIONAL,
    LEVEL_UNIVERSITY,
)

LEVEL_TITLES: dict[str, str] = {
    LEVEL_INTERNATIONAL: "международный",
    LEVEL_NATIONAL: "всероссийский",
    LEVEL_REGIONAL: "региональный",
    LEVEL_UNIVERSITY: "университетский",
}

# Ранг уровня: чем выше, тем «крупнее» мероприятие. Нужен отчёту «сколько
# мероприятий выше университетского уровня» — сортировкой по строке его не
# получить.
LEVEL_RANK: dict[str, int] = {
    LEVEL_UNIVERSITY: 1,
    LEVEL_REGIONAL: 2,
    LEVEL_NATIONAL: 3,
    LEVEL_INTERNATIONAL: 4,
}


# --------------------------------------------------------------------------
# Жизненный цикл
#
# Вычисляемый, а не проставляемый руками: «проведено» наступает с появлением
# фактической даты, «закрыто» — когда собраны все четыре артефакта. Руками
# ставится только «отменено», и оно перекрывает вычисление.
# --------------------------------------------------------------------------

STATUS_PLANNED = "planned"
STATUS_HELD = "held"
STATUS_CLOSED = "closed"
STATUS_CANCELLED = "cancelled"
STATUSES: tuple[str, ...] = (
    STATUS_PLANNED,
    STATUS_HELD,
    STATUS_CLOSED,
    STATUS_CANCELLED,
)

STATUS_TITLES: dict[str, str] = {
    STATUS_PLANNED: "Запланировано",
    STATUS_HELD: "Проведено",
    STATUS_CLOSED: "Закрыто",
    STATUS_CANCELLED: "Отменено",
}


# Приёмка дирекцией ведётся отдельно от жизненного цикла. Смешивать их в одном
# поле нельзя: статус вычисляется по наличию документов, а решение о приёмке
# принимает человек, и одно не должно затирать другое. Пустая строка — «на
# приёмку ещё не подавалось», то есть мероприятие не закрыто.
REVIEW_NONE = ""
REVIEW_PENDING = "pending"
REVIEW_ACCEPTED = "accepted"
REVIEW_REWORK = "rework"
REVIEW_STATUSES: tuple[str, ...] = (
    REVIEW_NONE,
    REVIEW_PENDING,
    REVIEW_ACCEPTED,
    REVIEW_REWORK,
)

REVIEW_TITLES: dict[str, str] = {
    REVIEW_NONE: "",
    REVIEW_PENDING: "Ждёт приёмки",
    REVIEW_ACCEPTED: "Принято",
    REVIEW_REWORK: "На доработку",
}


# --------------------------------------------------------------------------
# Документы мероприятия
# --------------------------------------------------------------------------

# Распорядительный документ — подписанный и зарегистрированный: скан
# распоряжения или приказа с номером и датой. Проект распоряжения в Word —
# отдельный вид: его грузит кафедра, а представитель института скачивает,
# подписывает и регистрирует. Проект артефактом не считается.
DOC_ORDER = "order"
DOC_ORDER_DRAFT = "order_draft"
DOC_PARTICIPANTS = "participants"
DOC_MEMO = "memo"
DOC_OTHER = "other"
DOC_KINDS: tuple[str, ...] = (
    DOC_ORDER,
    DOC_ORDER_DRAFT,
    DOC_PARTICIPANTS,
    DOC_MEMO,
    DOC_OTHER,
)

DOC_TITLES: dict[str, str] = {
    DOC_ORDER: "Распорядительный документ",
    DOC_ORDER_DRAFT: "Проект распоряжения",
    DOC_PARTICIPANTS: "Список участников",
    DOC_MEMO: "Служебная записка",
    DOC_OTHER: "Прочее",
}

# Вид распорядительного документа. Распоряжение проходит через проект в Word и
# подпись, приказ приходит уже подписанным и зарегистрированным.
ORDER_DIRECTIVE = "directive"
ORDER_DECREE = "decree"
ORDER_TYPES: tuple[str, ...] = (ORDER_DIRECTIVE, ORDER_DECREE)
ORDER_TYPE_TITLES: dict[str, str] = {
    ORDER_DIRECTIVE: "Распоряжение",
    ORDER_DECREE: "Приказ",
}

# Чем закончилось распознавание файла нейросетью. Пусто — не распознавался
# (проект в Word, «прочее», документы до появления распознавания).
RECOGNITION_NONE = ""
RECOGNITION_DONE = "done"
RECOGNITION_FAILED = "failed"

# Этап распорядительного документа в карточке.
ORDER_STAGE_NONE = "none"
ORDER_STAGE_DRAFT = "draft"
ORDER_STAGE_UNCONFIRMED = "unconfirmed"
ORDER_STAGE_DONE = "done"

# Что должно быть на месте, чтобы мероприятие считалось закрытым. Ссылка на
# новость — не документ, она проверяется отдельно полем `news_url`.
REQUIRED_DOC_KINDS: tuple[str, ...] = (DOC_ORDER, DOC_MEMO)


# --------------------------------------------------------------------------
# Матчинг участников с профилями
# --------------------------------------------------------------------------

MATCH_MATCHED = "matched"
MATCH_AMBIGUOUS = "ambiguous"
MATCH_NOT_FOUND = "not_found"
MATCH_MANUAL = "manual"
MATCH_STATUSES: tuple[str, ...] = (
    MATCH_MATCHED,
    MATCH_AMBIGUOUS,
    MATCH_NOT_FOUND,
    MATCH_MANUAL,
)

# Участник сопоставлен с реальным профилем: только такие строки идут в
# `COUNT(DISTINCT profile_id)`.
RESOLVED_MATCH_STATUSES: tuple[str, ...] = (MATCH_MATCHED, MATCH_MANUAL)

SOURCE_IMPORT = "import"
SOURCE_MANUAL = "manual"
# Строка пришла из служебной записки: распознана нейросетью и подтверждена.
SOURCE_MEMO = "memo"


class Base(DeclarativeBase):
    pass


class Event(Base):
    """Мероприятие института: строка плана, обрастающая фактами по ходу года."""

    __tablename__ = "events"
    __table_args__ = (
        # Главный экран заведующего: мероприятия своей кафедры за учебный год.
        Index("ix_events_subdivision_year", "subdivision_id", "academic_year", "id"),
        # Мониторинги дирекции: «проведено, но не закрыто» и «план просрочен».
        Index("ix_events_status_held", "status", "held_on"),
        Index("ix_events_year_status", "academic_year", "status"),
        Index("ix_events_review", "review_status", "academic_year"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)

    # --- плановые поля: столбцы файла плана ---------------------------------
    title: Mapped[str] = mapped_column(String(512), nullable=False)

    # Кафедра-организатор. ID из users-service; имя — снимок на случай, когда
    # кафедра не опозналась при импорте или её потом переименовали.
    subdivision_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    subdivision_name: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )
    subdivision_short_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")

    direction: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )
    level: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )

    # Период проведения дословно, как написали люди: «Сентябрь 2026»,
    # «Март - мая 2027». Разобрать это в даты удаётся не всегда, а терять
    # написанное нельзя — это то, по чему человек узнаёт свою строку плана.
    period_text: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=""
    )
    # Разобранные границы периода. NULL — «разобрать не удалось»: такое
    # мероприятие просто не попадает в мониторинг просроченного плана.
    planned_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_to: Mapped[date | None] = mapped_column(Date, nullable=True)

    target_headcount: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    industrial_partner: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )
    venue: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )

    # Мероприятие по фундаментальной дисциплине. Отметку ставит кафедра в
    # карточке: в файле плана такого столбца нет.
    is_fundamental: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )

    responsible_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    responsible_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    # Учебный год в виде «2026/2027» — главная ось всех отчётов. Считается от
    # 1 сентября (см. `services/academic_year.py`).
    academic_year: Mapped[str] = mapped_column(
        String(9), nullable=False, default="", server_default="", index=True
    )

    # --- фактические поля: появляются по ходу проведения --------------------
    held_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=STATUS_PLANNED, server_default=STATUS_PLANNED
    )
    # Почему отменено. Пустая строка у неотменённых.
    cancel_reason: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )

    news_url: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )

    # Папка мероприятия в NextCloud: путь для WebDAV и ссылка для человека.
    # Заполняются при первом переходе в «проведено».
    cloud_folder_path: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )
    cloud_folder_url: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )

    # --- приёмка дирекцией --------------------------------------------------
    review_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=REVIEW_NONE, server_default=""
    )
    review_comment: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    reviewed_by_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewed_by_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # --- служебное ----------------------------------------------------------
    created_by_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )

    templates_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    subdivisions: Mapped[list["EventSubdivision"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin")

    @property
    def unit_ids(self) -> set[int]:
        return {v for v in [self.subdivision_id, *(row.subdivision_id for row in self.subdivisions)] if v is not None}

    participants: Mapped[list["EventParticipant"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin"
    )
    documents: Mapped[list["EventDocument"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin"
    )

    # ----------------------------------------------------------------------
    @property
    def latest_documents(self) -> dict[str, "EventDocument"]:
        """Последняя загрузка каждого вида.

        Повторная загрузка кладёт новую строку, а прежняя остаётся историей —
        так версионность достаётся бесплатно. В карточке и в проверке полноты
        участвует только последняя.
        """
        latest: dict[str, EventDocument] = {}
        for document in self.documents:
            current = latest.get(document.kind)
            if current is None or document.sort_key >= current.sort_key:
                latest[document.kind] = document
        return latest

    @property
    def memo_coverage_complete(self) -> bool:
        """Signed memo scans cover all co-organizing departments.

        Single-department cleanup and untouched historical events retain their
        previous behavior. Newly uploaded scans require explicit coverage.
        """
        memos = [doc for doc in self.documents if doc.kind == DOC_MEMO]
        if not memos:
            return False
        required = set(self.unit_ids)
        if len(required) <= 1:
            return True
        # Existing completed multi-department events predate per-scan coverage.
        # Preserve their historical state until a new scan explicitly opts the
        # event into this workflow; never infer retroactive missing documents.
        has_new_scan = False
        for memo in memos:
            try:
                value = json.loads(memo.recognition_json or "{}")
                has_new_scan = has_new_scan or (isinstance(value, dict) and value.get("_memo_confirmation_required") is True)
            except (ValueError, TypeError):
                pass
        if not has_new_scan:
            return True
        covered = set()
        for memo in memos:
            try:
                value = json.loads(memo.recognition_json or "{}")
            except (ValueError, TypeError):
                value = {}
            if not isinstance(value, dict):
                continue
            if memo.confirmed_at is None:
                if value.get("_memo_confirmation_required") is True:
                    return False
                continue
            ids = value.get("_memo_subdivision_ids", [])
            if isinstance(ids, list):
                covered.update(i for i in ids if isinstance(i, int) and not isinstance(i, bool))
        return required <= covered

    @property
    def order_stage(self) -> str:
        """Где распорядительный документ: проект, скан без реквизитов, готов."""
        latest = self.latest_documents
        order = latest.get(DOC_ORDER)
        if order is not None:
            return ORDER_STAGE_DONE if order.has_requisites else ORDER_STAGE_UNCONFIRMED
        if DOC_ORDER_DRAFT in latest:
            return ORDER_STAGE_DRAFT
        return ORDER_STAGE_NONE

    @property
    def missing_artifacts(self) -> tuple[str, ...]:
        """Чего не хватает до закрытия: виды документов и `news_url`."""
        latest = self.latest_documents
        present = set(latest)
        # Распорядительный документ на месте, только когда у него
        # подтверждены номер и дата: скан без реквизитов — ещё не документ.
        order = latest.get(DOC_ORDER)
        if order is not None and not order.has_requisites:
            present.discard(DOC_ORDER)
        for memo in self.documents:
            if memo.kind == DOC_MEMO and memo.confirmed_at is None:
                try:
                    requires_confirmation = json.loads(memo.recognition_json or "{}").get("_memo_confirmation_required") is True
                except (ValueError, TypeError, AttributeError):
                    requires_confirmation = False
                if requires_confirmation:
                    present.discard(DOC_MEMO)
        missing = [kind for kind in REQUIRED_DOC_KINDS if kind not in present]
        if DOC_MEMO not in missing and len(set(self.unit_ids)) > 1 and not self.memo_coverage_complete:
            missing.append(DOC_MEMO)
        # Explicit imported actual evidence may replace SZ, never the order,
        # roster or news, and never ordinary legacy memo coverage.
        from src.services.documentary_evidence_application import documentary_coverage_complete
        from src.services.reporting_evidence_confirmation import reporting_coverage_complete
        if DOC_MEMO in missing and (documentary_coverage_complete(self) or reporting_coverage_complete(self)):
            missing.remove(DOC_MEMO)
        # Список участников — не документ, а раздел карточки: он «на месте»,
        # когда в нём есть хотя бы один человек.
        if not self.participants:
            missing.insert(1, DOC_PARTICIPANTS)
        if not self.news_url.strip():
            missing.append("news_url")
        return tuple(missing)

    @property
    def is_complete(self) -> bool:
        return not self.missing_artifacts

    @property
    def unique_participant_ids(self) -> set[int]:
        return {
            participant.profile_id
            for participant in self.participants
            if participant.profile_id is not None
            and participant.match_status in RESOLVED_MATCH_STATUSES
        }


class EventSubdivision(Base):
    __tablename__ = "event_subdivisions"
    __table_args__ = (UniqueConstraint("event_id", "subdivision_id", name="uq_event_subdivision"), {"schema": SCHEMA})
    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.events.id", ondelete="CASCADE"), index=True)
    subdivision_id: Mapped[int] = mapped_column(Integer, index=True)
    education_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    accompanying_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(512), default="", server_default="")
    short_name: Mapped[str] = mapped_column(String(64), default="", server_default="")


class EventParticipant(Base):
    """Участник мероприятия: идентификатор профиля плюс снимок ФИО и группы."""

    __tablename__ = "event_participants"
    __table_args__ = (
        # Один профиль не может числиться на мероприятии дважды. Строки без
        # profile_id под ограничение не попадают: NULL в UNIQUE не конфликтует,
        # и это ровно то поведение, которое нужно — нераспознанных может быть
        # сколько угодно, пока их не разобрали.
        UniqueConstraint("event_id", "profile_id", name="uq_event_participant_profile"),
        Index("ix_event_participants_profile", "profile_id"),
        Index("ix_event_participants_group", "study_group_id"),
        Index("ix_event_participants_match", "event_id", "match_status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.events.id", ondelete="CASCADE"), nullable=False, index=True
    )

    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Снимок строкой: как человек значился в списке в день мероприятия.
    full_name: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )
    study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    match_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MATCH_NOT_FOUND, server_default=MATCH_NOT_FOUND
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SOURCE_IMPORT, server_default=SOURCE_IMPORT
    )
    # Порядковый номер строки в загруженном списке — чтобы показать разбор
    # нераспознанных в том же порядке, в каком человек видит свой файл.
    row_number: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )

    # Presentation override only: signed/source group columns remain immutable.
    group_override_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )

    event: Mapped[Event] = relationship(back_populates="participants")

    @property
    def is_resolved(self) -> bool:
        return self.profile_id is not None and self.match_status in RESOLVED_MATCH_STATUSES


class EventDocument(Base):
    """Документ мероприятия: распоряжение, список участников, служебная записка."""

    __tablename__ = "event_documents"
    __table_args__ = (
        Index("ix_event_documents_kind", "event_id", "kind", "uploaded_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.events.id", ondelete="CASCADE"), nullable=False, index=True
    )

    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DOC_OTHER, server_default=DOC_OTHER
    )

    # Идентификатор в files-service. Внешнего ключа нет и быть не может: у
    # сервисов разные базы.
    file_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Снимок метаданных, чтобы рисовать список документов без похода в
    # files-service на каждую карточку.
    file_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    content_type: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    size_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    # Прямая ссылка на файл в NextCloud — она же попадает в столбец «Ссылка на
    # СЗ» сводной таблицы.
    cloud_url: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )

    # Вид распорядительного документа (`directive` | `decree`). Только у
    # `order` и `order_draft`.
    order_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )

    # Реквизиты распорядительного документа: регистрационный номер и дата.
    # До 0003 здесь жили номер и дата служебной записки — у старых СЗ они
    # остались историей, но больше не показываются.
    doc_number: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    doc_title: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    doc_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Номер и дату подтвердил человек. Нейросеть подставляет их в окно, но в
    # карточку они попадают только после «Сохранить».
    requisites_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )
    confirmed_by_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Что прочитала нейросеть — JSON-текстом, чтобы окно подтверждения можно
    # было открыть ещё раз, не отправляя файл заново.
    recognition_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=RECOGNITION_NONE, server_default=""
    )
    recognition_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )

    uploaded_by_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_by_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )

    event: Mapped[Event] = relationship(back_populates="documents")

    @property
    def has_requisites(self) -> bool:
        return bool(
            self.requisites_confirmed and self.doc_number.strip() and self.doc_date
        )

    @property
    def sort_key(self) -> tuple[datetime, int]:
        """Порядок загрузок: сначала время, при совпадении — идентификатор.

        Секунда вмещает несколько загрузок подряд, и без идентификатора
        «последняя версия» выбиралась бы случайно.
        """
        return as_utc(self.uploaded_at), self.id or 0


class EventIntegrationJob(Base):
    """Durable post-commit cloud synchronization and bot notification outbox."""
    __tablename__ = "integration_jobs"
    __table_args__ = ({"schema": SCHEMA},)
    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)


class PlanImport(Base):
    """Журнал импортов плана: кто, когда, что получилось.

    Нужен не ради истории ради истории: импорт плана — разрушительная операция
    над сотней строк, и когда после него «пропала кафедра», единственный способ
    разобраться — посмотреть, чем закончился прогон.
    """

    __tablename__ = "plan_imports"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)

    academic_year: Mapped[str] = mapped_column(
        String(9), nullable=False, default="", server_default=""
    )
    file_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    # dry-run не пишет мероприятия, но запись о прогоне оставляет: по ней видно,
    # что человек проверял файл перед применением.
    dry_run: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )

    rows_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_created: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_updated: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Нераспознанные строки и причины — JSON-текстом, читать его будет человек.
    issues_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )

    actor_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
