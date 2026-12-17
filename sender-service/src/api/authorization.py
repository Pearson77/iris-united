"""Проверяет объектные права на рассылки, чаты и повторения."""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

# Коды прав, проверяемые sender-service.
PERM_SYSTEM_ADMIN = "system.admin"

PERM_BROADCASTS_VIEW_OWN = "broadcasts.view.own"
PERM_BROADCASTS_MANAGE_OWN = "broadcasts.manage.own"
PERM_BROADCASTS_VIEW_UNIT = "broadcasts.view.unit"
PERM_BROADCASTS_MANAGE_UNIT = "broadcasts.manage.unit"
PERM_BROADCASTS_VIEW_GLOBAL = "broadcasts.view.global"
PERM_BROADCASTS_MANAGE_GLOBAL = "broadcasts.manage.global"
PERM_BROADCASTS_CREATE_CURATED = "broadcasts.create.curated"
PERM_BROADCASTS_CREATE_UNIT = "broadcasts.create.unit"
PERM_BROADCASTS_CREATE_GLOBAL = "broadcasts.create.global"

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

PERM_BOTS_MANAGE_GLOBAL = "bots.manage.global"

# Опрос за баллы «Инициативного студента» создаёт тот, кто и так начисляет баллы
# вручную: рассылка с опросом раздаёт их сразу всей аудитории.
PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL = "proactive.achievements.review.global"
PERM_PROACTIVE_MANAGE_GLOBAL = "proactive.manage.global"
SURVEY_POINTS_CODES: frozenset[str] = frozenset(
    {
        PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL,
        PERM_PROACTIVE_MANAGE_GLOBAL,
        PERM_SYSTEM_ADMIN,
    }
)


PERM_PROFILES_UPDATE_UNIT = "profiles.update.unit"
PERM_PROFILES_UPDATE_GLOBAL = "profiles.update.global"

PERM_ACCOUNTS_MANAGE_UNIT = "accounts.manage.unit"
PERM_ACCOUNTS_MANAGE_GLOBAL = "accounts.manage.global"


# Заявки на регистрацию. Смотреть их может тот, кто вообще работает с людьми, а
# решать -- только глобальное право: одобрение заводит профиль и выдаёт роль
# «Студент», то есть создаёт человека в системе. Ограничить это областью
# подразделения нечем -- у заявки нет ни подразделения, ни группы, пока их не
# назначил администратор.
REGISTRATION_REQUEST_VIEW_CODES: frozenset[str] = frozenset(
    {
        PERM_PROFILES_UPDATE_UNIT,
        PERM_PROFILES_UPDATE_GLOBAL,
        PERM_ACCOUNTS_MANAGE_UNIT,
        PERM_ACCOUNTS_MANAGE_GLOBAL,
    }
)

REGISTRATION_REQUEST_DECIDE_CODES: frozenset[str] = frozenset(
    {PERM_ACCOUNTS_MANAGE_GLOBAL, PERM_PROFILES_UPDATE_GLOBAL}
)


# per object.
BROADCAST_SECTION_CODES: frozenset[str] = frozenset(
    {
        PERM_BROADCASTS_VIEW_OWN,
        PERM_BROADCASTS_MANAGE_OWN,
        PERM_BROADCASTS_VIEW_UNIT,
        PERM_BROADCASTS_MANAGE_UNIT,
        PERM_BROADCASTS_VIEW_GLOBAL,
        PERM_BROADCASTS_MANAGE_GLOBAL,
        PERM_BROADCASTS_CREATE_CURATED,
        PERM_BROADCASTS_CREATE_UNIT,
        PERM_BROADCASTS_CREATE_GLOBAL,
        PERM_SYSTEM_ADMIN,
    }
)

# Диалоги видны по собеседнику, а не по автору сообщения: куратор ведёт переписку
# со студентами своих групп, руководство кафедры -- со всеми её людьми. Поэтому у
# них свои коды, а не переиспользованные broadcasts.*.
DIALOG_SECTION_CODES: frozenset[str] = frozenset(
    {
        PERM_DIALOGS_VIEW_CURATED,
        PERM_DIALOGS_WRITE_CURATED,
        PERM_DIALOGS_VIEW_UNIT,
        PERM_DIALOGS_WRITE_UNIT,
        PERM_DIALOGS_VIEW_GLOBAL,
        PERM_DIALOGS_WRITE_GLOBAL,
        PERM_SYSTEM_ADMIN,
    }
)

