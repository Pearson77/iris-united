from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    LargeBinary,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SCHEMA = "sender"


def now_utc() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass




employee_roles = Table(
    "employee_roles",
    Base.metadata,
    Column(
        "employee_id",
        Integer,
        ForeignKey(f"{SCHEMA}.employees.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "role_id",
        Integer,
        ForeignKey(f"{SCHEMA}.roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Index("ix_employee_roles_role_employee", "role_id", "employee_id"),
    schema=SCHEMA,
)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )

    employees: Mapped[list[Employee]] = relationship(
        secondary=employee_roles, back_populates="roles"
    )


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    max_user_id: Mapped[int] = mapped_column(
        Integer, unique=True, nullable=False
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    surname: Mapped[str] = mapped_column(String(255), default="")
    first_name: Mapped[str] = mapped_column(String(255), default="")
    patronymic: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    roles: Mapped[list[Role]] = relationship(
        secondary=employee_roles, back_populates="employees"
    )


# Состояние бота в беседе. `active` -- бот внутри и может писать; `left` -- беседа
# пропала из списка бота при сверке; `removed` -- бота выгнали, о чём пришло событие;
# `not_found` -- MAX отвечает 404 на этот chat_id; `unknown` -- запись заведена руками
# и ещё ни разу не сверялась.
CHAT_BOT_ACTIVE = "active"
CHAT_BOT_LEFT = "left"
CHAT_BOT_REMOVED = "removed"
CHAT_BOT_NOT_FOUND = "not_found"
CHAT_BOT_UNKNOWN = "unknown"

CHAT_SYNC_OK = "ok"
CHAT_SYNC_ERROR = "error"
CHAT_SYNC_PENDING = "pending"


class Conversation(Base):
    """Беседа мессенджера как сущность системы.

    Имя таблицы историческое: на `conversations.id` завязаны план доставки, права
    `chats.*` и фронтенд, поэтому переименование стоило бы дороже, чем приносило.

    Запись не удаляется, когда бота выгоняют из беседы: привязка к учебной группе и
    история рассылок должны пережить временный выход. Об этом говорит `bot_status`, а
    не наличие строки.
    """

    __tablename__ = "conversations"
    __table_args__ = (
        # У группы может быть по одному чату в каждом мессенджере.
        UniqueConstraint(
            "channel",
            "study_group_id",
            name="uq_conversations_channel_study_group",
        ),
        Index("ix_conversations_active_group", "is_active", "study_group_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # `name` -- как беседу назвали у нас, `title` -- как она называется в MAX.
    # Разведены намеренно: переименование беседы в мессенджере не должно стирать
    # понятную подпись, которую администратор дал ей в системе.
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    max_chat_id: Mapped[str] = mapped_column(String(120), unique=True)
    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default="max", server_default="max"
    )

    title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    chat_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default=""
    )
    link: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", server_default=""
    )
    description: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    owner_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    participants_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    bot_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=CHAT_BOT_UNKNOWN,
        server_default=CHAT_BOT_UNKNOWN,
    )
    # Производная от `bot_status`: фильтровать выборку получателей надо в SQL, а
    # перечислять «неактивные» статусы в каждом запросе -- значит забыть про новый.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    last_event_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sync_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=CHAT_SYNC_PENDING,
        server_default=CHAT_SYNC_PENDING,
    )
    sync_error: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )

    # Связь с учебной группой -- по значению: `users.study_groups` живёт в чужой базе,
    # внешнего ключа между сервисами не бывает. Название хранится снимком тем же
    # приёмом, что и `Dialog.study_group_title`.
    study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    created_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    @property
    def display_name(self) -> str:
        """Как беседа называется на экране: локальное имя, иначе название из MAX."""
        return self.name or self.title


