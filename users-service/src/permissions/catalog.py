
from __future__ import annotations

from dataclasses import dataclass, field


CATEGORY_SELF = "self"
CATEGORY_UNIT = "unit"
CATEGORY_GLOBAL = "global"
CATEGORIES: tuple[str, ...] = (CATEGORY_SELF, CATEGORY_UNIT, CATEGORY_GLOBAL)

CATEGORY_TITLES: dict[str, str] = {
    CATEGORY_SELF: "Персональные права",
    CATEGORY_UNIT: "Права подразделения",
    CATEGORY_GLOBAL: "Глобальные права",
}


DOMAIN_USERS = "users"
DOMAIN_STRUCTURE = "structure"
DOMAIN_BROADCASTS = "broadcasts"
DOMAIN_ADMISSION = "admission"
DOMAIN_EVENTS = "events"
DOMAIN_REQUESTS = "requests"
DOMAIN_PROACTIVE = "proactive"
DOMAIN_SCIENCE = "science"
DOMAIN_ADMIN = "admin"
DOMAINS: tuple[str, ...] = (
    DOMAIN_USERS,
    DOMAIN_STRUCTURE,
    DOMAIN_BROADCASTS,
    DOMAIN_ADMISSION,
    DOMAIN_EVENTS,
    DOMAIN_REQUESTS,
    DOMAIN_PROACTIVE,
    DOMAIN_SCIENCE,
    DOMAIN_ADMIN,
)

DOMAIN_TITLES: dict[str, str] = {
    DOMAIN_USERS: "Пользователи",
    DOMAIN_STRUCTURE: "Структура",
    DOMAIN_BROADCASTS: "Рассылки",
    DOMAIN_ADMISSION: "Приёмная кампания",
    DOMAIN_EVENTS: "Мероприятия",
    DOMAIN_REQUESTS: "Заявки",
    DOMAIN_PROACTIVE: "Инициативный студент",
    DOMAIN_SCIENCE: "Наука",
    DOMAIN_ADMIN: "Администрирование",
}


SCOPE_SELF = "self"
SCOPE_OWN = "own"
SCOPE_CURATED = "curated"
SCOPE_UNIT = "unit"
SCOPE_GLOBAL = "global"

SCOPE_RANK: dict[str, int] = {
    SCOPE_SELF: 1,
    SCOPE_OWN: 1,
    SCOPE_CURATED: 2,
    SCOPE_UNIT: 3,
    SCOPE_GLOBAL: 4,
}


@dataclass(frozen=True, slots=True)
class PermissionDefinition:

    code: str
    category: str
    domain: str
    resource: str
    action: str
    scope: str
    description: str
    implies: tuple[str, ...] = field(default=())

    internal: bool = False

    @property
    def rank(self) -> int:
        return SCOPE_RANK.get(self.scope, 0)


def _d(
    code: str,
    category: str,
    domain: str,
    resource: str,
    action: str,
    scope: str,
    description: str,
    implies: tuple[str, ...] = (),
    *,
    internal: bool = False,
) -> PermissionDefinition:
    return PermissionDefinition(
        code=code,
        category=category,
        domain=domain,
        resource=resource,
        action=action,
        scope=scope,
        description=description,
        implies=implies,
        internal=internal,
    )


# Personal
PERM_PROFILE_AVATAR_UPDATE_SELF = "profiles.avatar.update.self"
PERM_PROFILE_CONTACTS_UPDATE_SELF = "profiles.contacts.update.self"
PERM_ACCOUNT_MANAGE_SELF = "accounts.manage.self"


PERM_PROFILES_VIEW_CURATED = "profiles.view.curated"
PERM_PROFILES_VIEW_UNIT = "profiles.view.unit"
PERM_PROFILES_UPDATE_UNIT = "profiles.update.unit"
PERM_ACCOUNTS_MANAGE_UNIT = "accounts.manage.unit"
PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT = "profiles.memberships.manage.unit"
PERM_ROLES_ASSIGN_UNIT = "access.roles.assign.unit"


PERM_PROFILES_VIEW_GLOBAL = "profiles.view.global"
PERM_PROFILES_UPDATE_GLOBAL = "profiles.update.global"
PERM_ACCOUNTS_MANAGE_GLOBAL = "accounts.manage.global"
PERM_PROFILE_MEMBERSHIPS_MANAGE_GLOBAL = "profiles.memberships.manage.global"
PERM_ROLES_ASSIGN_GLOBAL = "access.roles.assign.global"


