
from __future__ import annotations

from src.permissions.catalog import (
    PERM_ACCOUNT_MANAGE_SELF,
    PERM_ACCOUNTS_MANAGE_GLOBAL,
    PERM_ACCOUNTS_MANAGE_UNIT,
    PERM_ADMISSION_DATA_MANAGE,
    PERM_ADMISSION_VIEW,
    PERM_AUDIT_ACTIONS_VIEW_GLOBAL,
    PERM_AUDIT_BOT_HOOKS_VIEW_GLOBAL,
    PERM_BOTS_MANAGE_GLOBAL,
    PERM_BROADCASTS_CREATE_CURATED,
    PERM_BROADCASTS_CREATE_GLOBAL,
    PERM_BROADCASTS_CREATE_UNIT,
    PERM_BROADCASTS_MANAGE_OWN,
    PERM_BROADCASTS_VIEW_GLOBAL,
    PERM_BROADCASTS_VIEW_UNIT,
    PERM_CHATS_MANAGE_GLOBAL,
    PERM_CHATS_MANAGE_UNIT,
    PERM_CHATS_VIEW_CURATED,
    PERM_DIALOGS_WRITE_GLOBAL,
    PERM_DIALOGS_WRITE_UNIT,
    PERM_DIRECTIONS_MANAGE_GLOBAL,
    PERM_DIRECTIONS_VIEW_UNIT,
    PERM_EVENTS_MANAGE_GLOBAL,
    PERM_EVENTS_MANAGE_UNIT,
    PERM_EVENTS_PLAN_MANAGE_GLOBAL,
    PERM_EVENTS_REPORTS_VIEW_GLOBAL,
    PERM_EVENTS_REVIEW_GLOBAL,
    PERM_EVENTS_VIEW_GLOBAL,
    PERM_EVENTS_VIEW_UNIT,
    PERM_FILES_MANAGE_GLOBAL,
    PERM_GROUPS_MANAGE_GLOBAL,
    PERM_GROUPS_MANAGE_UNIT,
    PERM_GROUPS_VIEW_CURATED,
    PERM_GROUPS_VIEW_UNIT,
    PERM_INTEGRATIONS_MANAGE_GLOBAL,
    PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL,
    PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT,
    PERM_PROACTIVE_MANAGE_GLOBAL,
    PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL,
    PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,
    PERM_PROACTIVE_REPORTS_VIEW_UNIT,
    PERM_PROACTIVE_VIEW_OWN,
    PERM_PROFILE_MEMBERSHIPS_MANAGE_GLOBAL,
    PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT,
    PERM_PROFILES_UPDATE_GLOBAL,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_PROFILES_VIEW_GLOBAL,
    PERM_PROFILES_VIEW_UNIT,
    PERM_REQUESTS_CREATE_OWN,
    PERM_REQUESTS_MANAGE_GLOBAL,
    PERM_ROLES_ASSIGN_GLOBAL,
    PERM_ROLES_ASSIGN_UNIT,
    PERM_ROLES_VIEW_GLOBAL,
    PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL,
    PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,
    PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,
    PERM_SUBDIVISIONS_MANAGE_GLOBAL,
    PERM_SUBDIVISIONS_VIEW_UNIT,
    PERM_SYSTEM_ADMIN,
    PERM_SYSTEM_SETTINGS_MANAGE_GLOBAL,
    PERMISSION_BY_CODE,
)


STUDENT_ROLE = "student"
# Куратор-студент — «младший» куратор группы: сам обучающийся, связан с группами
# через те же `curator_groups`, но из области `curated` получает только просмотр.
# Ни рассылок, ни переписки, ни правки людей у него нет.
STUDENT_CURATOR_ROLE = "student_curator"
EMPLOYEE_ROLE = "employee"
TEACHER_ROLE = "teacher"
LABORATORY_HEAD_ROLE = "laboratory_head"
DEPUTY_LABORATORY_HEAD_ROLE = "deputy_laboratory_head"
ENGINEER_ROLE = "engineer"
LABORATORY_ASSISTANT_ROLE = "laboratory_assistant"
CURATOR_ROLE = "curator"
DEPUTY_DEPARTMENT_HEAD_ROLE = "deputy_department_head"
DEPARTMENT_HEAD_ROLE = "department_head"
ACADEMIC_OFFICE_ROLE = "academic_office"
ACADEMIC_OFFICE_HEAD_ROLE = "academic_office_head"
DEPUTY_DIRECTOR_ROLE = "deputy_director"
DIRECTOR_ROLE = "director"
ADMIN_ROLE = "admin"