class Broadcast(Base):
    __tablename__ = "broadcasts"
    __table_args__ = (
        Index("ix_broadcasts_created_id", "created_at", "id"),
        Index("ix_broadcasts_kind_created", "kind", "created_at", "id"),
        Index("ix_broadcasts_author_created", "created_by_id", "created_at", "id"),
        Index("ix_broadcasts_status_created", "status", "created_at", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # broadcast -- массовая рассылка; dialog -- личное сообщение одному человеку
    # (ровно одна цель типа `person`). Всё остальное у них общее: тот же резолвинг
    # аудитории, план доставки и отправка. Разделены записью, а не эвристикой по
    # аудитории, иначе старая рассылка на одного человека читалась бы как диалог.
    kind: Mapped[str] = mapped_column(
        String(20), default="broadcast", server_default="broadcast"
    )

    status: Mapped[str] = mapped_column(String(40), default="draft")
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    created_by: Mapped[str] = mapped_column(String(255), default="")

    created_by_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    author_subdivision_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    author_subdivision_name: Mapped[str] = mapped_column(String(255), default="")
    dispatch_task_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    dispatch_error: Mapped[str] = mapped_column(Text, default="")
    attachment_type: Mapped[str | None] = mapped_column(
        String(20), nullable=True
    )  # image, file

    attachment_file_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    attachment_object_key: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    attachment_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attachment_content_type: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    attachment_size: Mapped[int | None] = mapped_column(Integer, nullable=True)

    telegram_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    recurrence_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )

    # Учебная группа, у которой есть чат, получает одно сообщение в беседу вместо
    # личных сообщений каждому студенту. Флаг рассылки, а не настройка системы:
    # объявление в чат и личное напоминание -- разные по смыслу отправки.
    send_to_group_chats: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Explicit opt-in: keep selected conversations and additionally deliver to
    # their active students through the existing personal messenger plan.
    group_chat_personal_messages: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Existing rows remain opt-out; only an explicitly authorized new action
    # enables this independent channel.
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    email_actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Опрос за баллы «Инициативного студента»: студент, нажавший любую callback-
    # кнопку рассылки, получает столько баллов (один раз на рассылку). NULL —
    # обычная рассылка, кнопки баллов не приносят.
    survey_points: Mapped[int | None] = mapped_column(Integer, nullable=True)

    targets: Mapped[list[BroadcastTarget]] = relationship(
        back_populates="broadcast",
        cascade="all, delete-orphan",
    )
    subdivision_links: Mapped[list[BroadcastSubdivision]] = relationship(
        back_populates="broadcast",
        cascade="all, delete-orphan",
    )
    buttons: Mapped[list[BroadcastButton]] = relationship(
        back_populates="broadcast",
        cascade="all, delete-orphan",
        order_by="BroadcastButton.sort_order",
    )
    logs: Mapped[list[BroadcastLog]] = relationship(
        back_populates="broadcast",
        cascade="all, delete-orphan",
    )
    delivery_plans: Mapped[list[BroadcastDeliveryPlan]] = relationship(
        back_populates="broadcast",
        cascade="all, delete-orphan",
    )


class EmailDispatch(Base):
    __tablename__ = "email_dispatches"
    __table_args__ = (UniqueConstraint("dispatch_key", name="uq_email_dispatch_key"), {"schema": SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE"), index=True)
    dispatch_key: Mapped[str] = mapped_column(String(120))
    actor_id: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    attachment: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class EmailDelivery(Base):
    __tablename__ = "email_deliveries"
    __table_args__ = (UniqueConstraint("dispatch_id", "recipient_key", name="uq_email_delivery_recipient"), {"schema": SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dispatch_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.email_dispatches.id", ondelete="CASCADE"), index=True)
    recipient_key: Mapped[str] = mapped_column(String(512))
    alias_address: Mapped[str] = mapped_column(String(254), nullable=False, default="", server_default="")
    alias_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    covered_recipients: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recipient_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    address: Mapped[str] = mapped_column(String(254), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    message_id: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Canonical SMTP MIME is retained only until its independent Sent copy is
    # complete. SMTP acceptance never depends on an IMAP acknowledgement.
    smtp_message: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    sent_copy_status: Mapped[str] = mapped_column(String(32), default="pending", server_default="pending", index=True)
    sent_copy_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    sent_copy_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sent_copy_available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, server_default=func.now())
    sent_copy_lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_copied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_copy_folder: Mapped[str] = mapped_column(String(512), default="", server_default="")


class EmailQuotaLock(Base):
    """One database-wide mutex for the shared outgoing account, not per author."""

    __tablename__ = "email_quota_lock"
    __table_args__ = (CheckConstraint("id = 1", name="ck_email_quota_singleton"), {"schema": SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)


class EmailQuotaRecipient(Base):
    """Conservative SMTP reservations survive workers/restarts/cancelled jobs."""

    __tablename__ = "email_quota_recipients"
    __table_args__ = {"schema": SCHEMA}
    quota_date: Mapped[date] = mapped_column(Date, primary_key=True)
    address: Mapped[str] = mapped_column(String(254), primary_key=True)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class BroadcastSubdivision(Base):
    """Связывает рассылку со всеми подразделениями для проверки области доступа."""

    __tablename__ = "broadcast_subdivisions"
    __table_args__ = (
        UniqueConstraint(
            "broadcast_id", "subdivision_id", name="uq_broadcast_subdivision"
        ),
        Index(
            "ix_broadcast_subdivisions_scope", "subdivision_id", "broadcast_id"
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE"),
        nullable=False,
    )
    subdivision_id: Mapped[int] = mapped_column(Integer, nullable=False)

    broadcast: Mapped[Broadcast] = relationship(back_populates="subdivision_links")


class BroadcastTarget(Base):
    __tablename__ = "broadcast_targets"
    __table_args__ = (
        # Обычный получатель — одна строка на профиль (`source_row_number IS
        # NULL`), как и раньше. Режим повторов Excel-импорта в личные сообщения
        # добавляет по строке на КАЖДУЮ строку файла: единицей доставки там
        # становится строка таблицы, а не профиль, поэтому один и тот же
        # `target_id` может повторяться с разными `source_row_number`.
        # Обе половины — частичные уникальные индексы, а не один constraint:
        # NULL в Postgres никогда не равен другому NULL, так что общий индекс
        # по всем четырём столбцам вообще не заметил бы повтор `target_id` с
        # `source_row_number IS NULL` — ровно то, что первый индекс обязан
        # ловить.
        # `sqlite_where` mirrors `postgresql_where` for the same partial index:
        # sqlite (production is Postgres, but tests run on sqlite) supports
        # `WHERE` on a unique index too, and without it here the index would
        # silently become a full unique index in tests and hide the very
        # duplicate-row inserts this schema exists to allow.
        Index(
            "uq_broadcast_target_no_row",
            "broadcast_id",
            "target_type",
            "target_id",
            unique=True,
            postgresql_where=text("source_row_number IS NULL"),
            sqlite_where=text("source_row_number IS NULL"),
        ),
        Index(
            "uq_broadcast_target_with_row",
            "broadcast_id",
            "target_type",
            "target_id",
            "source_row_number",
            unique=True,
            postgresql_where=text("source_row_number IS NOT NULL"),
            sqlite_where=text("source_row_number IS NOT NULL"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE")
    )
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # Значения столбцов импортированной таблицы хранятся рядом с конкретным
    # профилем: так отложенная отправка и пересчёт плана воспроизводимы без XLSX.
    recipient_variables: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    # Номер строки исходного Excel-файла — только у режима повторов личных
    # сообщений (см. `uq_broadcast_target_with_row` выше). У любой другой цели
    # пусто, и тогда действует старое правило «одна строка на профиль».
    source_row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    broadcast: Mapped[Broadcast] = relationship(back_populates="targets")


class BroadcastButton(Base):
    __tablename__ = "broadcast_buttons"
    __table_args__ = (
        Index(
            "ix_broadcast_buttons_broadcast_order",
            "broadcast_id",
            "sort_order",
            "id",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE")
    )
    text: Mapped[str] = mapped_column(String(255), nullable=False)
    # callback — нажатие возвращается в бота (ответ + автоответ);
    # link — мессенджер открывает `url`, боту не приходит ничего, поэтому у такой кнопки
    # пустые payload/notification/reply_text и нажатия не отслеживаются в принципе.
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="callback", server_default="callback"
    )
    payload: Mapped[str] = mapped_column(String(500), nullable=False)
    url: Mapped[str] = mapped_column(
        String(1000), nullable=False, default="", server_default=""
    )
    notification: Mapped[str] = mapped_column(
        Text, default=""
    )  # всплывающее уведомление
    reply_text: Mapped[str] = mapped_column(Text, default="")  # текст авто-ответа
    row: Mapped[int] = mapped_column(Integer, default=0)  # ряд для расположения
    position: Mapped[int] = mapped_column(Integer, default=0)  # позиция в ряду
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    broadcast: Mapped[Broadcast] = relationship(back_populates="buttons")


class BroadcastButtonResponse(Base):
    __tablename__ = "broadcast_button_responses"
    __table_args__ = (
        Index(
            "ix_button_responses_broadcast_created",
            "broadcast_id",
            "created_at",
            "id",
        ),
        Index("uq_button_response_profile", "broadcast_id", "recipient_profile_id", unique=True, postgresql_where=text("recipient_profile_id IS NOT NULL"), sqlite_where=text("recipient_profile_id IS NOT NULL")),
        Index("uq_button_response_legacy_employee", "broadcast_id", "employee_id", unique=True, postgresql_where=text("recipient_profile_id IS NULL AND employee_id IS NOT NULL"), sqlite_where=text("recipient_profile_id IS NULL AND employee_id IS NOT NULL")),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE")
    )
    button_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcast_buttons.id", ondelete="CASCADE"), index=True
    )

    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.employees.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    recipient_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    # ФИО нажавшего на момент нажатия -- такой же снимок, как `recipient_name`
    # у плана доставки. Без него журнал нажатий приходилось собирать заново при
    # каждом открытии: из локальной таблицы `employees` (её у нажавшего может не
    # быть вовсе), из плана доставки (его нет, когда кнопку нажали в беседе, и он
    # пропадает при пересчёте) и, последним, живым запросом в users-service. Любой
    # сбой этой цепочки превращал столбец «Сотрудник» в «Профиль #123».
    # Пустая строка -- «имя не было известно и в момент нажатия».
    recipient_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default="max", server_default="max"
    )
    payload: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )


class BroadcastLog(Base):
    __tablename__ = "broadcast_log"
    __table_args__ = (
        Index(
            "ix_broadcast_log_broadcast_status_sent",
            "broadcast_id",
            "status",
            "sent_at",
            "id",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE")
    )

    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.employees.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    recipient_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    recipient_max_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    recipient_telegram_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    recipient_chat_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Номер строки Excel-режима повторов, если доставка родом из такой строки.
    # Только номер и `recipient_profile_id` — не полный набор плейсхолдеров:
    # журнал не должен превращаться в ещё одну копию персональных данных.
    source_row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default="max", server_default="max", index=True
    )
    target_type: Mapped[str] = mapped_column(String(40), default="")
    # Для персональной доставки здесь дублируется ID адресата в мессенджере.
    # Telegram/MAX IDs не ограничены диапазоном PostgreSQL INTEGER.
    target_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    error: Mapped[str] = mapped_column(Text, default="")

    max_message_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    message_edited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    message_revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    broadcast: Mapped[Broadcast] = relationship(back_populates="logs")


class BroadcastDeliveryPlan(Base):
    __tablename__ = "broadcast_delivery_plan"
    __table_args__ = (
        UniqueConstraint(
            "broadcast_id", "recipient_key", name="uq_delivery_plan_recipient"
        ),
        Index(
            "ix_delivery_plan_broadcast_order",
            "broadcast_id",
            "recipient_type",
            "recipient_name",
            "id",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE")
    )
    recipient_key: Mapped[str] = mapped_column(String(160), nullable=False)
    recipient_type: Mapped[str] = mapped_column(String(40), nullable=False)

    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.employees.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    recipient_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )

    recipient_max_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    recipient_telegram_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Адрес беседы для отправки. `recipient_address` остаётся полем для показа, а
    # адресация не должна зависеть от того, как его когда-нибудь отформатируют.
    recipient_chat_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    recipient_name: Mapped[str] = mapped_column(String(255), default="")
    recipient_address: Mapped[str] = mapped_column(String(120), default="")

    recipient_meta: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    sources: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)
    # Номер строки исходного Excel-файла в режиме повторов личных сообщений:
    # часть `recipient_key` (`profile:{id}:row:{n}`) и заодно то, что попадает в
    # журнал доставки. Пусто у любой другой цели — там план по-прежнему один на
    # профиль/чат.
    source_row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="planned"
    )
    error: Mapped[str] = mapped_column(Text, default="")
    max_message_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    telegram_message_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    planned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    broadcast: Mapped[Broadcast] = relationship(back_populates="delivery_plans")


class BroadcastRecurrence(Base):
    __tablename__ = "broadcast_recurrences"
    __table_args__ = (
        Index(
            "ix_recurrences_due",
            "next_run_at",
            postgresql_where=text("is_active AND next_run_at IS NOT NULL"),
            sqlite_where=text("is_active = 1 AND next_run_at IS NOT NULL"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    broadcast_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE"),
        index=True,
    )
    frequency: Mapped[str] = mapped_column(String(20), nullable=False)
    run_time: Mapped[str] = mapped_column(String(5), nullable=False)
    days_of_week: Mapped[list[int]] = mapped_column(JSON, default=list)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Moscow")
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    email_actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_broadcast_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    created_by: Mapped[str] = mapped_column(String(255), default="")

    created_by_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )

    broadcast: Mapped[Broadcast] = relationship()




# -- диалоги -----------------------------------------------------------------------------
#
# Диалог — проекция переписки конкретного аккаунта MAX/Telegram с ботом: сотрудник
# видит её целиком и пишет от лица бота. Профиль собеседника может меняться, а пара
# «канал + user_id» и история треда остаются неизменными.

DIALOG_DIRECTION_IN = "in"
DIALOG_DIRECTION_OUT = "out"

# personal -- личная переписка; broadcast -- зеркало массовой рассылки;
# auto -- автоответ бота (регистрация, ответ на кнопку); event -- системное
# событие вроде нажатия кнопки.
DIALOG_MESSAGE_PERSONAL = "personal"
DIALOG_MESSAGE_BROADCAST = "broadcast"
DIALOG_MESSAGE_AUTO = "auto"
DIALOG_MESSAGE_EVENT = "event"

DIALOG_COUNTERPART_STUDENT = "student"
DIALOG_COUNTERPART_EMPLOYEE = "employee"
DIALOG_COUNTERPART_UNKNOWN = "unknown"


def dialog_key_for_messenger(channel: str, user_id: int) -> str:
    """Неизменный ключ переписки конкретного аккаунта мессенджера."""
    return f"{channel}:{user_id}"


class Dialog(Base):
    __tablename__ = "dialogs"
    __table_args__ = (
        Index("ix_dialogs_last_message", "last_message_at", "id"),
        Index("ix_dialogs_group_last_message", "study_group_id", "last_message_at"),
        Index(
            "uq_dialogs_max_user_id",
            "max_user_id",
            unique=True,
            postgresql_where=text("max_user_id IS NOT NULL"),
        ),
        Index(
            "uq_dialogs_telegram_user_id",
            "telegram_user_id",
            unique=True,
            postgresql_where=text("telegram_user_id IS NOT NULL"),
        ),
        CheckConstraint(
            "(max_user_id IS NOT NULL AND telegram_user_id IS NULL "
            "AND dialog_key = 'max:' || max_user_id) OR "
            "(max_user_id IS NULL AND telegram_user_id IS NOT NULL "
            "AND dialog_key = 'telegram:' || telegram_user_id)",
            name="ck_dialogs_single_messenger_identity",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Идентичность треда задаёт аккаунт мессенджера, а не профиль: привязанный
    # профиль может измениться или исчезнуть, не разрывая историю MAX/Telegram.
    # Допустимые значения: `max:{uid}` и `telegram:{uid}`.
    dialog_key: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    counterpart_kind: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=DIALOG_COUNTERPART_UNKNOWN,
        server_default=DIALOG_COUNTERPART_UNKNOWN,
    )
    counterpart_name: Mapped[str] = mapped_column(String(255), default="")
    # Старшая роль собеседника: код для логики и готовое название для показа --
    # кастомные роли заводятся в users-service, и словаря по коду здесь нет.
    counterpart_role: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    counterpart_role_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    # Снимок принадлежности собеседника: sender-service не может присоединить
    # таблицы users-service, а фильтровать список надо в SQL до limit/offset.
    study_group_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    study_group_title: Mapped[str] = mapped_column(String(255), default="")
    scope_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Ровно одно из полей заполнено и совпадает с `dialog_key`. Два столбца
    # оставлены вместо абстрактного user_id, чтобы старые запросы и миграции могли
    # безопасно различать каналы без преобразования существующих BIGINT.
    max_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    telegram_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    last_channel: Mapped[str] = mapped_column(String(20), default="", server_default="")

    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_message_preview: Mapped[str] = mapped_column(String(255), default="")
    last_direction: Mapped[str] = mapped_column(String(3), default="", server_default="")

    # Непрочитанное общее на диалог, как в личных сообщениях сообщества: прочитал
    # один сотрудник — прочитано для всех, кто ведёт эту переписку.
    unread_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_read_by_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )

    # Когда человек позвал администратора командой /admin_help. Отметка, а не счётчик:
    # звали один раз или пять — состояние переписки одно, «здесь ждут ответа». Гаснет,
    # когда переписку прочитали или ответили в неё; NULL — никто не звал.
    admin_help_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    subdivision_links: Mapped[list[DialogSubdivision]] = relationship(
        back_populates="dialog", cascade="all, delete-orphan", lazy="selectin"
    )
    messages: Mapped[list[DialogMessage]] = relationship(
        back_populates="dialog", cascade="all, delete-orphan"
    )

    @property
    def subdivision_ids(self) -> list[int]:
        """Возвращает подразделения собеседника из снимка."""
        return [link.subdivision_id for link in self.subdivision_links]


class DialogSubdivision(Base):
    """Снимок подразделений собеседника: сотрудник бывает сразу в нескольких."""

    __tablename__ = "dialog_subdivisions"
    __table_args__ = (
        UniqueConstraint("dialog_id", "subdivision_id", name="uq_dialog_subdivision"),
        Index("ix_dialog_subdivisions_subdivision", "subdivision_id", "dialog_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dialog_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.dialogs.id", ondelete="CASCADE"), nullable=False
    )
    subdivision_id: Mapped[int] = mapped_column(Integer, nullable=False)

    dialog: Mapped[Dialog] = relationship(back_populates="subdivision_links")


class DialogMessage(Base):
    __tablename__ = "dialog_messages"
    __table_args__ = (
        Index("ix_dialog_messages_dialog_created", "dialog_id", "created_at", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dialog_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.dialogs.id", ondelete="CASCADE"), nullable=False
    )
    direction: Mapped[str] = mapped_column(String(3), nullable=False)
    kind: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=DIALOG_MESSAGE_PERSONAL,
        server_default=DIALOG_MESSAGE_PERSONAL,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="max")
    text_body: Mapped[str] = mapped_column("text", Text, default="")
    attachments: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)

    # Сотрудник, отправивший сообщение из веб-интерфейса; у автоответов и
    # входящих пусто.
    author_profile_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    author_name: Mapped[str] = mapped_column(String(255), default="")

    broadcast_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    external_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Ключ идемпотентности: вебхук мессенджера и повторная отправка рассылки
    # приходят по несколько раз, а дублировать ленту нельзя.
    external_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True
    )

    status: Mapped[str] = mapped_column(String(20), default="sent")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )

    dialog: Mapped[Dialog] = relationship(back_populates="messages")




class ActionLog(Base):
    __tablename__ = "action_logs"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, index=True
    )
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    actor_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    action: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    details_json: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)