# Ссылка на профиль в MAX разделу переписки не принадлежит: её берут и там, где
# «Диалогов» нет. Право обратиться к человеку -- достаточное основание найти его
# в мессенджере, поэтому к кодам переписки добавлены коды создания рассылок.
PROFILE_LINK_CODES: frozenset[str] = frozenset(
    {
        PERM_DIALOGS_WRITE_CURATED,
        PERM_DIALOGS_WRITE_UNIT,
        PERM_DIALOGS_WRITE_GLOBAL,
        PERM_BROADCASTS_CREATE_CURATED,
        PERM_BROADCASTS_CREATE_UNIT,
        PERM_BROADCASTS_CREATE_GLOBAL,
        PERM_SYSTEM_ADMIN,
    }
)

CHAT_SECTION_CODES: frozenset[str] = frozenset(
    {
        PERM_CHATS_VIEW_CURATED,
        PERM_CHATS_VIEW_UNIT,
        PERM_CHATS_MANAGE_UNIT,
        PERM_CHATS_VIEW_GLOBAL,
        PERM_CHATS_MANAGE_GLOBAL,
        PERM_SYSTEM_ADMIN,
    }
)

SCOPE_NONE = ""
SCOPE_OWN = "own"
SCOPE_CURATED = "curated"
SCOPE_UNIT = "unit"
SCOPE_GLOBAL = "global"


def permissions_from_request(request: Request) -> set[str]:
    raw = request.headers.get("x-user-permissions", "")
    return {code.strip() for code in raw.split(",") if code.strip()}


def actor_id_from_request(request: Request) -> int | None:
    """Извлекает идентификатор пользователя из запроса."""
    raw = request.headers.get("x-user-id")
    if raw is None:
        return None
    try:
        value=int(raw)
        return value if 0 < value <= 2**31-1 else None
    except (TypeError, ValueError):
        return None