# Подать заявку может любой: и студент, и сотрудник. Код живёт в персональном блоке,
# чтобы его получала каждая роль, включая заведённые позже.
SELF_BLOCK: tuple[str, ...] = (PERM_ACCOUNT_MANAGE_SELF, PERM_REQUESTS_CREATE_OWN)


# Мероприятия кафедры ведут заведующий и его заместитель. Куратор и рядовой
# сотрудник видят их на просмотр: мероприятие организует кафедра, и знать, что
# на ней происходит, нужно всем, а грузить документы -- только руководству.
_UNIT_EVENTS: tuple[str, ...] = (
    PERM_EVENTS_VIEW_UNIT,
    PERM_EVENTS_MANAGE_UNIT,
)

# Дирекция мероприятия не ведёт, а смотрит и принимает. Право manage.global у
# неё всё же есть: без него нельзя поправить чужую опечатку в закрытом
# мероприятии, а заставлять кафедру переоткрывать его ради запятой -- хуже.
_GLOBAL_EVENTS: tuple[str, ...] = (
    PERM_EVENTS_VIEW_GLOBAL,
    PERM_EVENTS_MANAGE_GLOBAL,
    PERM_EVENTS_PLAN_MANAGE_GLOBAL,
    PERM_EVENTS_REVIEW_GLOBAL,
    PERM_EVENTS_REPORTS_VIEW_GLOBAL,
)


_UNIT_PEOPLE: tuple[str, ...] = (
    PERM_PROFILES_VIEW_UNIT,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_ACCOUNTS_MANAGE_UNIT,
    PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT,
    PERM_ROLES_ASSIGN_UNIT,
    PERM_SUBDIVISIONS_VIEW_UNIT,
    PERM_DIRECTIONS_VIEW_UNIT,
    PERM_GROUPS_MANAGE_UNIT,
    PERM_CHATS_MANAGE_UNIT,
)


_GLOBAL_ADMINISTRATION: tuple[str, ...] = (
    PERM_PROFILES_VIEW_GLOBAL,
    PERM_PROFILES_UPDATE_GLOBAL,
    PERM_ACCOUNTS_MANAGE_GLOBAL,
    PERM_PROFILE_MEMBERSHIPS_MANAGE_GLOBAL,
    PERM_ROLES_ASSIGN_GLOBAL,
    PERM_ROLES_VIEW_GLOBAL,
    PERM_SUBDIVISIONS_MANAGE_GLOBAL,
    PERM_DIRECTIONS_MANAGE_GLOBAL,
    PERM_GROUPS_MANAGE_GLOBAL,
    PERM_BROADCASTS_CREATE_GLOBAL,
    PERM_BROADCASTS_VIEW_GLOBAL,
    PERM_BROADCASTS_MANAGE_OWN,
    PERM_DIALOGS_WRITE_GLOBAL,
    PERM_CHATS_MANAGE_GLOBAL,
    PERM_ADMISSION_DATA_MANAGE,
    PERM_AUDIT_ACTIONS_VIEW_GLOBAL,
    PERM_AUDIT_BOT_HOOKS_VIEW_GLOBAL,
    PERM_FILES_MANAGE_GLOBAL,
    PERM_BOTS_MANAGE_GLOBAL,
    PERM_INTEGRATIONS_MANAGE_GLOBAL,
    PERM_SYSTEM_SETTINGS_MANAGE_GLOBAL,
    *_GLOBAL_EVENTS,
    PERM_REQUESTS_MANAGE_GLOBAL,
)

