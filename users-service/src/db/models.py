from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Float,
    LargeBinary,
    Boolean,
    CheckConstraint,
    Computed,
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
from src.contact_kinds import EMAIL_KIND_SQL

from src.permissions.catalog import (
    ALL_PERMISSION_CODES,
    PERM_SYSTEM_ADMIN,
    PERMISSION_DEFINITIONS,
    closure,
    resolve_permissions,
)
from src.permissions.roles import (
    ACADEMIC_OFFICE_ROLE,
    ACADEMIC_OFFICE_HEAD_ROLE,
    ADMIN_ROLE,
    CURATOR_ROLE,
    DEPARTMENT_HEAD_ROLE,
    DEPUTY_DEPARTMENT_HEAD_ROLE,
    DEPUTY_DIRECTOR_ROLE,
    DIRECTOR_ROLE,
    EMPLOYEE_ROLE,
    TEACHER_ROLE,
    LABORATORY_HEAD_ROLE,
    DEPUTY_LABORATORY_HEAD_ROLE,
    ENGINEER_ROLE,
    LABORATORY_ASSISTANT_ROLE,
    ROLE_DEFAULT_PERMISSIONS,
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
)

__all__ = [
    "ALL_PERMISSION_CODES",
    "PERM_SYSTEM_ADMIN",
    "ACADEMIC_OFFICE_ROLE",
    "ACADEMIC_OFFICE_HEAD_ROLE",
    "ADMIN_ROLE",
    "CURATOR_ROLE",
    "DEPARTMENT_HEAD_ROLE",
    "DEPUTY_DEPARTMENT_HEAD_ROLE",
    "DEPUTY_DIRECTOR_ROLE",
    "DIRECTOR_ROLE",
    "EMPLOYEE_ROLE",
    "TEACHER_ROLE",
    "LABORATORY_HEAD_ROLE",
    "DEPUTY_LABORATORY_HEAD_ROLE",
    "ENGINEER_ROLE",
    "LABORATORY_ASSISTANT_ROLE",
    "STUDENT_CURATOR_ROLE",
    "STUDENT_ROLE",
]

SCHEMA = "users"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------


#


PERMISSIONS: tuple[tuple[str, str], ...] = tuple(
    (d.code, d.description) for d in PERMISSION_DEFINITIONS
)


# Тип отражает логическую структуру института и решает, какие разделы есть у
# подразделения: направления подготовки бывают только у кафедры.
SUBDIVISION_TYPE_ADMINISTRATION = "administration"  # администрация сайта, директорат, учебный отдел
SUBDIVISION_TYPE_DEPARTMENT = "department"  # кафедры и выпускающие кафедры
SUBDIVISION_TYPE_BASE_DEPARTMENT = "base_department"
SUBDIVISION_TYPE_LABORATORY = "laboratory"
SUBDIVISION_TYPE_UNIT = "unit"  # научные центры и прочие подразделения
SUBDIVISION_DEPARTMENT_TYPES = (SUBDIVISION_TYPE_DEPARTMENT, SUBDIVISION_TYPE_BASE_DEPARTMENT)
SUBDIVISION_TYPES: tuple[str, ...] = (
    SUBDIVISION_TYPE_ADMINISTRATION,
    SUBDIVISION_TYPE_DEPARTMENT,
    SUBDIVISION_TYPE_BASE_DEPARTMENT,
    SUBDIVISION_TYPE_LABORATORY,
    SUBDIVISION_TYPE_UNIT,
)
# Порядок показа везде, где подразделения идут списком: сначала администрация,
# потом кафедры, потом остальные; неизвестный тип — в самом конце.
SUBDIVISION_TYPE_RANK: dict[str, int] = {
    code: rank for rank, code in enumerate(SUBDIVISION_TYPES)
}


def subdivision_sort_key(subdivision: "Subdivision") -> tuple[int, str, int]:
    """Ключ сортировки подразделений: тип, затем название, затем id."""
    return (
        SUBDIVISION_TYPE_RANK.get(subdivision.type, len(SUBDIVISION_TYPES)),
        subdivision.name.casefold(),
        subdivision.id,
    )

# --- education levels (уровень образования учебной группы) ---


EDUCATION_LEVEL_BACHELOR = "bachelor"
EDUCATION_LEVEL_MASTER = "master"
EDUCATION_LEVEL_SPECIALIST = "specialist"
EDUCATION_LEVEL_POSTGRADUATE = "postgraduate"
EDUCATION_LEVELS: tuple[str, ...] = (
    EDUCATION_LEVEL_BACHELOR,
    EDUCATION_LEVEL_MASTER,
    EDUCATION_LEVEL_SPECIALIST,
    EDUCATION_LEVEL_POSTGRADUATE,
)