@dataclass(slots=True)
class SenderContext:

    actor_id: int | None
    permissions: set[str] = field(default_factory=set)
    subdivision_ids: set[int] = field(default_factory=set)
    curated_group_ids: set[int] = field(default_factory=set)
    dialog_student_only: bool = False
    dialog_subdivision_ids: set[int] = field(default_factory=set)

    @property
    def is_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permissions

    def has(self, *codes: str) -> bool:
        return bool(self.permissions.intersection(codes))

    @property
    def can_reach_broadcasts(self) -> bool:
        return bool(self.permissions & BROADCAST_SECTION_CODES)

    @property
    def can_award_survey_points(self) -> bool:
        return bool(self.permissions & SURVEY_POINTS_CODES)

    # -- scopes -----------------------------------------------------------------------
    #

    @property
    def view_scope(self) -> str:
        """Возвращает область просмотра данных."""
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_BROADCASTS_VIEW_GLOBAL, PERM_BROADCASTS_MANAGE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_BROADCASTS_VIEW_UNIT, PERM_BROADCASTS_MANAGE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_BROADCASTS_VIEW_OWN, PERM_BROADCASTS_MANAGE_OWN):
            return SCOPE_OWN
        return SCOPE_NONE

    @property
    def manage_scope(self) -> str:
        """Возвращает область управления данными."""
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_BROADCASTS_MANAGE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_BROADCASTS_MANAGE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_BROADCASTS_MANAGE_OWN):
            return SCOPE_OWN
        return SCOPE_NONE

    @property
    def create_scope(self) -> str:
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_BROADCASTS_CREATE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_BROADCASTS_CREATE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_BROADCASTS_CREATE_CURATED):
            return SCOPE_CURATED
        return SCOPE_NONE

    @property
    def can_reach_dialogs(self) -> bool:
        return bool(self.permissions & DIALOG_SECTION_CODES)

    @property
    def dialog_view_scope(self) -> str:
        """Возвращает область просмотра переписки с ботом."""
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_DIALOGS_VIEW_GLOBAL, PERM_DIALOGS_WRITE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_DIALOGS_VIEW_UNIT, PERM_DIALOGS_WRITE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_DIALOGS_VIEW_CURATED, PERM_DIALOGS_WRITE_CURATED):
            return SCOPE_CURATED
        return SCOPE_NONE

    @property
    def dialog_write_scope(self) -> str:
        """Возвращает область, в которой можно отвечать от лица бота."""
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_DIALOGS_WRITE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_DIALOGS_WRITE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_DIALOGS_WRITE_CURATED):
            return SCOPE_CURATED
        return SCOPE_NONE

    def _dialog_matches(self, scope: str, dialog: dict, *, dialog_only=False) -> bool:
        """Проверяет, попадает ли собеседник в область доступа.

        Тред незарегистрированного человека не принадлежит ни группе, ни
        подразделению, поэтому доступен только глобальной области -- иначе он был
        бы виден всем подряд.
        """
        if dialog_only and self.dialog_student_only:
            if scope == SCOPE_NONE or dialog.get('counterpart_kind') != 'student' or type(dialog.get('study_group_id'))is not int or dialog['study_group_id']<=0:
                return False
            return bool(_dialog_subdivision_ids(dialog)&self.dialog_subdivision_ids)
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_NONE:
            return False
        subdivision_ids = _dialog_subdivision_ids(dialog)
        if scope == SCOPE_UNIT and subdivision_ids & self.subdivision_ids:
            return True
        group_id = dialog.get("study_group_id")
        if isinstance(group_id, int) and group_id in self.curated_group_ids:
            return True
        return False

    def can_view_dialog(self, dialog: dict) -> bool:
        return self._dialog_matches(self.dialog_view_scope, dialog,dialog_only=True)

    def can_write_dialog(self, dialog: dict) -> bool:
        return self._dialog_matches(self.dialog_write_scope, dialog,dialog_only=True)

    @property
    def profile_link_scope(self) -> str:
        """Возвращает область, в которой можно запросить ссылку на профиль в MAX.

        Ссылка -- не переписка от лица бота, а способ найти человека в
        мессенджере, поэтому область у неё своя: раздел «Диалоги» начинается с
        зам. заведующего, а ссылка нужна и куратору-преподавателю. Границу
        задаёт область обращения к людям -- `broadcasts.create`; у кого шире
        область переписки, тот берёт её.
        """
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_DIALOGS_WRITE_GLOBAL, PERM_BROADCASTS_CREATE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_DIALOGS_WRITE_UNIT, PERM_BROADCASTS_CREATE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_DIALOGS_WRITE_CURATED, PERM_BROADCASTS_CREATE_CURATED):
            return SCOPE_CURATED
        return SCOPE_NONE

    def can_link_profile(self, profile: dict) -> bool:
        """Проверяет доступ к ссылке на профиль конкретного человека."""
        return self._dialog_matches(self.profile_link_scope, profile)

    def dialog_capabilities(self, dialog: dict) -> dict[str, bool]:
        can_view = self.can_view_dialog(dialog)
        return {
            "can_view": can_view,
            "can_write": can_view and self.can_write_dialog(dialog),
        }

    @property
    def chat_view_scope(self) -> str:
        """Возвращает область просмотра чатов."""
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_CHATS_VIEW_GLOBAL, PERM_CHATS_MANAGE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_CHATS_VIEW_UNIT, PERM_CHATS_MANAGE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_CHATS_VIEW_CURATED):
            return SCOPE_CURATED
        return SCOPE_NONE

    def can_view_chat(self, chat: dict, subdivision_id: int | None) -> bool:
        """Проверяет доступ к беседе.

        Подразделение чата приходит снаружи: сам он знает только учебную группу,
        а её кафедра живёт в users-service. Беседа без группы не принадлежит ни
        кафедре, ни куратору, поэтому доступна только глобальной области -- иначе
        она была бы видна всем подряд, как и тред незарегистрированного человека.
        """
        scope = self.chat_view_scope
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_NONE:
            return False
        if scope == SCOPE_UNIT and subdivision_id in self.subdivision_ids:
            return True
        # Кураторство не поглощается кафедрой: заведующий может вести группу
        # соседней кафедры, и её беседа область `unit` не проходит. Права
        # приходят уже раскрытыми по `implies`, поэтому `chats.view.curated`
        # есть и у того, кому выдан `chats.view.unit`.
        if PERM_CHATS_VIEW_CURATED in self.permissions:
            group_id = chat.get("study_group_id")
            return isinstance(group_id, int) and group_id in self.curated_group_ids
        return False

    @property
    def chat_manage_scope(self) -> str:
        """Возвращает область управления чатами."""
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_CHATS_MANAGE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_CHATS_MANAGE_UNIT):
            return SCOPE_UNIT
        return SCOPE_NONE

    def _matches(
        self, scope: str, owner_id: int | None, subdivision_ids: set[int]
    ) -> bool:
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_UNIT:
            if (
                owner_id is not None
                and self.actor_id is not None
                and owner_id == self.actor_id
            ):
                return True
            return bool(subdivision_ids & self.subdivision_ids)
        if scope == SCOPE_OWN:
            return (
                owner_id is not None
                and self.actor_id is not None
                and owner_id == self.actor_id
            )
        return False

    def can_view_broadcast(self, broadcast: dict, author_level: int = 0) -> bool:
        if not self._matches(
            self.view_scope, _owner_id(broadcast), _subdivision_ids(broadcast)
        ):
            return False
        return self.passes_author_rank(broadcast, author_level)

    def passes_author_rank(self, broadcast: dict, author_level: int) -> bool:
        """Отсекает институтские рассылки дирекции у руководства кафедры.

        Своя рассылка видна всегда. Правило работает только в области
        подразделения: глобальный читатель видит всё, а автор области `own` и так
        смотрит лишь на себя.
        """
        if self.view_scope != SCOPE_UNIT:
            return True
        owner_id = _owner_id(broadcast)
        if owner_id is not None and owner_id == self.actor_id:
            return True
        if author_level < TOP_MANAGEMENT_ROLE_LEVEL:
            return True
        return audience_limited_to_units(broadcast, self.subdivision_ids)

    def can_manage_broadcast(self, broadcast: dict) -> bool:
        return self._matches(
            self.manage_scope, _owner_id(broadcast), _subdivision_ids(broadcast)
        )

    def broadcast_capabilities(
        self, broadcast: dict, author_level: int = 0
    ) -> dict[str, bool]:
        can_view = self.can_view_broadcast(broadcast, author_level)
        can_manage = self.can_manage_broadcast(broadcast)
        status = str(broadcast.get("status") or "")
        editable = status in {
            "draft",
            "scheduled",
            "queued",
            "failed",
        }
        sent = status in {"sent", "partial_failed"}
        return {
            "can_view": can_view,
            "can_edit": can_manage and editable,
            "can_delete": can_manage,
            "can_send": can_manage and editable,
            "can_cancel": can_manage and status in {"scheduled", "queued"},
            "can_duplicate": can_manage,
            "can_export": can_view,
            "can_edit_sent_message": can_manage and sent,
        }