PERM_SUBDIVISIONS_VIEW_UNIT = "structure.subdivisions.view.unit"
PERM_SUBDIVISIONS_MANAGE_UNIT = "structure.subdivisions.manage.unit"
PERM_DIRECTIONS_VIEW_UNIT = "structure.directions.view.unit"
PERM_DIRECTIONS_MANAGE_UNIT = "structure.directions.manage.unit"
PERM_GROUPS_VIEW_CURATED = "structure.groups.view.curated"
PERM_GROUPS_VIEW_UNIT = "structure.groups.view.unit"
PERM_GROUPS_MANAGE_UNIT = "structure.groups.manage.unit"


PERM_SUBDIVISIONS_VIEW_GLOBAL = "structure.subdivisions.view.global"
PERM_SUBDIVISIONS_MANAGE_GLOBAL = "structure.subdivisions.manage.global"
PERM_DIRECTIONS_VIEW_GLOBAL = "structure.directions.view.global"
PERM_DIRECTIONS_MANAGE_GLOBAL = "structure.directions.manage.global"
PERM_GROUPS_VIEW_GLOBAL = "structure.groups.view.global"
PERM_GROUPS_MANAGE_GLOBAL = "structure.groups.manage.global"


PERM_BROADCASTS_VIEW_OWN = "broadcasts.view.own"
PERM_BROADCASTS_MANAGE_OWN = "broadcasts.manage.own"
PERM_BROADCASTS_VIEW_UNIT = "broadcasts.view.unit"
PERM_BROADCASTS_CREATE_CURATED = "broadcasts.create.curated"
PERM_BROADCASTS_CREATE_UNIT = "broadcasts.create.unit"
PERM_BROADCASTS_MANAGE_UNIT = "broadcasts.manage.unit"
PERM_BROADCASTS_VIEW_GLOBAL = "broadcasts.view.global"
PERM_BROADCASTS_CREATE_GLOBAL = "broadcasts.create.global"
PERM_BROADCASTS_MANAGE_GLOBAL = "broadcasts.manage.global"
PERM_DIALOGS_VIEW_CURATED = "dialogs.view.curated"
PERM_DIALOGS_WRITE_CURATED = "dialogs.write.curated"
PERM_DIALOGS_VIEW_UNIT = "dialogs.view.unit"
PERM_DIALOGS_WRITE_UNIT = "dialogs.write.unit"
PERM_DIALOGS_VIEW_GLOBAL = "dialogs.view.global"
PERM_DIALOGS_WRITE_GLOBAL = "dialogs.write.global"
PERM_CHATS_VIEW_CURATED = "chats.view.curated"
PERM_CHATS_VIEW_UNIT = "chats.view.unit"
PERM_CHATS_MANAGE_UNIT = "chats.manage.unit"
PERM_CHATS_VIEW_GLOBAL = "chats.view.global"
PERM_CHATS_MANAGE_GLOBAL = "chats.manage.global"


PERM_ADMISSION_VIEW = "admission.view"
PERM_ADMISSION_DATA_MANAGE = "admission.data.manage"


# Мероприятия института. Область `own` -- то, где человек указан ответственным:
# у преподавателя, ведущего одно мероприятие, кафедральных прав может не быть
# вовсе, а свою строку плана он видеть должен.
PERM_EVENTS_VIEW_OWN = "events.view.own"
PERM_EVENTS_VIEW_UNIT = "events.view.unit"
PERM_EVENTS_MANAGE_UNIT = "events.manage.unit"
PERM_EVENTS_VIEW_GLOBAL = "events.view.global"
PERM_EVENTS_MANAGE_GLOBAL = "events.manage.global"
PERM_EVENTS_PLAN_MANAGE_GLOBAL = "events.plan.manage.global"
PERM_EVENTS_REVIEW_GLOBAL = "events.review.global"
PERM_EVENTS_REPORTS_VIEW_GLOBAL = "events.reports.view.global"


# Заявки сотрудников и студентов должностным лицам. `own` -- подать заявку и видеть
# свои; рассматривает их тот, у кого `manage.global`: видит все и меняет статус.
PERM_REQUESTS_CREATE_OWN = "requests.create.own"
PERM_REQUESTS_MANAGE_GLOBAL = "requests.manage.global"