# --- messenger channels (мессенджеры, в которые доставляются рассылки) ---


CHANNEL_MAX = "max"
CHANNEL_TELEGRAM = "telegram"
MESSENGER_CHANNELS: tuple[str, ...] = (CHANNEL_MAX, CHANNEL_TELEGRAM)
PROFILE_CHANNEL_COLUMNS: dict[str, str] = {
    CHANNEL_MAX: "max_user_id",
    CHANNEL_TELEGRAM: "telegram_user_id",
}


def profile_channel_column(channel: str) -> str:
    return PROFILE_CHANNEL_COLUMNS.get(channel, PROFILE_CHANNEL_COLUMNS[CHANNEL_MAX])


CONTACT_TYPE_EMAIL = "email"
CONTACT_TYPE_PHONE = "phone"
CONTACT_TYPE_TELEGRAM = "telegram"
CONTACT_TYPE_VK = "vk"
CONTACT_TYPES: tuple[str, ...] = (
    CONTACT_TYPE_EMAIL,
    CONTACT_TYPE_PHONE,
    CONTACT_TYPE_TELEGRAM,
    CONTACT_TYPE_VK,
)

# --- registration invites (одноразовые ссылки `/start=<токен>`) ---
#
# Состояние ссылки не хранится колонкой: оно однозначно выводится из трёх отметок
# времени, а отдельное поле пришлось бы обновлять по расписанию, чтобы «активная»
# ссылка не переживала свой же `expires_at`.

INVITE_STATUS_ACTIVE = "active"
INVITE_STATUS_USED = "used"
INVITE_STATUS_EXPIRED = "expired"
INVITE_STATUS_REVOKED = "revoked"
INVITE_STATUSES: tuple[str, ...] = (
    INVITE_STATUS_ACTIVE,
    INVITE_STATUS_USED,
    INVITE_STATUS_EXPIRED,
    INVITE_STATUS_REVOKED,
)

# --- funding types (вид затрат обучающегося) ---


FUNDING_TYPE_BUDGET = "budget"  # бюджет
FUNDING_TYPE_CONTRACT = "contract"  # по договору
FUNDING_TYPES: tuple[str, ...] = (FUNDING_TYPE_BUDGET, FUNDING_TYPE_CONTRACT)


ROLES: tuple[tuple[str, str, str, int, tuple[str, ...]], ...] = (
    (
        STUDENT_ROLE,
        "Студент",
        "Обучающийся: взаимодействует только с ботом",
        10,
        ROLE_DEFAULT_PERMISSIONS[STUDENT_ROLE],
    ),
    (
        STUDENT_CURATOR_ROLE,
        "Куратор-студент",
        "Куратор-студент: просмотр своих учебных групп и их состава",
        15,
        ROLE_DEFAULT_PERMISSIONS[STUDENT_CURATOR_ROLE],
    ),
    (
        EMPLOYEE_ROLE,
        "Сотрудник",
        "Доступ к статистике приёмной комиссии и минимальной информации",
        20,
        ROLE_DEFAULT_PERMISSIONS[EMPLOYEE_ROLE],
    ),
    (
        CURATOR_ROLE,
        "Куратор-преподаватель",
        "Куратор-преподаватель: контроль успеваемости и опросы своих групп",
        30,
        ROLE_DEFAULT_PERMISSIONS[CURATOR_ROLE],
    ),
    (
        DEPUTY_DEPARTMENT_HEAD_ROLE,
        "Зам. заведующего кафедрой",
        "Заместитель заведующего кафедрой: управление кураторами и рассылки по кафедре",
        39,
        ROLE_DEFAULT_PERMISSIONS[DEPUTY_DEPARTMENT_HEAD_ROLE],
    ),
    (
        DEPARTMENT_HEAD_ROLE,
        "Заведующий кафедрой",
        "Заведующий кафедрой: управление кураторами и заместителями, рассылки по кафедре",
        40,
        ROLE_DEFAULT_PERMISSIONS[DEPARTMENT_HEAD_ROLE],
    ),
    (
        ACADEMIC_OFFICE_ROLE,
        "Сотрудник УО",
        "Учебный отдел: вся статистика и рассылки по всему институту",
        50,
        ROLE_DEFAULT_PERMISSIONS[ACADEMIC_OFFICE_ROLE],
    ),
    (
        ACADEMIC_OFFICE_HEAD_ROLE,
        "Начальник УО",
        "Начальник учебного отдела: статистика и рассылки по всему институту",
        51,
        ROLE_DEFAULT_PERMISSIONS[ACADEMIC_OFFICE_HEAD_ROLE],
    ),
    (
        DEPUTY_DIRECTOR_ROLE,
        "Заместитель директора",
        "Заместитель директора: управление всеми пользователями и структурой, вся статистика",
        59,
        ROLE_DEFAULT_PERMISSIONS[DEPUTY_DIRECTOR_ROLE],
    ),
    (
        DIRECTOR_ROLE,
        "Директор института",
        "Директор института: управление всеми пользователями, структурой и заместителями, вся статистика",
        60,
        ROLE_DEFAULT_PERMISSIONS[DIRECTOR_ROLE],
    ),
    (
        ADMIN_ROLE,
        "Администратор",
        "Полный доступ ко всем разделам и настройкам",
        70,
        ROLE_DEFAULT_PERMISSIONS[ADMIN_ROLE],
    ),
)