ROLE_DEFAULT_PERMISSIONS: dict[str, tuple[str, ...]] = {
    STUDENT_ROLE: SELF_BLOCK,
    STUDENT_CURATOR_ROLE: (*SELF_BLOCK, PERM_GROUPS_VIEW_CURATED),
    EMPLOYEE_ROLE: SELF_BLOCK,
    # Куратор-преподаватель работает не только со своими группами: чтобы вести
    # их, ему нужна и остальная кафедра -- её направления, группы и люди. Всё это
    # просмотр в области `unit`; ни редактирования, ни управления структурой у
    # него нет. Переписки с ботом у куратора нет намеренно: раздел «Диалоги»
    # открывает `dialogs.*`, и куратору эти коды не выдаются.
    CURATOR_ROLE: (
        *SELF_BLOCK,
        PERM_PROFILES_VIEW_UNIT,
        PERM_SUBDIVISIONS_VIEW_UNIT,
        PERM_DIRECTIONS_VIEW_UNIT,
        PERM_GROUPS_VIEW_UNIT,
        PERM_CHATS_VIEW_CURATED,
        PERM_BROADCASTS_CREATE_CURATED,
        PERM_EVENTS_VIEW_UNIT,
    ),
    DEPUTY_DEPARTMENT_HEAD_ROLE: (
        *SELF_BLOCK,
        PERM_ADMISSION_VIEW,
        *_UNIT_PEOPLE,
        *_UNIT_EVENTS,
        PERM_BROADCASTS_CREATE_UNIT,
        PERM_BROADCASTS_VIEW_UNIT,
        PERM_DIALOGS_WRITE_UNIT,
    ),
    DEPARTMENT_HEAD_ROLE: (
        *SELF_BLOCK,
        PERM_ADMISSION_VIEW,
        *_UNIT_PEOPLE,
        *_UNIT_EVENTS,
        PERM_BROADCASTS_CREATE_UNIT,
        PERM_BROADCASTS_VIEW_UNIT,
        PERM_DIALOGS_WRITE_UNIT,
    ),
    ACADEMIC_OFFICE_ROLE: (
        *SELF_BLOCK,
        PERM_ADMISSION_DATA_MANAGE,
        PERM_PROFILES_VIEW_GLOBAL,
        PERM_BROADCASTS_CREATE_GLOBAL,
        PERM_BROADCASTS_VIEW_GLOBAL,
        PERM_DIALOGS_WRITE_GLOBAL,
        PERM_AUDIT_ACTIONS_VIEW_GLOBAL,
        PERM_EVENTS_VIEW_GLOBAL,
        PERM_EVENTS_REPORTS_VIEW_GLOBAL,
    ),
    DEPUTY_DIRECTOR_ROLE: (*SELF_BLOCK, *_GLOBAL_ADMINISTRATION),
    DIRECTOR_ROLE: (*SELF_BLOCK, *_GLOBAL_ADMINISTRATION),
    ADMIN_ROLE: (PERM_SYSTEM_ADMIN,),
}


# Новые должности используют существующие области доступа; личные права могут
# дополнить эти базовые наборы без изменения роли.
ROLE_DEFAULT_PERMISSIONS.update({
    ACADEMIC_OFFICE_HEAD_ROLE: ROLE_DEFAULT_PERMISSIONS[ACADEMIC_OFFICE_ROLE],
    TEACHER_ROLE: ROLE_DEFAULT_PERMISSIONS[EMPLOYEE_ROLE],
    ENGINEER_ROLE: ROLE_DEFAULT_PERMISSIONS[EMPLOYEE_ROLE],
    LABORATORY_ASSISTANT_ROLE: ROLE_DEFAULT_PERMISSIONS[EMPLOYEE_ROLE],
    LABORATORY_HEAD_ROLE: ROLE_DEFAULT_PERMISSIONS[DEPARTMENT_HEAD_ROLE],
    DEPUTY_LABORATORY_HEAD_ROLE: ROLE_DEFAULT_PERMISSIONS[DEPUTY_DEPARTMENT_HEAD_ROLE],
})