# -- заявки на регистрацию ---------------------------------------------------------------
#
# Не всех студентов (прежде всего магистров) успевают завести в users-service к запуску
# бота, и поиск по ФИО у них промахивается. Заявка -- способ не оставить человека в
# тупике: он называет себя и свою учебную группу, а профиль заводит администратор.
#
# Живёт заявка здесь, а не в users-service, потому что её создаёт разговор в
# мессенджере, а закрытие требует ответить собеседнику и запустить опрос -- это умеет
# только sender-service. Профиля в момент подачи ещё нет, поэтому все связи по
# значению: `profile_id` появляется вместе с решением, а `study_group_id` хранится
# рядом со снимком названия -- тем же приёмом, что и у диалога.

REGISTRATION_REQUEST_PENDING = "pending"
REGISTRATION_REQUEST_APPROVED = "approved"
REGISTRATION_REQUEST_REJECTED = "rejected"
REGISTRATION_REQUEST_CANCELLED = "cancelled"

REGISTRATION_REQUEST_STATUSES: tuple[str, ...] = (
    REGISTRATION_REQUEST_PENDING,
    REGISTRATION_REQUEST_APPROVED,
    REGISTRATION_REQUEST_REJECTED,
    REGISTRATION_REQUEST_CANCELLED,
)