ROLES += tuple(
    (code, name, description, level, ROLE_DEFAULT_PERMISSIONS[code])
    for code, name, description, level in (
        (LABORATORY_ASSISTANT_ROLE, "Лаборант", "Сотрудник лаборатории", 21),
        (ENGINEER_ROLE, "Инженер", "Инженер подразделения", 22),
        (TEACHER_ROLE, "Преподаватель", "Преподаватель института", 25),
        ("educational_work_responsible", "Ответственный за воспитательную работу", "Проверка достижений студентов своей кафедры", 35),
        (DEPUTY_LABORATORY_HEAD_ROLE, "Зам. заведующего лабораторией", "Управление людьми и мероприятиями своей лаборатории", 37),
        (LABORATORY_HEAD_ROLE, "Заведующий лабораторией", "Управление людьми и мероприятиями своей лаборатории", 38),
    )
)

ROLE_DISPLAY_ORDER: dict[str, int] = {
    code: order for code, _name, _desc, order, _perms in ROLES
}
ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    code: perms for code, _n, _d, _o, perms in ROLES
}


PROTECTED_ROLE_CODES: frozenset[str] = frozenset({ADMIN_ROLE})


def expand_permissions(codes: set[str]) -> set[str]:
    return closure(codes)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # Порядок отображения роли; поле не участвует в проверках доступа.
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)

    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    profile_links: Mapped[list["ProfileRole"]] = relationship(
        back_populates="role", cascade="all, delete-orphan"
    )
    permission_links: Mapped[list["RolePermission"]] = relationship(
        back_populates="role", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def permission_codes(self) -> list[str]:
        return [link.permission.code for link in self.permission_links]

    @property
    def grants_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permission_codes


class Permission(Base):
    __tablename__ = "permissions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    role_links: Mapped[list["RolePermission"]] = relationship(
        back_populates="permission", cascade="all, delete-orphan"
    )


class RolePermission(Base):

    __tablename__ = "role_permissions"
    __table_args__ = (
        UniqueConstraint(
            "role_id", "permission_id", name="uq_role_permissions_role_permission"
        ),
        Index("ix_role_permissions_permission_role", "permission_id", "role_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.roles.id", ondelete="CASCADE"), nullable=False
    )
    permission_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.permissions.id", ondelete="CASCADE"), nullable=False
    )

    role: Mapped[Role] = relationship(back_populates="permission_links")
    permission: Mapped[Permission] = relationship(
        back_populates="role_links", lazy="joined"
    )