# Ранг «зам. директора» из справочника ролей users-service (`Role.level`).
# Рассылки дирекции не должны заполнять список руководству кафедры: до него
# доходят только те, что адресованы самой кафедре.
TOP_MANAGEMENT_ROLE_LEVEL = 59

# Типы аудитории, охватывающие институт целиком. Ни один из них не «ограничен
# кафедрой», даже если рассылка приколота к подразделению автора.
INSTITUTE_WIDE_TARGETS: frozenset[str] = frozenset(
    {"all", "all_students", "all_employees", "role", "all_entrants"}
)


def _target_items(broadcast: dict) -> list[dict]:
    targets = broadcast.get("targets")
    return [item for item in targets if isinstance(item, dict)] if isinstance(targets, list) else []


def audience_limited_to_units(broadcast: dict, subdivision_ids: set[int]) -> bool:
    """Сообщает, укладывается ли аудитория рассылки в указанные подразделения.

    Аудитория без целей вообще и аудитория институтского охвата -- нет. Явно
    названные кафедры должны все попадать в область смотрящего. Узкая аудитория
    (люди, группы, направления, курсы, чаты) кафедрой не названа, но и институт
    целиком не охватывает: до смотрящего такая рассылка дошла привязкой к
    подразделению, и прятать её незачем.
    """
    items = _target_items(broadcast)
    if not items:
        return False
    if {str(item.get("type") or "") for item in items} & INSTITUTE_WIDE_TARGETS:
        return False
    departments = {
        int(value)
        for item in items
        if item.get("type") == "department"
        for value in (item.get("ids") or [])
        if isinstance(value, int)
    }
    return departments.issubset(subdivision_ids) if departments else True


def _dialog_subdivision_ids(dialog: dict) -> set[int]:
    """Возвращает подразделения собеседника из снимка диалога."""
    counterpart = dialog.get("counterpart")
    ids = dialog.get("subdivision_ids")
    if ids is None and isinstance(counterpart, dict):
        ids = counterpart.get("subdivision_ids")
    if isinstance(ids, (list, tuple, set)):
        return {int(value) for value in ids if isinstance(value, int)}
    return set()


def _owner_id(broadcast: dict) -> int | None:
    value = broadcast.get("created_by_id")
    return int(value) if isinstance(value, int) else None


def _subdivision_ids(broadcast: dict) -> set[int]:
    """Возвращает идентификаторы подразделений."""
    ids = broadcast.get("subdivision_ids")
    if isinstance(ids, (list, tuple, set)):
        resolved = {int(value) for value in ids if isinstance(value, int)}
        if resolved:
            return resolved
    author_subdivision = broadcast.get("author_subdivision_id")
    return {int(author_subdivision)} if isinstance(author_subdivision, int) else set()


def dialog_forbidden(
    detail: str = "Эта переписка вне вашей зоны доступа",
) -> HTTPException:
    """Формирует ответ о недоступной переписке."""
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def forbidden(detail: str = "Рассылка вне вашей зоны доступа") -> HTTPException:
    """Формирует ответ о недостаточных правах."""
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def unauthorized(detail: str = "Требуется авторизация") -> HTTPException:
    """Формирует ответ для неавторизованного запроса."""
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)