# Чем закончилось одобрение: завели новый профиль, привязали к уже существующему
# (бот промахнулся из-за опечатки) или человек успел зарегистрироваться сам, пока
# заявка ждала решения.
REGISTRATION_RESOLUTION_CREATED = "created"
REGISTRATION_RESOLUTION_LINKED = "linked"
REGISTRATION_RESOLUTION_ALREADY = "already_linked"


class RegistrationRequest(Base):
    """Просьба завести профиль тому, кого бот не нашёл по ФИО."""

    __tablename__ = "registration_requests"
    __table_args__ = (
        # Одна открытая заявка на аккаунт мессенджера -- гарантия уровня БД, а не
        # ревью: два сообщения подряд создали бы две. Индекс частичный, потому что
        # закрытых заявок у человека может быть сколько угодно: отклонённую подают
        # заново, и запрещать это незачем -- отказать могли из-за опечатки.
        Index(
            "uq_registration_requests_active",
            "channel",
            "messenger_user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
        Index("ix_registration_requests_status_created", "status", "created_at", "id"),
        Index(
            "ix_registration_requests_messenger", "channel", "messenger_user_id", "id"
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default="max", server_default="max"
    )
    messenger_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Как человек подписан в мессенджере. Это не ФИО: снимок нужен администратору,
    # чтобы отличить заявку от однофамильца и вообще увидеть, кто пишет.
    messenger_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    # Что человек ввёл сам. Разбор по словам делается один раз здесь, чтобы
    # администратор правил готовые поля, а не пересобирал их в модалке.
    claimed_full_name: Mapped[str] = mapped_column(String(512), nullable=False)
    surname: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    first_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    patronymic: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    # Сырой ввод группы сохраняется всегда, даже когда справочник её узнал: по нему
    # видно, что человек имел в виду, если сопоставление оказалось неверным.
    group_query: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=REGISTRATION_REQUEST_PENDING,
        server_default=REGISTRATION_REQUEST_PENDING,
    )

    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decided_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_by_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    reject_reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )

    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    resolution: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default=""
    )

    # Что утвердил администратор -- отдельно от того, что назвал человек: расхождение
    # видно в карточке. Личный номер и вид затрат здесь намеренно не хранятся: это
    # кадровые поля users-service (и они попадают под USERS_HIDE_PERSONAL_FIELDS), они
    # уходят в вызов одобрения и в sender не оседают.
    approved_full_name: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )
    approved_study_group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_study_group_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )

    # Дошло ли до человека решение. Профиль к этому моменту уже создан, откатывать
    # нечего, поэтому недоставленное уведомление -- состояние заявки, а не ошибка
    # операции: администратор видит его в списке и отправляет повторно.
    notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    notify_error: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    @property
    def is_pending(self) -> bool:
        """Ждёт ли заявка решения администратора."""
        return self.status == REGISTRATION_REQUEST_PENDING

    @property
    def effective_full_name(self) -> str:
        """ФИО, под которым человека заводят: правка администратора важнее ввода."""
        return self.approved_full_name or self.claimed_full_name

    @property
    def effective_group_title(self) -> str:
        """Название группы для показа: утверждённое, распознанное или сырой ввод."""
        return (
            self.approved_study_group_title
            or self.study_group_title
            or self.group_query
        )