class Profile(Base):

    __tablename__ = "profiles"
    __table_args__ = (
        Index("ix_profiles_full_name_id", "full_name", "id"),
        Index("ix_profiles_personal_number", "personal_number"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    direct_permissions: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    denied_permissions: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    surname: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    first_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    patronymic: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    full_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")

    # Дата рождения. NULL — «неизвестна»: у сотрудников и у профилей, заведённых
    # ботом по ФИО, её взять неоткуда, и пустой даты, в отличие от пустой строки,
    # не существует.
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    birthday_greetings_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    # Личный номер студента из учебных ведомостей — строка, а не число: в ней
    # бывают ведущие нули и буквы. Хранится варчаром без UNIQUE, потому что у
    # непричастных профилей (сотрудники, кураторы) он пуст; за дубли отвечает
    # импорт (`scripts/import_students.py`), он их показывает и не сливает людей.
    # Индекс — под поиск профиля по номеру при повторных прогонах импорта.
    personal_number: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )

    max_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        unique=True, nullable=True
    )

    telegram_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        unique=True, nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Broadcast-only policy; never controls authentication or service messages.
    broadcast_suppressed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    broadcast_suppression_reason: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    broadcast_education_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    broadcast_enrollments: Mapped[list["BroadcastEnrollment"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", lazy="selectin"
    )

    avatar_file_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # Ссылка на личную папку сотрудника во внешнем облаке (у кураторов — папка с
    # документами по курируемым группам). Хранится строкой, а не в contacts:
    # контакты — это способы связи с человеком, а здесь рабочий ресурс, у которого
    # своя видимость (маска account, см. `api/serialization.py`). Пустая строка —
    # «папки нет»; NULL намеренно не используется, чтобы не двоить пустое значение.
    personal_folder_url: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )

    # Цветовая схема интерфейса: '' — не выбрана, портал берёт значение по
    # умолчанию (фиолетовый бренд ИРИС). Светлая/тёмная тема здесь намеренно не
    # хранится: она остаётся настройкой устройства в localStorage.
    ui_scheme: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )

    # Вид затрат обучающегося: 'budget' (бюджет) или 'contract' (по договору).
    # Пустая строка — «не студент либо вид затрат неизвестен»; коды латиницей,
    # как у `education_level`, русские названия живут в интерфейсе.
    funding_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )

    study_group_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.study_groups.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    account: Mapped["Account | None"] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        uselist=False,
        lazy="selectin",
    )
    role_links: Mapped[list["ProfileRole"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", lazy="selectin"
    )
    subdivision_links: Mapped[list["ProfileSubdivision"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", lazy="selectin"
    )

    study_group: Mapped["StudyGroup | None"] = relationship(
        back_populates="students", lazy="joined", foreign_keys=[study_group_id]
    )
    curator_links: Mapped[list["CuratorGroup"]] = relationship(
        back_populates="curator", cascade="all, delete-orphan", lazy="selectin"
    )
    contact_links: Mapped[list["ProfileContact"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", lazy="selectin"
    )
    messenger_accounts: Mapped[list["MessengerAccount"]] = relationship(
        back_populates="profile", lazy="selectin"
    )
    # Ответы опроса поступивших: грузятся отдельным запросом, а не вместе с профилем --
    # нужны они только на своей вкладке карточки и самому опросу.
    survey_answers: Mapped[list["ProfileSurveyAnswer"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", lazy="raise"
    )

    @property
    def subdivisions(self) -> list["Subdivision"]:
        """Возвращает подразделения профиля: администрация, кафедры, остальные."""
        return sorted(
            (link.subdivision for link in self.subdivision_links),
            key=subdivision_sort_key,
        )

    @property
    def contacts(self) -> list["Contact"]:
        """Возвращает контакты профиля."""
        return [link.contact for link in self.contact_links]

    @property
    def subdivision_ids(self) -> list[int]:
        """Возвращает идентификаторы подразделений."""
        return [link.subdivision_id for link in self.subdivision_links]

    @property
    def roles(self) -> list[Role]:
        """Возвращает роли профиля."""
        return [link.role for link in self.role_links]

    @property
    def role_codes(self) -> list[str]:
        """Возвращает коды ролей профиля."""
        return [link.role.code for link in self.role_links]

    @property
    def highest_role(self) -> str | None:
        roles = self.roles
        if not roles:
            return None
        return max(roles, key=lambda r: r.level).code

    @property
    def highest_role_name(self) -> str | None:
        """Человекочитаемое название старшей роли.

        Нужно там, где на экран попадает роль текущего пользователя (шапка):
        фронтенд знает русские названия только встроенных ролей, а название
        пользовательской роли живёт исключительно в базе.
        """
        roles = self.roles
        if not roles:
            return None
        return max(roles, key=lambda r: r.level).name

    @property
    def curates_groups(self) -> bool:
        """Курирует ли человек хотя бы одну учебную группу.

        Связь `curator_groups` одна на куратора-преподавателя и куратора-студента,
        поэтому флаг верен для обоих. Нужен разделу «Куратору»: одних прав для
        него мало — «своих» групп у роли с областью подразделения нет, и раздел
        показывал бы ей пустой список.
        """
        return bool(self.curator_links)

    def _granted_permission_codes(self) -> set[str]:
        granted: set[str] = set(self.direct_permissions or [])
        for role in self.roles:
            granted.update(role.permission_codes)
        return granted

    @property
    def permission_codes(self) -> list[str]:
        from src.services.access_boundaries import bounded_permissions
        codes = bounded_permissions(self._granted_permission_codes(), self.role_codes, curator=bool(self.curator_links))
        return sorted(resolve_permissions(codes, set(self.denied_permissions or [])))

    def has_permission(self, code: str) -> bool:
        return code in self.permission_codes


class BroadcastEnrollment(Base):
    """Verified educational association used only by broadcast audiences."""
    __tablename__ = "broadcast_enrollments"
    __table_args__ = ({"schema": SCHEMA},)
    profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), primary_key=True)
    study_group_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.study_groups.id", ondelete="CASCADE"), primary_key=True)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    profile: Mapped["Profile"] = relationship(back_populates="broadcast_enrollments")
    study_group: Mapped["StudyGroup"] = relationship(lazy="joined")


class MailingCatalogVersion(Base):
    __tablename__ = "mailing_catalog_versions"
    __table_args__ = ({"schema": SCHEMA},)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    definition: Mapped[dict] = mapped_column(JSON, nullable=False)
    observation: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class MailingCatalogState(Base):
    __tablename__ = "mailing_catalog_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_mailing_catalog_singleton"), {"schema": SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.mailing_catalog_versions.id"), nullable=False)


class MessengerAccount(Base):
    """Публичная идентичность пользователя в конкретном мессенджере."""

    __tablename__ = "messenger_accounts"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('max', 'telegram')",
            name="ck_messenger_accounts_channel",
        ),
        UniqueConstraint("channel", "user_id", name="uq_messenger_accounts_identity"),
        UniqueConstraint(
            "profile_id", "channel", name="uq_messenger_accounts_profile_channel"
        ),
        Index("ix_messenger_accounts_profile_id", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    first_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    last_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    display_name: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )
    username: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc, nullable=False
    )

    profile: Mapped[Profile | None] = relationship(
        back_populates="messenger_accounts", lazy="joined"
    )