# «Инициативный студент»: баллы за мероприятия, опросы и достижения. `own` -- свой
# баланс, рейтинг и подача достижений; итоги семестра смотрят преподаватели,
# проверку достижений, настройку и выдачу призов ведёт дирекция.
PERM_PROACTIVE_VIEW_OWN = "proactive.view.own"
PERM_PROACTIVE_REPORTS_VIEW_UNIT = "proactive.reports.view.unit"
PERM_PROACTIVE_REPORTS_VIEW_GLOBAL = "proactive.reports.view.global"
PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL = "proactive.achievements.review.global"
PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT = "proactive.achievements.review.unit"
PERM_PROACTIVE_MANAGE_GLOBAL = "proactive.manage.global"
PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL = "proactive.prizes.issue.global"


# «Наука»: научные статьи сотрудников. `own` -- свои статьи: добавить, увидеть
# найденные поиском и подтвердить авторство. `unit` и `global` -- статьи и
# найденные статьи сотрудников своих подразделений либо всего института;
# `manage` сверх просмотра даёт подтверждение за автора и запуск поиска.
PERM_SCIENCE_PUBLICATIONS_SEARCH_GLOBAL = "science.publications.search.global"
PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN = "science.publications.manage.own"
PERM_SCIENCE_PUBLICATIONS_VIEW_UNIT = "science.publications.view.unit"
PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT = "science.publications.manage.unit"
PERM_SCIENCE_PUBLICATIONS_VIEW_GLOBAL = "science.publications.view.global"
PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL = "science.publications.manage.global"


PERM_ROLES_VIEW_GLOBAL = "access.roles.view.global"
PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL = "access.roles.permissions.update.global"
PERM_BOTS_VIEW_GLOBAL = "bots.view.global"
PERM_BOTS_MANAGE_GLOBAL = "bots.manage.global"
PERM_AUDIT_ACTIONS_VIEW_GLOBAL = "audit.actions.view.global"
PERM_AUDIT_BOT_HOOKS_VIEW_GLOBAL = "audit.bot_hooks.view.global"
PERM_INTEGRATIONS_MANAGE_GLOBAL = "integrations.manage.global"
PERM_FILES_MANAGE_GLOBAL = "files.manage.global"
PERM_SYSTEM_SETTINGS_MANAGE_GLOBAL = "system.settings.manage.global"
PERM_SYSTEM_ADMIN = "system.admin"


