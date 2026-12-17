"""Модель «Инициативного студента».

Студент получает баллы за участие в мероприятиях, за пройденный опрос в боте и
за подтверждённые достижения. Баллы работают двояко и независимо:

* **заработано** за семестр — по этой сумме строится рейтинг и в конце семестра
  определяется категория активности, которую видят преподаватели;
* **доступно** — заработанное минус потраченное на призы. Траты рейтинг не
  уменьшают.

Каждое начисление — строка `point_transactions`; остатков не хранится, они
считаются суммами. Траты — резервы призов (`prize_reservations`) по заявкам из
requests-service. Баллы привязаны к семестру: в новом семестре всё с нуля, а
итоги закрытого лежат снимком в `semester_results`.

Сервис владеет схемой `proactive` и не читает чужие таблицы: профили живут в
users-service, мероприятия — в events-service, файлы — в files-service.
Ссылки наружу «мягкие»: идентификатор без внешнего ключа и снимок рядом.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SCHEMA = "proactive"

# BigInteger не существует как автоинкремент в SQLite, а тесты гоняются на ней.
BigId = BigInteger().with_variant(Integer, "sqlite")
JsonDoc = JSON().with_variant(JSONB(), "postgresql")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# Справочники кодов
# --------------------------------------------------------------------------

SEMESTER_ACTIVE = "active"
SEMESTER_CLOSED = "closed"
SEMESTER_STATUSES: tuple[str, ...] = (SEMESTER_ACTIVE, SEMESTER_CLOSED)
SEMESTER_STATUS_TITLES: dict[str, str] = {
    SEMESTER_ACTIVE: "Идёт",
    SEMESTER_CLOSED: "Закрыт",
}

ACHIEVEMENT_PENDING = "pending"
ACHIEVEMENT_APPROVED = "approved"
ACHIEVEMENT_REJECTED = "rejected"
ACHIEVEMENT_WITHDRAWN = "withdrawn"
ACHIEVEMENT_STATUSES: tuple[str, ...] = (
    ACHIEVEMENT_PENDING,
    ACHIEVEMENT_APPROVED,
    ACHIEVEMENT_REJECTED,
    ACHIEVEMENT_WITHDRAWN,
)
ACHIEVEMENT_STATUS_TITLES: dict[str, str] = {
    ACHIEVEMENT_PENDING: "На проверке",
    ACHIEVEMENT_APPROVED: "Засчитано",
    ACHIEVEMENT_REJECTED: "Отклонено",
    ACHIEVEMENT_WITHDRAWN: "Отозвано",
}

# Откуда пришли баллы. Пара (source, source_ref, profile_id) уникальна: повтор
# автоначисления ничего не удваивает, а пересчёт меняет ту же строку.
SOURCE_EVENT = "event"
SOURCE_SURVEY = "survey"
SOURCE_ACHIEVEMENT = "achievement"
SOURCE_MANUAL = "manual"
SOURCES: tuple[str, ...] = (SOURCE_EVENT, SOURCE_SURVEY, SOURCE_ACHIEVEMENT, SOURCE_MANUAL)
SOURCE_TITLES: dict[str, str] = {
    SOURCE_EVENT: "Мероприятие",
    SOURCE_SURVEY: "Опрос",
    SOURCE_ACHIEVEMENT: "Достижение",
    SOURCE_MANUAL: "Начисление",
}

RESERVATION_HELD = "held"
RESERVATION_COMMITTED = "committed"
RESERVATION_RELEASED = "released"
RESERVATION_STATES: tuple[str, ...] = (
    RESERVATION_HELD,
    RESERVATION_COMMITTED,
    RESERVATION_RELEASED,
)
RESERVATION_STATE_TITLES: dict[str, str] = {
    RESERVATION_HELD: "Зарезервировано",
    RESERVATION_COMMITTED: "Списано",
    RESERVATION_RELEASED: "Возвращено",
}

# Настройки начислений: ключ -> (значение по умолчанию, подпись).
# Баллов за опрос здесь нет: их назначает автор рассылки с опросом, у каждой своё
# число. Строка `survey_points`, оставшаяся в базе от прежней схемы, не читается.
SETTING_EVENT_DEFAULT_POINTS = "event_default_points"
SETTINGS_DEFAULTS: dict[str, tuple[int, str]] = {
    SETTING_EVENT_DEFAULT_POINTS: (5, "Баллов за участие в мероприятии"),
}


class Base(DeclarativeBase):
    pass


class ApprovedProfileAlias(Base):
    """Approved person identity, separate from messenger access or permissions."""
    __tablename__ = "approved_profile_aliases"
    __table_args__ = (
        CheckConstraint("profile_id > 0 AND canonical_profile_id > 0 AND profile_id <> canonical_profile_id", name="ck_proactive_alias_distinct"),
        CheckConstraint("profile_id <= 2147483647 AND canonical_profile_id <= 2147483647", name="ck_proactive_alias_id_range"),
        Index("ix_proactive_alias_canonical", "canonical_profile_id"),
        {"schema": SCHEMA},
    )
    profile_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    canonical_profile_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    approval_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)


class Semester(Base):
    """Период, за который копятся баллы. Идущий семестр — не больше одного."""

    __tablename__ = "semesters"
    __table_args__ = (
        # Второй идущий семестр база не примет, даже если два запроса придут разом.
        Index(
            "uq_semesters_single_active",
            "status",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SEMESTER_ACTIVE, server_default=SEMESTER_ACTIVE
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ActivityLevel(Base):
    """Архив прежних порогов. Не участвует в текущем расчёте категорий."""

    __tablename__ = "activity_levels"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    min_points: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class AchievementCategory(Base):
    """Вид достижения со стандартным числом баллов («Призёр олимпиады» — 20)."""

    __tablename__ = "achievement_categories"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    code: Mapped[str | None] = mapped_column(String(40), nullable=True, unique=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    default_points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class Achievement(Base):
    """Поданное студентом подтверждение участия в активности."""

    __tablename__ = "achievements"
    __table_args__ = (
        Index("ix_achievements_profile_created", "profile_id", "created_at"),
        Index("ix_achievements_status_created", "status", "created_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    semester_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.semesters.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    profile_id: Mapped[int] = mapped_column(Integer, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    # Пусто — «другое»: баллы проверяющий ставит сам.
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.achievement_categories.id", ondelete="SET NULL"), nullable=True
    )
    category_title: Mapped[str] = mapped_column(
        String(200), nullable=False, default="", server_default=""
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    activity_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ACHIEVEMENT_PENDING, server_default=ACHIEVEMENT_PENDING
    )
    base_points: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scoring_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    subtype_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    subtype_title: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    level_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    involvement_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    level_coefficient: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    involvement_coefficient: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    calculated_points: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    awarded_points: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    reviewer_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewer_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    review_comment: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )

    attachments: Mapped[list["AchievementAttachment"]] = relationship(
        back_populates="achievement",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="AchievementAttachment.id",
    )


class AchievementAttachment(Base):
    """Файл-подтверждение. Содержимое — в files-service, здесь id и метаданные."""

    __tablename__ = "achievement_attachments"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    achievement_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.achievements.id", ondelete="CASCADE"), nullable=False, index=True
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

    achievement: Mapped[Achievement] = relationship(back_populates="attachments")


class PointTransaction(Base):
    """Начисление баллов (отрицательное — корректировка)."""

    __tablename__ = "point_transactions"
    __table_args__ = (
        UniqueConstraint(
            "source", "source_ref", "profile_id", name="uq_point_transactions_source"
        ),
        Index("ix_point_transactions_semester_profile", "semester_id", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    semester_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.semesters.id", ondelete="RESTRICT"), nullable=False
    )
    profile_id: Mapped[int] = mapped_column(Integer, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    # Событие-источник: id мероприятия, код опроса, id достижения, у ручного —
    # случайный ключ.
    source_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    points: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    actor_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


class TrackedEvent(Base):
    """Мероприятие из events-service, за которое начислены баллы.

    Появляется, когда events-service присылает участников проведённого
    мероприятия. `points` — свой тариф; пусто — по умолчанию из настроек,
    0 — мероприятие баллов не даёт.
    """

    __tablename__ = "tracked_events"
    __table_args__ = ({"schema": SCHEMA},)

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    held_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    semester_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.semesters.id", ondelete="SET NULL"), nullable=True
    )
    points: Mapped[int | None] = mapped_column(Integer, nullable=True)
    participants_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Последний присланный состав: {profile_id, full_name, study_group_id,
    # study_group_title}. По нему баллы пересчитываются при смене тарифа, даже
    # если при нулевом тарифе строк начислений не было вовсе.
    participants: Mapped[list[dict]] = mapped_column(JsonDoc, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


class EventImportTariff(Base):
    """Immutable zero-tariff import binding, prepared before canonical sync."""
    __tablename__ = "event_import_tariffs"
    __table_args__ = ({"schema": SCHEMA},)
    event_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.tracked_events.event_id", ondelete="RESTRICT"), primary_key=True)
    source_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)


class Prize(Base):
    """Позиция каталога: что можно получить за баллы."""

    __tablename__ = "prizes"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    # Сколько осталось к выдаче; пусто — без ограничения. Резерв уменьшает
    # остаток сразу, отмена возвращает.
    stock: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_file_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    image_content_type: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


class PrizeReservation(Base):
    """Баллы, отложенные или потраченные по заявке на обмен.

    Заявка живёт в requests-service; здесь — её денежная сторона. `held` —
    баллы и приз отложены, пока заявку рассматривают; `committed` — приз выдан,
    баллы списаны; `released` — заявку отменили, всё вернулось.
    """

    __tablename__ = "prize_reservations"
    __table_args__ = (
        Index("ix_prize_reservations_semester_profile", "semester_id", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    request_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    semester_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.semesters.id", ondelete="RESTRICT"), nullable=False
    )
    profile_id: Mapped[int] = mapped_column(Integer, nullable=False)
    prize_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.prizes.id", ondelete="RESTRICT"), nullable=False
    )
    prize_title: Mapped[str] = mapped_column(String(200), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    points: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


class SettingValue(Base):
    """Числовая настройка начислений. Нет строки — действует значение по умолчанию."""

    __tablename__ = "settings"
    __table_args__ = ({"schema": SCHEMA},)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)


class SemesterResult(Base):
    """Итог студента за закрытый семестр: снимок суммы и категории."""

    __tablename__ = "semester_results"
    __table_args__ = (
        UniqueConstraint("semester_id", "profile_id", name="uq_semester_results_profile"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    semester_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.semesters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    profile_id: Mapped[int] = mapped_column(Integer, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    earned: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    spent: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    level_title: Mapped[str] = mapped_column(
        String(120), nullable=False, default="", server_default=""
    )