class Account(Base):

    __tablename__ = "accounts"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    username: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )
    # Последний заход на сайт: обновляется и при входе по паролю, и при каждом
    # обновлении токенов, то есть отмечает последнюю работу человека в портале, а
    # не только ввод пароля (браузер держит сессию неделями и логин видел бы раз в
    # месяц). Хранится у учётной записи, а не считается по `refresh_sessions`:
    # истёкшие сессии подчищает `session_cleanup`, и после уборки история захода
    # исчезла бы вместе с ними. NULL — не заходил ни разу с момента миграции 0025.
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    profile: Mapped[Profile] = relationship(back_populates="account", lazy="joined")


class ProfileRole(Base):

    __tablename__ = "profile_roles"
    __table_args__ = (
        UniqueConstraint("profile_id", "role_id", name="uq_profile_roles_profile_role"),
        Index("ix_profile_roles_role_profile", "role_id", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), nullable=False
    )
    role_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.roles.id", ondelete="CASCADE"), nullable=False
    )

    profile: Mapped[Profile] = relationship(back_populates="role_links")
    role: Mapped[Role] = relationship(back_populates="profile_links", lazy="joined")


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# A *subdivision* (кафедра or администрация) contains *directions* (направления),


class Subdivision(Base):

    __tablename__ = "subdivisions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    mailing_email: Mapped[str] = mapped_column(String(254), nullable=False, default="", server_default="")
    # Короткий код кафедры (ИП, КД) для таблиц; для администрации обычно пуст.
    short_name: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )
    slug: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=SUBDIVISION_TYPE_DEPARTMENT
    )
    # Руководитель подразделения. Назначает его администратор сайта (см. API);
    # NULL — «не назначен», SET NULL при удалении профиля. Связи-relationship
    # нарочно нет: профиль сам тянет свои подразделения, и жадная загрузка
    # руководителя замкнула бы цикл Profile -> Subdivision -> Profile.
    head_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Вышестоящее подразделение: директорату подчиняются кафедры и учебный
    # отдел, кафедре — её лаборатории. NULL — верх иерархии. Циклы отсекает API.
    # На доступ подчинённость не влияет: права по-прежнему даются на само
    # подразделение, а не на его ветку.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    directions: Mapped[list["Direction"]] = relationship(
        back_populates="subdivision", cascade="all, delete-orphan"
    )
    profile_links: Mapped[list["ProfileSubdivision"]] = relationship(
        back_populates="subdivision", cascade="all, delete-orphan"
    )


class Direction(Base):

    __tablename__ = "directions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    code: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    catalog_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.direction_profiles.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    catalog_profile: Mapped["DirectionProfile | None"] = relationship(lazy="joined")

    group_prefix: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    slug: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    subdivision_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    subdivision: Mapped[Subdivision] = relationship(
        back_populates="directions", lazy="joined"
    )
    study_groups: Mapped[list["StudyGroup"]] = relationship(
        back_populates="direction", cascade="all, delete-orphan"
    )


class CatalogDirection(Base):
    """Федеральное направление подготовки из гида приёмной комиссии."""

    __tablename__ = "catalog_directions"
    __table_args__ = {"schema": SCHEMA}

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    profiles: Mapped[list["DirectionProfile"]] = relationship(back_populates="direction")