class Entrant(Base):
    """Абитуриент, запустивший бота по QR-коду со стенда приёмной комиссии.

    Профиля в users-service у абитуриента нет и быть не должно: он ещё не студент, и
    заводить его в оргструктуру значило бы смешать поступающих с поступившими. Поэтому
    человек здесь -- это аккаунт мессенджера, а рассылка по абитуриентам адресуется
    этим аккаунтам напрямую, мимо разрешения аудитории в users-service.

    Один человек, запустивший обоих ботов, -- две строки: связать аккаунты MAX и
    Telegram без профиля нечем.
    """

    __tablename__ = "entrants"
    __table_args__ = (
        UniqueConstraint("channel", "messenger_user_id", name="uq_entrants_messenger"),
        Index("ix_entrants_last_started", "last_started_at", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    messenger_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Снимок подписи из мессенджера на момент последнего запуска: ФИО абитуриент
    # не вводит, и другого имени, по которому его узнать, у нас нет.
    messenger_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    first_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    last_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    username: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    # Сколько раз человек открывал бота по QR-коду: повторный скан -- не новый
    # абитуриент, но признак интереса.
    start_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    first_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    last_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )


class CallbackReply(Base):
    """Durable outbox for broadcast button replies, awards and group cleanup."""
    __tablename__ = "callback_replies"
    __table_args__ = (
        UniqueConstraint("channel", "event_key", name="uq_callback_reply_event"),
        Index("ix_callback_reply_due", "status", "available_at"),
        Index("ix_callback_reply_delete", "status", "delete_at"),
        Index("ix_callback_reply_actor", "channel", "user_id", "broadcast_id", "created_at"),
        Index("ix_callback_reply_award", "award_pending", "award_available_at"),
        {"schema": SCHEMA},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(String(20))
    event_key: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    broadcast_id: Mapped[int] = mapped_column(Integer)
    reply_text: Mapped[str] = mapped_column(Text)
    keyboard: Mapped[list | None] = mapped_column(JSON, nullable=True)
    message_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delete_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    survey_points: Mapped[int] = mapped_column(Integer, default=0)
    survey_title: Mapped[str] = mapped_column(String(255), default="")
    award_pending: Mapped[bool] = mapped_column(Boolean, default=False)
    award_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    award_attempts: Mapped[int] = mapped_column(Integer, default=0)
    award_available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class BirthdaySchedule(Base):
    __tablename__ = "birthday_schedule"
    __table_args__ = (CheckConstraint("id = 1", name="ck_birthday_schedule_singleton"), {"schema": SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    first_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_tick_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", server_default="")


class BirthdayMedia(Base):
    __tablename__ = "birthday_media"
    __table_args__ = ({"schema": SCHEMA},)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    token: Mapped[str] = mapped_column(Text, default="", server_default="")
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BirthdayDelivery(Base):
    """Annual MAX group outbox; deliberately has no callback cleanup or awards."""
    __tablename__ = "birthday_deliveries"
    __table_args__ = (
        UniqueConstraint("profile_id", "occurrence_year", "max_chat_id", name="uq_birthday_delivery_occurrence"),
        Index("ix_birthday_delivery_due", "status", "available_at"),
        {"schema": SCHEMA},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(Integer)
    occurrence_year: Mapped[int] = mapped_column(Integer)
    occurrence_date: Mapped[date] = mapped_column(Date)
    study_group_id: Mapped[int] = mapped_column(Integer)
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.conversations.id", ondelete="SET NULL"), nullable=True)
    max_chat_id: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    card_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="")
    status: Mapped[str] = mapped_column(String(32), default="pending", server_default="pending")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    preparation_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    message_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class BirthdayChatSlot(Base):
    """Persistent throttle shared by birthday worker replicas."""
    __tablename__ = "birthday_chat_slots"
    __table_args__ = ({"schema": SCHEMA},)
    max_chat_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    next_send_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