# «Инициативный студент» новее разведения прав. Баллы копят студенты, итоги семестра
# смотрят преподаватели и руководство, а проверку достижений, настройку и выдачу
# призов ведёт дирекция. Добавки идут после копирования наборов выше: лаборатории
# наследуют кафедральный набор, но итоги студентов им не нужны.
_PROACTIVE_GLOBAL: tuple[str, ...] = (
    PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,
    PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL,
    PERM_PROACTIVE_MANAGE_GLOBAL,
    PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL,
)
_PROACTIVE_ADDITION: dict[str, tuple[str, ...]] = {
    STUDENT_ROLE: (PERM_PROACTIVE_VIEW_OWN,),
    STUDENT_CURATOR_ROLE: (PERM_PROACTIVE_VIEW_OWN,),
    TEACHER_ROLE: (),
    CURATOR_ROLE: (),
    DEPUTY_DEPARTMENT_HEAD_ROLE: (PERM_PROACTIVE_REPORTS_VIEW_UNIT, PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT),
    DEPARTMENT_HEAD_ROLE: (PERM_PROACTIVE_REPORTS_VIEW_UNIT, PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT),
    "educational_work_responsible": (PERM_PROACTIVE_REPORTS_VIEW_UNIT, PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT),
    ACADEMIC_OFFICE_ROLE: (PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,),
    ACADEMIC_OFFICE_HEAD_ROLE: (PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,),
    DEPUTY_DIRECTOR_ROLE: _PROACTIVE_GLOBAL,
    DIRECTOR_ROLE: _PROACTIVE_GLOBAL,
}
for _role, _codes in _PROACTIVE_ADDITION.items():
    ROLE_DEFAULT_PERMISSIONS[_role] = (*ROLE_DEFAULT_PERMISSIONS.get(_role, SELF_BLOCK), *_codes)

# «Наука» новее разведения прав: до неё этого домена не существовало ни у кого,
# поэтому расширение здесь ожидаемое, а не побочное. Свои статьи ведёт любой
# сотрудник; руководство кафедр и лабораторий и куратор видят и подтверждают
# статьи своего подразделения, дирекция и учебный отдел -- всего института.
# Добавки идут после копирования наборов: лаборатории получают свои явно.
_SCIENCE_ADDITION: dict[str, tuple[str, ...]] = {
    EMPLOYEE_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,),
    TEACHER_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,),
    ENGINEER_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,),
    LABORATORY_ASSISTANT_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_OWN,),
    CURATOR_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,),
    DEPUTY_DEPARTMENT_HEAD_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,),
    DEPARTMENT_HEAD_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,),
    DEPUTY_LABORATORY_HEAD_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,),
    LABORATORY_HEAD_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_UNIT,),
    ACADEMIC_OFFICE_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL,),
    ACADEMIC_OFFICE_HEAD_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL,),
    DEPUTY_DIRECTOR_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL,),
    DIRECTOR_ROLE: (PERM_SCIENCE_PUBLICATIONS_MANAGE_GLOBAL,),
}
for _role, _codes in _SCIENCE_ADDITION.items():
    ROLE_DEFAULT_PERMISSIONS[_role] = (*ROLE_DEFAULT_PERMISSIONS[_role], *_codes)

# Переписка с ботом появилась после разделения диалога и рассылки: до неё этих прав
# не существовало ни у кого, поэтому расширение доступа здесь ожидаемое, а не побочное.
# Куратора в списке нет: раздел «Диалоги» открыт руководству кафедры и выше.
_DIALOG_ADDITION: dict[str, tuple[str, ...]] = {
    DEPUTY_DEPARTMENT_HEAD_ROLE: (PERM_DIALOGS_WRITE_UNIT,),
    DEPARTMENT_HEAD_ROLE: (PERM_DIALOGS_WRITE_UNIT,),
    ACADEMIC_OFFICE_ROLE: (PERM_DIALOGS_WRITE_GLOBAL,),
    DEPUTY_DIRECTOR_ROLE: (PERM_DIALOGS_WRITE_GLOBAL,),
    DIRECTOR_ROLE: (PERM_DIALOGS_WRITE_GLOBAL,),
}


# Раздел «Мероприятия» появился позже разведения прав: до него этого домена не
# существовало ни у кого, поэтому расширение здесь ожидаемое, а не побочное.
# Куратор и рядовой сотрудник получают только просмотр своей кафедры.
_EVENTS_ADDITION: dict[str, tuple[str, ...]] = {
    CURATOR_ROLE: (PERM_EVENTS_VIEW_UNIT,),
    DEPUTY_DEPARTMENT_HEAD_ROLE: _UNIT_EVENTS,
    DEPARTMENT_HEAD_ROLE: _UNIT_EVENTS,
    ACADEMIC_OFFICE_ROLE: (
        PERM_EVENTS_VIEW_GLOBAL,
        PERM_EVENTS_REPORTS_VIEW_GLOBAL,
    ),
    DEPUTY_DIRECTOR_ROLE: _GLOBAL_EVENTS,
    DIRECTOR_ROLE: _GLOBAL_EVENTS,
}