class DirectionProfile(Base):
    """Направленность обучения; source_id — идентификатор официального гида."""

    __tablename__ = "direction_profiles"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True)
    direction_code: Mapped[str] = mapped_column(
        ForeignKey(f"{SCHEMA}.catalog_directions.code", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    education_level_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direction: Mapped[CatalogDirection] = relationship(back_populates="profiles", lazy="joined")


class StudyGroup(Base):

    __tablename__ = "study_groups"
    __table_args__ = (
        Index(
            "ix_study_groups_direction_course_title",
            "direction_id",
            "course",
            "title",
            "id",
        ),
        Index(
            "ix_study_groups_course_level_direction",
            "course",
            "education_level",
            "direction_id",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    direction_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.directions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.direction_profiles.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    direction_profile: Mapped[DirectionProfile | None] = relationship(lazy="joined")
    # Source-confirmed department can differ between admission years of one program.
    subdivision_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="SET NULL"), nullable=True, index=True)
    subdivision: Mapped[Subdivision | None] = relationship(lazy="joined", foreign_keys=[subdivision_id])

    @property
    def effective_subdivision_id(self):
        return self.subdivision_id if self.subdivision_id is not None else (self.direction.subdivision_id if self.direction else None)

    @property
    def effective_subdivision(self):
        return self.subdivision if self.subdivision_id is not None else (self.direction.subdivision if self.direction else None)

    # Курс обучения группы (1..N). NULL для групп, у которых курс неизвестен
    # (созданы вручную до заполнения). Индексируется для фильтра по курсу.
    course: Mapped[int | None] = mapped_column(SmallInteger, nullable=True, index=True)

    education_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )
    # Ссылка-приглашение в чат группы в MAX (`https://max.ru/join/...`). Это не то же
    # самое, что привязанная к группе беседа в sender-service: та существует, только
    # если в чате есть бот, а ссылка нужна и до этого — её отправляют первокурснику
    # после регистрации и подставляют в рассылки как `{chat_link}`. Пустая строка —
    # «ссылки нет», отдельного NULL не заводим: у него не было бы своего смысла.
    max_chat_link: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=""
    )
    broadcast_suppressed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    broadcast_suppression_reason: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    broadcast_roster_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    mailing_verified_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    mailing_email: Mapped[str] = mapped_column(
        String(254), nullable=False, default="", server_default=""
    )
    reference_notes: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    # Староста группы — профиль студента из состава этой же группы (проверяется в API).
    # NULL, пока староста не назначен; SET NULL при удалении профиля.
    headman_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    direction: Mapped[Direction] = relationship(
        back_populates="study_groups", lazy="joined"
    )

    curator_links: Mapped[list["CuratorGroup"]] = relationship(
        back_populates="study_group", cascade="all, delete-orphan"
    )
    students: Mapped[list["Profile"]] = relationship(
        back_populates="study_group", foreign_keys="Profile.study_group_id"
    )

    headman: Mapped["Profile | None"] = relationship(foreign_keys=[headman_profile_id])

    @property
    def curators(self) -> list["Profile"]:
        """Возвращает кураторов учебной группы."""
        return [link.curator for link in self.curator_links]

    @property
    def curator_ids(self) -> list[int]:
        """Возвращает идентификаторы кураторов учебной группы."""
        return [link.profile_id for link in self.curator_links]


class ProfileSubdivision(Base):

    __tablename__ = "profile_subdivisions"
    __table_args__ = (
        UniqueConstraint(
            "profile_id",
            "subdivision_id",
            name="uq_profile_subdivisions_profile_subdivision",
        ),
        Index(
            "ix_profile_subdivisions_subdivision_profile",
            "subdivision_id",
            "profile_id",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), nullable=False
    )
    subdivision_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="CASCADE"), nullable=False
    )

    profile: Mapped[Profile] = relationship(back_populates="subdivision_links")
    subdivision: Mapped[Subdivision] = relationship(
        back_populates="profile_links", lazy="joined"
    )


class CuratorGroup(Base):

    __tablename__ = "curator_groups"
    __table_args__ = (
        UniqueConstraint(
            "profile_id", "study_group_id", name="uq_curator_groups_profile_group"
        ),
        Index("ix_curator_groups_group_profile", "study_group_id", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), nullable=False
    )
    study_group_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.study_groups.id", ondelete="CASCADE"), nullable=False
    )

    curator: Mapped[Profile] = relationship(back_populates="curator_links")
    study_group: Mapped[StudyGroup] = relationship(
        back_populates="curator_links", lazy="joined"
    )


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------


