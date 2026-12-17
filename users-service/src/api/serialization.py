from __future__ import annotations

from dataclasses import dataclass

from src.config import get_settings
from src.contact_kinds import email_kind
from src.db.models import Profile
from src.services.messenger_identity import max_profile_identity
from src.services.policy import AuthorizationContext


def avatar_url(profile: Profile) -> str | None:
    """Возвращает защищённый URL аватара с версией для сброса кэша."""
    if profile.avatar_file_id is None:
        return None
    return f"/api/users/profiles/{profile.id}/avatar?v={profile.avatar_file_id}"


def role_refs(profile: Profile) -> list[dict]:
    """Формирует ссылки на роли профиля."""
    return [
        {"id": link.role.id, "code": link.role.code, "name": link.role.name, "display_order": link.role.level}
        for link in profile.role_links
    ]


def subdivision_refs(profile: Profile) -> list[dict]:
    """Формирует ссылки на подразделения профиля."""
    return [
        {
            "id": subdivision.id,
            "name": subdivision.name,
            "type": subdivision.type,
        }
        for subdivision in profile.subdivisions
    ]


def contact_refs(profile: Profile) -> list[dict]:
    """Формирует ссылки на контакты профиля."""
    return [
        {"id": link.contact.id, "type": link.contact.type, "value": link.contact.value,
         **({"email_kind": email_kind(link.contact.type, link.contact.value)} if link.contact.type == "email" else {})}
        for link in profile.contact_links
    ]


def study_group_ref(profile: Profile) -> dict | None:
    """Формирует ссылку на учебную группу."""
    group = profile.study_group
    if group is None:
        return None
    return {"id": group.id, "title": group.title, "direction_id": group.direction_id}


@dataclass(frozen=True, slots=True)
class ProfileMask:
    """Определяет доступные вызывающему поля карточки профиля."""

    contacts: bool = False
    account: bool = False
    # Роли -- это «кто человек в институте», а не служебные данные его учётной
    # записи, и стоят они в карточке рядом с подразделениями. Раньше они шли под
    # маской `account`, то есть требовали права УПРАВЛЯТЬ учёткой: куратор с
    # `profiles.view.unit`, но без `accounts.manage.unit`, видел у коллеги по
    # кафедре пустой список и подпись «Роли не назначены». Своя маска ставит их
    # туда же, где контакты, -- под право видеть профиль.
    roles: bool = False
    technical: bool = False

    @classmethod
    def base(cls) -> "ProfileMask":
        """Формирует базовое представление объекта."""
        return cls()

    @classmethod
    def full(cls) -> "ProfileMask":
        """Возвращает маску со всеми полями для внутренних запросов."""
        return cls(contacts=True, account=True, roles=True, technical=True)


def profile_mask(context: AuthorizationContext, profile: Profile) -> ProfileMask:
    """Вычисляет видимость полей профиля для пользователя."""
    if context.is_system_admin:
        return ProfileMask.full()
    is_self = context.profile_id is not None and context.profile_id == profile.id
    return ProfileMask(
        contacts=is_self or context.can_view_profile(profile),
        account=is_self or context.can_manage_account(profile),
        roles=is_self or context.can_view_profile(profile),
        technical=False,
    )