# Раздел «Заявки» новее разведения прав. Подачу получают все через SELF_BLOCK,
# рассмотрение -- дирекция; администрации сайта его выдают личным правом.
_REQUESTS_ADDITION: dict[str, tuple[str, ...]] = {
    DEPUTY_DIRECTOR_ROLE: (PERM_REQUESTS_MANAGE_GLOBAL,),
    DIRECTOR_ROLE: (PERM_REQUESTS_MANAGE_GLOBAL,),
}


INTENTIONAL_ADDITIONS: dict[str, tuple[str, ...]] = {
    **{
        role: (
            *SELF_BLOCK,
            *_DIALOG_ADDITION.get(role, ()),
            *_EVENTS_ADDITION.get(role, ()),
            *_REQUESTS_ADDITION.get(role, ()),
            *_PROACTIVE_ADDITION.get(role, ()),
        )
        for role in ROLE_DEFAULT_PERMISSIONS
        if role != ADMIN_ROLE
    },
    # Роли до разведения прав не существовало: сравнивать её не с чем, весь набор
    # заведён осознанно.
    STUDENT_CURATOR_ROLE: (
        *SELF_BLOCK,
        PERM_GROUPS_VIEW_CURATED,
        *_PROACTIVE_ADDITION[STUDENT_CURATOR_ROLE],
    ),
    # Ввод портала в эксплуатацию всеми сотрудниками: куратор-преподаватель ведёт
    # группы не в вакууме, ему нужна своя кафедра целиком -- на просмотр.
    CURATOR_ROLE: (
        *SELF_BLOCK,
        PERM_PROFILES_VIEW_UNIT,
        PERM_SUBDIVISIONS_VIEW_UNIT,
        PERM_DIRECTIONS_VIEW_UNIT,
        PERM_GROUPS_VIEW_UNIT,
        PERM_CHATS_VIEW_CURATED,
        *_EVENTS_ADDITION[CURATOR_ROLE],
        *_PROACTIVE_ADDITION[CURATOR_ROLE],
    ),
    DEPUTY_DIRECTOR_ROLE: (
        *SELF_BLOCK,
        *_DIALOG_ADDITION[DEPUTY_DIRECTOR_ROLE],
        PERM_CHATS_MANAGE_GLOBAL,
        PERM_BOTS_MANAGE_GLOBAL,
        PERM_INTEGRATIONS_MANAGE_GLOBAL,
        PERM_SYSTEM_SETTINGS_MANAGE_GLOBAL,
        *_EVENTS_ADDITION[DEPUTY_DIRECTOR_ROLE],
        *_REQUESTS_ADDITION[DEPUTY_DIRECTOR_ROLE],
        *_PROACTIVE_ADDITION[DEPUTY_DIRECTOR_ROLE],
    ),
    DIRECTOR_ROLE: (
        *SELF_BLOCK,
        *_DIALOG_ADDITION[DIRECTOR_ROLE],
        PERM_CHATS_MANAGE_GLOBAL,
        PERM_BOTS_MANAGE_GLOBAL,
        PERM_INTEGRATIONS_MANAGE_GLOBAL,
        PERM_SYSTEM_SETTINGS_MANAGE_GLOBAL,
        *_EVENTS_ADDITION[DIRECTOR_ROLE],
        *_REQUESTS_ADDITION[DIRECTOR_ROLE],
        *_PROACTIVE_ADDITION[DIRECTOR_ROLE],
    ),
}


for _role, _codes in _SCIENCE_ADDITION.items():
    INTENTIONAL_ADDITIONS[_role] = (*INTENTIONAL_ADDITIONS.get(_role, ()), *_codes)


def prune_redundant(codes: set[str] | frozenset[str]) -> set[str]:
    best_rank: dict[tuple[str, str], int] = {}
    for code in codes:
        definition = PERMISSION_BY_CODE.get(code)
        if definition is None:
            continue
        key = (definition.resource, definition.action)
        best_rank[key] = max(best_rank.get(key, 0), definition.rank)
    kept: set[str] = set()
    for code in codes:
        definition = PERMISSION_BY_CODE.get(code)
        if definition is None:
            continue
        if definition.rank >= best_rank[(definition.resource, definition.action)]:
            kept.add(code)
    return kept