class Contact(Base):

    __tablename__ = "contacts"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=CONTACT_TYPE_EMAIL
    )
    value: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # Generated by the database for existing contacts and every future writer,
    # including imports. Keep type=email compatible with delivery and old clients.
    email_kind: Mapped[str | None] = mapped_column(
        String(16), Computed(EMAIL_KIND_SQL, persisted=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    profile_links: Mapped[list["ProfileContact"]] = relationship(
        back_populates="contact", cascade="all, delete-orphan"
    )


class StaffAppointment(Base):
    """HR affiliation, deliberately separate from authorization unit links."""
    __tablename__ = "staff_appointments"
    __table_args__ = (
        UniqueConstraint("profile_id", "subdivision_id", "position", name="uq_staff_appointment"),
        Index("ix_staff_appointments_unit_profile", "subdivision_id", "profile_id"),
        {"schema": SCHEMA},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    subdivision_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_rows: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)


class StaffRoleFolder(Base):
    """Verified role-specific work resources; never replace curator personal folders."""
    __tablename__ = "staff_role_folders"
    __table_args__ = (
        CheckConstraint("role_code IN ('curator', 'educational_work_responsible')", name="ck_staff_role_folder_role"),
        {"schema": SCHEMA},
    )
    profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), primary_key=True)
    subdivision_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="CASCADE"), primary_key=True)
    role_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    folder_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    cloud_account: Mapped[str] = mapped_column(String(255), nullable=False)
    cloud_path: Mapped[str] = mapped_column(Text, nullable=False)
    cloud_folder_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_row: Mapped[int] = mapped_column(Integer, nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(128), nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)


class ProfileAlias(Base):
    """Retain old external links after an explicitly confirmed consolidation."""
    __tablename__ = "profile_aliases"
    __table_args__ = (CheckConstraint("profile_id <> canonical_profile_id", name="ck_profile_alias_distinct"), {"schema": SCHEMA})
    profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), primary_key=True)
    canonical_profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="RESTRICT"), nullable=False, index=True)


class ApprovedSecondaryMessengerBinding(Base):
    """Explicit reader routing; never replaces physical channel ownership."""
    __tablename__ = "approved_secondary_messenger_bindings"
    __table_args__ = (
        CheckConstraint("owner_profile_id <> canonical_profile_id", name="ck_secondary_binding_distinct"),
        CheckConstraint("channel IN ('max', 'telegram')", name="ck_secondary_binding_channel"),
        Index("ix_secondary_binding_canonical", "canonical_profile_id"),
        {"schema": SCHEMA},
    )
    owner_profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="RESTRICT"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(16), primary_key=True)
    canonical_profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="RESTRICT"), nullable=False)
    owner_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    approval_reference: Mapped[str] = mapped_column(String(255), nullable=False)


class ProfileContact(Base):

    __tablename__ = "profile_contacts"
    __table_args__ = (
        UniqueConstraint(
            "profile_id", "contact_id", name="uq_profile_contacts_profile_contact"
        ),
        Index("ix_profile_contacts_contact_profile", "contact_id", "profile_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), nullable=False
    )
    contact_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.contacts.id", ondelete="CASCADE"), nullable=False
    )

    profile: Mapped[Profile] = relationship(back_populates="contact_links")
    contact: Mapped[Contact] = relationship(
        back_populates="profile_links", lazy="joined"
    )


class AccessSession(Base):
    __tablename__ = "access_sessions"
    __table_args__ = (
        Index("ix_access_sessions_account_expires", "account_id", "expires_at"),
        Index("ix_access_sessions_expires", "expires_at"),
        {"schema": SCHEMA},
    )

    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.accounts.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    # Устройство, которому выдан токен: тот же `sid`, что и у парной refresh-сессии.
    # Нужен, чтобы «завершить сеанс на этом устройстве» рубило доступ сразу, а не
    # спустя время жизни access-токена. У строк, созданных до миграции 0012, — NULL.
    sid: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)