PERMISSION_DEFINITIONS: tuple[PermissionDefinition, ...] = (
    # --- personal ---------------------------------------------------------------
    _d(
        PERM_PROFILE_AVATAR_UPDATE_SELF,
        CATEGORY_SELF,
        DOMAIN_USERS,
        "profiles.avatar",
        "update",
        SCOPE_SELF,
        "Редактирование своего аватара",
    ),
    _d(
        PERM_PROFILE_CONTACTS_UPDATE_SELF,
        CATEGORY_SELF,
        DOMAIN_USERS,
        "profiles.contacts",
        "update",
        SCOPE_SELF,
        "Редактирование своих контактов",
    ),
    _d(
        PERM_ACCOUNT_MANAGE_SELF,
        CATEGORY_SELF,
        DOMAIN_USERS,
        "accounts",
        "manage",
        SCOPE_SELF,
        "Полное управление своим аккаунтом (пароль, свои сессии)",
        (PERM_PROFILE_AVATAR_UPDATE_SELF, PERM_PROFILE_CONTACTS_UPDATE_SELF),
    ),
    # --- users: unit ------------------------------------------------------------
    _d(PERM_PROFILES_VIEW_CURATED, CATEGORY_UNIT, DOMAIN_USERS, "profiles", "view", SCOPE_CURATED, "Просмотр студентов курируемых групп"),
    _d(
        PERM_PROFILES_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_USERS,
        "profiles",
        "view",
        SCOPE_UNIT,
        "Просмотр пользователей своих подразделений",
    ),
    _d(
        PERM_PROFILES_UPDATE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_USERS,
        "profiles",
        "update",
        SCOPE_UNIT,
        "Редактирование профилей пользователей своих подразделений",
        (PERM_PROFILES_VIEW_UNIT,),
    ),
    _d(
        PERM_ACCOUNTS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_USERS,
        "accounts",
        "manage",
        SCOPE_UNIT,
        "Полное управление аккаунтами своих подразделений",
        (PERM_PROFILES_UPDATE_UNIT,),
    ),
    _d(
        PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_USERS,
        "profiles.memberships",
        "manage",
        SCOPE_UNIT,
        "Управление принадлежностью к своим подразделениям",
        (PERM_PROFILES_VIEW_UNIT,),
    ),
    _d(
        PERM_ROLES_ASSIGN_UNIT,
        CATEGORY_UNIT,
        DOMAIN_USERS,
        "access.roles",
        "assign",
        SCOPE_UNIT,
        "Назначение ролей пользователям своих подразделений",
        (PERM_PROFILES_VIEW_UNIT,),
    ),
    _d(
        PERM_PROFILES_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_USERS,
        "profiles",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех пользователей",
    ),
    _d(
        PERM_PROFILES_UPDATE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_USERS,
        "profiles",
        "update",
        SCOPE_GLOBAL,
        "Редактирование всех профилей",
        (PERM_PROFILES_VIEW_GLOBAL,),
    ),
    _d(
        PERM_ACCOUNTS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_USERS,
        "accounts",
        "manage",
        SCOPE_GLOBAL,
        "Полное управление всеми аккаунтами",
        (PERM_PROFILES_UPDATE_GLOBAL,),
    ),
    _d(
        PERM_PROFILE_MEMBERSHIPS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_USERS,
        "profiles.memberships",
        "manage",
        SCOPE_GLOBAL,
        "Управление принадлежностью к любым подразделениям",
        (PERM_PROFILES_VIEW_GLOBAL,),
    ),
    _d(
        PERM_ROLES_ASSIGN_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_USERS,
        "access.roles",
        "assign",
        SCOPE_GLOBAL,
        "Назначение ролей любому пользователю",
        (PERM_PROFILES_VIEW_GLOBAL,),
    ),
    _d(
        PERM_SUBDIVISIONS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.subdivisions",
        "view",
        SCOPE_UNIT,
        "Просмотр своих подразделений",
    ),
    _d(
        PERM_SUBDIVISIONS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.subdivisions",
        "manage",
        SCOPE_UNIT,
        "Изменение своих подразделений (без создания и удаления)",
        (PERM_SUBDIVISIONS_VIEW_UNIT,),
    ),
    _d(
        PERM_DIRECTIONS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.directions",
        "view",
        SCOPE_UNIT,
        "Просмотр направлений своих подразделений",
        (PERM_SUBDIVISIONS_VIEW_UNIT,),
    ),
    _d(
        PERM_DIRECTIONS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.directions",
        "manage",
        SCOPE_UNIT,
        "Управление направлениями своих подразделений",
        (PERM_DIRECTIONS_VIEW_UNIT,),
    ),
    _d(
        PERM_GROUPS_VIEW_CURATED,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.groups",
        "view",
        SCOPE_CURATED,
        "Просмотр курируемых учебных групп и их состава",
    ),
    _d(
        PERM_GROUPS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.groups",
        "view",
        SCOPE_UNIT,
        "Просмотр учебных групп своих подразделений",
        (PERM_DIRECTIONS_VIEW_UNIT, PERM_GROUPS_VIEW_CURATED),
    ),
    _d(
        PERM_GROUPS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_STRUCTURE,
        "structure.groups",
        "manage",
        SCOPE_UNIT,
        "Управление учебными группами своих подразделений",
        (PERM_GROUPS_VIEW_UNIT,),
    ),
    _d(
        PERM_SUBDIVISIONS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_STRUCTURE,
        "structure.subdivisions",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех подразделений",
    ),
    _d(
        PERM_SUBDIVISIONS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_STRUCTURE,
        "structure.subdivisions",
        "manage",
        SCOPE_GLOBAL,
        "Управление всеми подразделениями (включая создание и удаление)",
        (PERM_SUBDIVISIONS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_DIRECTIONS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_STRUCTURE,
        "structure.directions",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех направлений",
        (PERM_SUBDIVISIONS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_DIRECTIONS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_STRUCTURE,
        "structure.directions",
        "manage",
        SCOPE_GLOBAL,
        "Управление всеми направлениями",
        (PERM_DIRECTIONS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_GROUPS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_STRUCTURE,
        "structure.groups",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех учебных групп",
        (PERM_DIRECTIONS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_GROUPS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_STRUCTURE,
        "structure.groups",
        "manage",
        SCOPE_GLOBAL,
        "Управление всеми учебными группами",
        (PERM_GROUPS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_BROADCASTS_VIEW_OWN,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "view",
        SCOPE_OWN,
        "Просмотр собственных рассылок",
    ),
    _d(
        PERM_BROADCASTS_MANAGE_OWN,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "manage",
        SCOPE_OWN,
        "Управление собственными рассылками",
        (PERM_BROADCASTS_VIEW_OWN,),
    ),
    _d(
        PERM_BROADCASTS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "view",
        SCOPE_UNIT,
        "Просмотр рассылок своих подразделений",
        (PERM_BROADCASTS_VIEW_OWN,),
    ),
    _d(
        PERM_BROADCASTS_CREATE_CURATED,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "create",
        SCOPE_CURATED,
        "Создание рассылок по курируемым группам",
        (PERM_BROADCASTS_MANAGE_OWN,),
    ),
    _d(
        PERM_BROADCASTS_CREATE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "create",
        SCOPE_UNIT,
        "Создание рассылок по своим подразделениям",
        (PERM_BROADCASTS_MANAGE_OWN,),
    ),
    _d(
        PERM_BROADCASTS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "manage",
        SCOPE_UNIT,
        "Управление рассылками своих подразделений",
        (PERM_BROADCASTS_VIEW_UNIT,),
    ),
    _d(
        PERM_DIALOGS_VIEW_CURATED,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "dialogs",
        "view",
        SCOPE_CURATED,
        "Просмотр переписки со студентами курируемых групп",
    ),
    _d(
        PERM_DIALOGS_WRITE_CURATED,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "dialogs",
        "write",
        SCOPE_CURATED,
        "Ответы в переписке со студентами курируемых групп",
        (PERM_DIALOGS_VIEW_CURATED,),
    ),
    _d(
        PERM_DIALOGS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "dialogs",
        "view",
        SCOPE_UNIT,
        "Просмотр переписки с людьми своих подразделений",
        (PERM_DIALOGS_VIEW_CURATED,),
    ),
    _d(
        PERM_DIALOGS_WRITE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "dialogs",
        "write",
        SCOPE_UNIT,
        "Ответы в переписке с людьми своих подразделений",
        (PERM_DIALOGS_WRITE_CURATED, PERM_DIALOGS_VIEW_UNIT),
    ),
    _d(
        PERM_CHATS_VIEW_CURATED,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "chats",
        "view",
        SCOPE_CURATED,
        "Просмотр чатов курируемых учебных групп",
    ),
    _d(
        PERM_CHATS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "chats",
        "view",
        SCOPE_UNIT,
        "Просмотр чатов своих подразделений",
        (PERM_CHATS_VIEW_CURATED,),
    ),
    _d(
        PERM_CHATS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_BROADCASTS,
        "chats",
        "manage",
        SCOPE_UNIT,
        "Управление чатами своих подразделений",
        (PERM_CHATS_VIEW_UNIT,),
    ),
    _d(
        PERM_BROADCASTS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех рассылок",
        (PERM_BROADCASTS_VIEW_OWN,),
    ),
    _d(
        PERM_BROADCASTS_CREATE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "create",
        SCOPE_GLOBAL,
        "Создание рассылок по любым аудиториям",
        (PERM_BROADCASTS_MANAGE_OWN,),
    ),
    _d(
        PERM_BROADCASTS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "broadcasts",
        "manage",
        SCOPE_GLOBAL,
        "Управление всеми рассылками",
        (PERM_BROADCASTS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_DIALOGS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "dialogs",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всей переписки с ботом",
        (PERM_DIALOGS_VIEW_UNIT,),
    ),
    _d(
        PERM_DIALOGS_WRITE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "dialogs",
        "write",
        SCOPE_GLOBAL,
        "Ответы в любой переписке с ботом",
        (PERM_DIALOGS_WRITE_UNIT, PERM_DIALOGS_VIEW_GLOBAL),
    ),
    _d(
        PERM_CHATS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "chats",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех чатов",
    ),
    _d(
        PERM_CHATS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_BROADCASTS,
        "chats",
        "manage",
        SCOPE_GLOBAL,
        "Управление всеми чатами",
        (PERM_CHATS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_ADMISSION_VIEW,
        CATEGORY_GLOBAL,
        DOMAIN_ADMISSION,
        "admission",
        "view",
        SCOPE_GLOBAL,
        "Просмотр приёмной кампании и скачивание отчётов",
    ),
    _d(
        PERM_ADMISSION_DATA_MANAGE,
        CATEGORY_GLOBAL,
        DOMAIN_ADMISSION,
        "admission.data",
        "manage",
        SCOPE_GLOBAL,
        "Данные и запуск синхронизации приёмной кампании",
        (PERM_ADMISSION_VIEW,),
    ),
    # --- мероприятия -------------------------------------------------------------
    _d(
        PERM_EVENTS_VIEW_OWN,
        CATEGORY_SELF,
        DOMAIN_EVENTS,
        "events",
        "view",
        SCOPE_OWN,
        "Просмотр мероприятий, где человек ответственный",
    ),
    _d(
        PERM_EVENTS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_EVENTS,
        "events",
        "view",
        SCOPE_UNIT,
        "Просмотр мероприятий своей кафедры",
        (PERM_EVENTS_VIEW_OWN,),
    ),
    _d(
        PERM_EVENTS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_EVENTS,
        "events",
        "manage",
        SCOPE_UNIT,
        "Ведение мероприятий кафедры: документы, участники, даты",
        (PERM_EVENTS_VIEW_UNIT,),
    ),
    _d(
        PERM_EVENTS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_EVENTS,
        "events",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех мероприятий института",
        (PERM_EVENTS_VIEW_UNIT,),
    ),
    _d(
        PERM_EVENTS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_EVENTS,
        "events",
        "manage",
        SCOPE_GLOBAL,
        "Ведение любых мероприятий института",
        (PERM_EVENTS_VIEW_GLOBAL, PERM_EVENTS_MANAGE_UNIT),
    ),
    _d(
        PERM_EVENTS_PLAN_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_EVENTS,
        "events.plan",
        "manage",
        SCOPE_GLOBAL,
        "Импорт плана мероприятий и правка плановых полей",
        (PERM_EVENTS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_EVENTS_REVIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_EVENTS,
        "events.review",
        "manage",
        SCOPE_GLOBAL,
        "Приёмка мероприятий: принять или вернуть на доработку",
        (PERM_EVENTS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_EVENTS_REPORTS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_EVENTS,
        "events.reports",
        "view",
        SCOPE_GLOBAL,
        "Сводные отчёты и мониторинги по мероприятиям института",
        (PERM_EVENTS_VIEW_GLOBAL,),
    ),
    # --- заявки ------------------------------------------------------------------
    _d(
        PERM_REQUESTS_CREATE_OWN,
        CATEGORY_SELF,
        DOMAIN_REQUESTS,
        "requests",
        "create",
        SCOPE_OWN,
        "Подача заявок и просмотр своих заявок",
    ),
    _d(
        PERM_REQUESTS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_REQUESTS,
        "requests",
        "manage",
        SCOPE_GLOBAL,
        "Рассмотрение всех заявок: просмотр и смена статуса",
    ),
    # --- инициативный студент ----------------------------------------------------
    _d(
        PERM_PROACTIVE_VIEW_OWN,
        CATEGORY_SELF,
        DOMAIN_PROACTIVE,
        "proactive",
        "view",
        SCOPE_OWN,
        "Свой баланс баллов, подача достижений, рейтинг и каталог призов",
    ),
    _d(PERM_PROACTIVE_REPORTS_VIEW_UNIT, CATEGORY_UNIT, DOMAIN_PROACTIVE, "proactive.reports", "view", SCOPE_UNIT, "Итоги активности студентов закреплённых кафедр"),
    _d(
        PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_PROACTIVE,
        "proactive.reports",
        "view",
        SCOPE_GLOBAL,
        "Итоги семестра и категории активности студентов",
    ),
    _d(
        PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_PROACTIVE,
        "proactive.achievements",
        "review",
        SCOPE_GLOBAL,
        "Проверка поданных достижений и ручное начисление баллов",
    ),
    _d(
        PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_PROACTIVE,
        "proactive.achievements",
        "review",
        SCOPE_UNIT,
        "Проверка достижений студентов своей кафедры",
    ),
    _d(
        PERM_PROACTIVE_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_PROACTIVE,
        "proactive",
        "manage",
        SCOPE_GLOBAL,
        "Настройка: каталог призов, категории, пороги, семестры, тарифы мероприятий",
        (PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL, PERM_PROACTIVE_REPORTS_VIEW_GLOBAL),
    ),
    _d(
        PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_PROACTIVE,
        "proactive.prizes",
        "issue",
        SCOPE_GLOBAL,
        "Обработка заявок на обмен баллов на призы",
    ),
    # --- наука ------------------------------------------------------------------
    _d(PERM_SCIENCE_PUBLICATIONS_SEARCH_GLOBAL, CATEGORY_GLOBAL, DOMAIN_SCIENCE, "science.publications", "search", SCOPE_GLOBAL, "Поиск научных публикаций института"),
    _d(
        PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,
        CATEGORY_SELF,
        DOMAIN_SCIENCE,
        "science.publications",
        "manage",
        SCOPE_OWN,
        "Свои научные статьи: добавление и подтверждение найденных",
    ),
    _d(
        PERM_SCIENCE_PUBLICATIONS_VIEW_UNIT,
        CATEGORY_UNIT,
        DOMAIN_SCIENCE,
        "science.publications",
        "view",
        SCOPE_UNIT,
        "Просмотр статей и найденных статей сотрудников своих подразделений",
        (PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,),
    ),
    _d(
        PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,
        CATEGORY_UNIT,
        DOMAIN_SCIENCE,
        "science.publications",
        "manage",
        SCOPE_UNIT,
        "Подтверждение статей за сотрудников своих подразделений и запуск поиска",
        (PERM_SCIENCE_PUBLICATIONS_VIEW_UNIT,),
    ),
    _d(
        PERM_SCIENCE_PUBLICATIONS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_SCIENCE,
        "science.publications",
        "view",
        SCOPE_GLOBAL,
        "Просмотр всех статей и найденных статей института",
        (PERM_SCIENCE_PUBLICATIONS_VIEW_UNIT,),
    ),
    _d(
        PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_SCIENCE,
        "science.publications",
        "manage",
        SCOPE_GLOBAL,
        "Подтверждение любых статей института и запуск поиска",
        (PERM_SCIENCE_PUBLICATIONS_VIEW_GLOBAL, PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT),
    ),
    _d(
        PERM_ROLES_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "access.roles",
        "view",
        SCOPE_GLOBAL,
        "Просмотр ролей и их прав",
    ),
    _d(
        PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "access.roles.permissions",
        "update",
        SCOPE_GLOBAL,
        "Редактирование прав ролей",
        (PERM_ROLES_VIEW_GLOBAL,),
    ),
    _d(
        PERM_BOTS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "bots",
        "view",
        SCOPE_GLOBAL,
        "Просмотр раздела «Боты»",
    ),
    _d(
        PERM_BOTS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "bots",
        "manage",
        SCOPE_GLOBAL,
        "Управление ботами и ручная отправка отчётов в MAX",
        (PERM_BOTS_VIEW_GLOBAL,),
    ),
    _d(
        PERM_AUDIT_ACTIONS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "audit.actions",
        "view",
        SCOPE_GLOBAL,
        "Просмотр журнала действий",
    ),
    _d(
        PERM_AUDIT_BOT_HOOKS_VIEW_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "audit.bot_hooks",
        "view",
        SCOPE_GLOBAL,
        "Просмотр хуков ботов",
    ),
    _d(
        PERM_INTEGRATIONS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "integrations",
        "manage",
        SCOPE_GLOBAL,
        "Управление интеграциями и источниками данных",
    ),
    _d(
        PERM_FILES_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "files",
        "manage",
        SCOPE_GLOBAL,
        "Управление файловым хранилищем",
    ),
    _d(
        PERM_SYSTEM_SETTINGS_MANAGE_GLOBAL,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "system.settings",
        "manage",
        SCOPE_GLOBAL,
        "Управление настройками системы",
    ),
    _d(
        PERM_SYSTEM_ADMIN,
        CATEGORY_GLOBAL,
        DOMAIN_ADMIN,
        "system",
        "admin",
        SCOPE_GLOBAL,
        "Администратор: полный доступ ко всем правам",
        internal=True,
    ),
)


PERMISSION_BY_CODE: dict[str, PermissionDefinition] = {
    d.code: d for d in PERMISSION_DEFINITIONS
}
ALL_PERMISSION_CODES: tuple[str, ...] = tuple(d.code for d in PERMISSION_DEFINITIONS)
DISPLAY_ORDER: dict[str, int] = {
    d.code: i for i, d in enumerate(PERMISSION_DEFINITIONS)
}

ASSIGNABLE_PERMISSION_CODES: tuple[str, ...] = tuple(
    d.code for d in PERMISSION_DEFINITIONS if not d.internal
)

ADMIN_SECTION_CODES: frozenset[str] = frozenset(
    d.code for d in PERMISSION_DEFINITIONS if d.domain == DOMAIN_ADMIN
)


class CatalogError(RuntimeError):
    pass


def _validate_definition(
    definition: PermissionDefinition, seen: set[str]
) -> None:
    if definition.code in seen:
        raise CatalogError(f"Дублирующийся код разрешения: {definition.code}")
    seen.add(definition.code)
    known_values = (
        (definition.category, CATEGORIES, "Неизвестная категория"),
        (definition.domain, DOMAINS, "Неизвестный домен"),
        (definition.scope, SCOPE_RANK, "Неизвестная область"),
    )
    for value, allowed, error_prefix in known_values:
        if value not in allowed:
            raise CatalogError(f"{error_prefix} '{value}' у {definition.code}")


def _validate_implication_targets(
    definitions: tuple[PermissionDefinition, ...],
    by_code: dict[str, PermissionDefinition],
) -> None:
    for definition in definitions:
        for target in definition.implies:
            if target not in by_code:
                raise CatalogError(
                    f"{definition.code} включает несуществующее право {target}"
                )


def _validate_implication_cycles(
    by_code: dict[str, PermissionDefinition],
) -> None:
    white, grey, black = 0, 1, 2
    colour: dict[str, int] = dict.fromkeys(by_code, white)

    def visit(code: str, trail: tuple[str, ...]) -> None:
        if colour[code] == grey:
            cycle = " -> ".join((*trail, code))
            raise CatalogError(f"Цикл в графе включений permissions: {cycle}")
        if colour[code] == black:
            return
        colour[code] = grey
        for target in by_code[code].implies:
            visit(target, (*trail, code))
        colour[code] = black

    for code in by_code:
        visit(code, ())


def validate_catalog(
    definitions: tuple[PermissionDefinition, ...] = PERMISSION_DEFINITIONS,
) -> None:
    seen: set[str] = set()
    for definition in definitions:
        _validate_definition(definition, seen)
    by_code = {d.code: d for d in definitions}
    _validate_implication_targets(definitions, by_code)
    _validate_implication_cycles(by_code)


def closure(codes: set[str] | frozenset[str]) -> set[str]:
    if PERM_SYSTEM_ADMIN in codes:
        return set(ALL_PERMISSION_CODES)
    resolved: set[str] = set()
    pending = [code for code in codes if code in PERMISSION_BY_CODE]
    while pending:
        code = pending.pop()
        if code in resolved:
            continue
        resolved.add(code)
        pending.extend(PERMISSION_BY_CODE[code].implies)
    return resolved


def resolve_permissions(granted: set[str], denied: set[str]) -> set[str]:
    """Личный запрет сильнее роли и любого включающего его разрешения.

    Удаляем также включающие запрет права: иначе повторное раскрытие implies
    в соседнем сервисе или проверка более широкой области восстановит доступ.
    Остальные независимые разрешения сохраняются.
    """
    effective = closure(granted)
    if not denied:
        return effective
    return {code for code in effective if not (closure({code}) & denied)}


def implied_by(codes: set[str] | frozenset[str]) -> dict[str, list[str]]:
    direct = {code for code in codes if code in PERMISSION_BY_CODE}
    reasons: dict[str, set[str]] = {}
    for code in direct:
        for target in closure({code}) - {code}:
            reasons.setdefault(target, set()).add(code)
    return {code: sorted(sources) for code, sources in sorted(reasons.items())}


def widest_scope(
    permissions: set[str] | frozenset[str], resource: str, action: str
) -> str | None:
    best: str | None = None
    best_rank = 0
    for code in permissions:
        definition = PERMISSION_BY_CODE.get(code)
        if (
            definition is None
            or definition.resource != resource
            or definition.action != action
        ):
            continue
        if definition.rank > best_rank:
            best, best_rank = definition.scope, definition.rank
    return best


def capability_map(codes: set[str] | frozenset[str]) -> dict[tuple[str, str], int]:
    effective = closure(codes)
    result: dict[tuple[str, str], int] = {}
    for code in effective:
        definition = PERMISSION_BY_CODE.get(code)
        if definition is None:
            continue
        key = (definition.resource, definition.action)
        result[key] = max(result.get(key, 0), definition.rank)
    return result


def catalog_payload() -> list[dict]:
    return [
        {
            "code": d.code,
            "category": d.category,
            "domain": d.domain,
            "resource": d.resource,
            "action": d.action,
            "scope": d.scope,
            "description": d.description,
            "implies": list(d.implies),
            "display_order": DISPLAY_ORDER[d.code],
            "internal": d.internal,
        }
        for d in PERMISSION_DEFINITIONS
    ]


validate_catalog()