def serialize_profile(
    profile: Profile,
    mask: ProfileMask | None = None,
    context: AuthorizationContext | None = None,
) -> dict:
    """Сериализует профиль, скрывая недоступные поля без изменения схемы ответа."""
    mask = mask or ProfileMask.full()
    account = profile.account if mask.account else None
    # Временное сокрытие персональных данных (USERS_HIDE_PERSONAL_FIELDS). Оно
    # сильнее любой маски для контактов и личного номера, даже в
    # собственном профиле, потому что убирает данные не по правам, а целиком.
    personal = not get_settings().hide_personal_fields
    return {
        "id": profile.id,
        "surname": profile.surname,
        "first_name": profile.first_name,
        "patronymic": profile.patronymic,
        "full_name": profile.full_name,
        "is_active": profile.is_active,
        "avatar_url": avatar_url(profile),
        "highest_role": profile.highest_role,
        "subdivisions": subdivision_refs(profile),
        "subdivision_ids": profile.subdivision_ids,
        "study_group_id": profile.study_group_id,
        "study_group": study_group_ref(profile),
        "current_study_groups": [
            {"id": link.study_group.id, "title": link.study_group.title,
             "direction_id": link.study_group.direction_id,
             "subdivision_id": link.study_group.effective_subdivision_id}
            for link in profile.broadcast_enrollments
            if profile.broadcast_education_allowed is True and link.study_group is not None
        ],
        "contacts": contact_refs(profile) if mask.contacts and personal else [],
        # Флаг описывает права, а не временное сокрытие: он по-прежнему честно
        # говорит, видны ли вызывающему личные данные человека, и обслуживает
        # `funding_type`, который под сокрытие не попал.
        "contacts_visible": mask.contacts,
        # Дата рождения, личный номер и вид затрат приходят из учебных ведомостей и
        # закрыты той же маской, что и контакты: `contacts` здесь означает «личные
        # данные человека», а не только способы связи с ним. Куратору эти поля видны
        # по своим студентам — ему они и нужны, — а посторонним нет. Флага у них
        # своего нет: пустые значения от скрытых отличает всё тот же
        # `contacts_visible`.
        #
        # Поверх маски лежит `personal`: пока персональные данные скрыты, контакты
        # и личный номер пусты у всех. Дата рождения отдельно разрешена для
        # поздравлений, но по-прежнему требует объектной маски. Вид затрат
        # в сокрытие не входит
        # и остаётся под одной лишь маской.
        "birth_date": profile.birth_date.isoformat()
        if mask.contacts and profile.birth_date
        else None,
        # Birthday disclosure still follows object permissions. The temporary
        # global contact-hiding switch continues to hide every other PII field.
        "birthday_greetings_enabled": (profile.birthday_greetings_enabled is not False)
        if mask.contacts else None,
        "can_edit_birthday_greetings": bool(mask.contacts and context is not None
            and context.is_active and (context.profile_id == profile.id
                or context.can_update_profile(profile))),
        "personal_number": profile.personal_number
        if mask.contacts and personal
        else "",
        "funding_type": profile.funding_type if mask.contacts else "",
        # Личная папка — рабочий ресурс самого человека, а не способ связи с ним,
        # поэтому она под маской account (себе и тем, кто управляет этой учётной
        # записью), а не под более широкой contacts.
        "personal_folder_url": profile.personal_folder_url if mask.account else "",
        "roles": role_refs(profile) if mask.roles else [],
        # Признак «роли скрыты по правам», а не «ролей нет»: пустой список сам по
        # себе эти два случая не различает, и карточка показывала «Роли не
        # назначены» там, где их просто не отдали.
        "roles_visible": mask.roles,
        # Эффективные права остаются под `account`: это административная
        # информация об учётной записи, а не сведения о человеке.
        "permissions": profile.permission_codes if mask.account else [],
        "has_account": (account is not None) if mask.account else None,
        "username": account.username if account is not None else None,
        "account_active": account.is_active if account is not None else None,
        # Последний заход на сайт — сведение об учётной записи, а не о человеке,
        # поэтому идёт под маской account: себе и тем, кто этой учёткой управляет.
        # Под сокрытие персональных данных не попадает: это служебная активность,
        # а не личные данные из учебных ведомостей.
        "last_login_at": (
            account.last_login_at.isoformat()
            if account is not None and account.last_login_at is not None
            else None
        ),
        "account_visible": mask.account,
        "has_max_binding": (profile.max_user_id is not None) if mask.account else None,
        # ID и подпись не раскрываются: фронтенду достаточно признака действия.
        # Признак сразу учитывает права смотрящего: область у ссылки своя
        # (`broadcasts.create`, от куратора-преподавателя и выше), и куратору
        # доступны только его студенты -- по курируемым группам, которых
        # фронтенд не знает. Без контекста (внутренние вызовы) остаётся признак
        # наличия самого профиля MAX.
        "max_profile_available": max_profile_identity(profile) is not None
        and (context is None or context.can_link_max_profile(profile)),
        "has_telegram_binding": (profile.telegram_user_id is not None)
        if mask.account
        else None,
        # BIGINT нельзя безопасно отдавать браузеру JSON-числом: значения больше
        # 2**53 - 1 JavaScript округляет. Десятичная строка сохраняет ID без потерь.
        "max_user_id": str(profile.max_user_id)
        if mask.technical and profile.max_user_id is not None
        else None,
        "telegram_user_id": str(profile.telegram_user_id)
        if mask.technical and profile.telegram_user_id is not None
        else None,
        "technical_visible": mask.technical,
        # Право на правку считает бэкенд: у руководителя кафедры оно упирается не
        # только в подразделение, но и в ранг ролей, а этого фронтенд знать не
        # может. Без контекста (внутренние вызовы) признак не выставляется.
        "can_edit": (
            context.can_update_profile(profile) if context is not None else None
        ),
    }