class RefreshSession(Base):
    """Одно устройство (браузер), вошедшее под учётной записью.

    В отличие от access-сессии живёт долго и переживает ротацию токенов: при каждом
    обновлении выдаётся новый `token`, но `sid` и `created_at` переносятся со старой
    записи. Поэтому именно refresh-сессии, а не access, показываются человеку как
    «Активные сессии» — access-строка у аккаунта почти всегда ровно одна.
    """

    __tablename__ = "refresh_sessions"
    __table_args__ = (
        Index(
            "ix_refresh_sessions_account_created",
            "account_id",
            "created_at",
            "expires_at",
        ),
        Index("ix_refresh_sessions_expires", "expires_at"),
        {"schema": SCHEMA},
    )

    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.accounts.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    sid: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # Как подписан клиент и откуда пришёл — единственное, по чему человек узнаёт
    # свой сеанс в списке. Заполняются при входе, обновляются при каждом refresh.
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ProfileSurveyAnswer(Base):
    """Ответ студента на один вопрос опроса поступивших.

    Одна строка на пару «профиль + вопрос»: бот пишет её, когда человек нажал
    «Готово» или «Пропустить», и переписывает, если тот вернулся к вопросу заново.
    Текст вопроса здесь не дублируется — он живёт в `resources/student_survey.py`,
    и хранить его копию значило бы разъезжаться с каталогом при каждой правке
    формулировки.

    Пропуск — это `skipped=True` с пустым ответом, а не отсутствие строки: без него
    «ещё не дошёл» и «не захотел отвечать» выглядели бы одинаково, и опрос
    переспрашивал бы пропущенное при каждом возврате.
    """

    __tablename__ = "profile_survey_answers"
    __table_args__ = (
        UniqueConstraint(
            "profile_id", "question_id", name="uq_profile_survey_answers_profile_q"
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # Коды выбранных вариантов (`o1`, `o4`) — у вопросов с чекбоксами; у текстовых пуст.
    option_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    text_answer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )

    profile: Mapped[Profile] = relationship(back_populates="survey_answers")


class RegistrationInvite(Base):
    """Одноразовая ссылка `/start=<токен>`, привязывающая мессенджер к профилю.

    Обычная регистрация начинается с того, что человек вводит боту своё ФИО, и бот
    ищет его среди непривязанных. Ссылка заменяет этот шаг: профиль в ней уже назван,
    поэтому по `/start` бот привязывает аккаунт сразу.

    Сам токен в базе не лежит — только его SHA-256. Утечка дампа не должна выдавать
    рабочие ссылки, а показывать выданную ссылку повторно и не требуется: она уходит
    человеку в момент выдачи, а забытая выдаётся заново.

    Отметки времени независимы и не вытесняют друг друга: отозванная ссылка остаётся
    отозванной даже после того, как истечёт, а `used_channel`/`used_user_id` говорят,
    кто именно ею воспользовался, — без них журнал привязки не связать с выдачей.
    """

    __tablename__ = "registration_invites"
    __table_args__ = (
        Index("ix_registration_invites_profile_created", "profile_id", "created_at"),
        Index("ix_registration_invites_created", "created_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), nullable=False
    )
    # Кто выдал. NULL — профиль автора удалён: ссылка остаётся в журнале, но без имени.
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.profiles.id", ondelete="SET NULL"), nullable=True
    )
    # NULL — «без срока»: такие ссылки выдаются только через API, интерфейс всегда
    # присылает срок.
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    used_channel: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )
    used_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )

    profile: Mapped[Profile] = relationship(foreign_keys=[profile_id], lazy="joined")
    created_by: Mapped[Profile | None] = relationship(
        foreign_keys=[created_by_id], lazy="joined"
    )

    def status(self, moment: datetime | None = None) -> str:
        """Состояние ссылки на указанный момент (по умолчанию — сейчас)."""
        if self.revoked_at is not None:
            return INVITE_STATUS_REVOKED
        if self.used_at is not None:
            return INVITE_STATUS_USED
        if self.is_expired(moment):
            return INVITE_STATUS_EXPIRED
        return INVITE_STATUS_ACTIVE

    def is_expired(self, moment: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        expires_at = self.expires_at
        # SQLite отдаёт datetime без таймзоны, PostgreSQL — с ней. Сравнение naive и
        # aware значений — TypeError, поэтому недостающую зону дописываем как UTC:
        # именно в ней срок и записывался.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= (moment or now_utc())


class DataImportAudit(Base):
    __tablename__ = "data_import_audits"
    __table_args__ = {"schema": SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class BroadcastEmailOwnership(Base):
    __tablename__ = "broadcast_email_ownership"
    __table_args__ = {"schema": SCHEMA}
    profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    proof_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)


class AcademicGroupReport(Base):
    """One current immutable-source workbook per group; payload is never selected for metrics."""
    __tablename__ = "academic_group_reports"
    __table_args__ = ({"schema": SCHEMA},)
    study_group_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.study_groups.id", ondelete="CASCADE"), primary_key=True)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    workbook: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class AcademicStudentMetric(Base):
    __tablename__ = "academic_student_metrics"
    __table_args__ = (CheckConstraint("attendance_percent IS NULL OR (attendance_percent >= 0 AND attendance_percent <= 100)", name="ck_academic_attendance_percent"), {"schema": SCHEMA})
    study_group_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.academic_group_reports.study_group_id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"), primary_key=True, index=True)
    attendance_percent: Mapped[float | None] = mapped_column(Float)
    attendance_points: Mapped[float | None] = mapped_column(Float)
    average_brs: Mapped[float | None] = mapped_column(Float)


class StudyGroupCloudFolder(Base):
    __tablename__ = "study_group_cloud_folders"
    __table_args__ = ({"schema": SCHEMA},)
    study_group_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.study_groups.id", ondelete="CASCADE"), primary_key=True)
    cloud_folder_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    report_folder_url: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    cloud_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    report_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cloud_folder_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    report_folder_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
