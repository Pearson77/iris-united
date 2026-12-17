from __future__ import annotations
from sqlalchemy import select

from datetime import date
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, StrictBool, ValidationInfo, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    get_authorization_context,
    get_current_identity,
    get_db_session,
    require_permission,
    require_scope,
)
from src.api.serialization import ProfileMask, profile_mask, serialize_profile
from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.security import hash_password
from src.db.models import CONTACT_TYPES, FUNDING_TYPES, Profile
from src.permissions.catalog import (
    PERM_AUDIT_ACTIONS_VIEW_GLOBAL, PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL,
    PERMISSION_BY_CODE, closure,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import (
    KIND_STAFF,
    KIND_STUDENT,
    SORT_FULL_NAME,
    SORT_GROUP,
    SORT_POSITION,
    ProfileQuery,
    ProfileRepository,
)
from src.repositories.role_repository import LastAdminError, RoleRepository
from src.repositories.structure_repository import (
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.repositories.survey_repository import SurveyRepository
from src.resources import student_survey
from src.services.account_reset import (
    MAX_PASSWORD_RESET,
    IssuedCredentials,
    reset_accounts,
)
from src.services.auth_service import VerifiedIdentity
from src.services.contact_validation import normalize_contact_value
from src.services.dialog_notifier import notify_dialog_binding_changes
from src.services.policy import (
    ACT_ASSIGN,
    ACT_MANAGE,
    ACT_UPDATE,
    ACT_VIEW,
    RES_ACCOUNTS,
    RES_MEMBERSHIPS,
    RES_PROFILES,
    RES_ROLES,
    AuthorizationContext,
    list_filter,
    personal_fields_hidden,
)
from src.services.profile_export import (
    EXPORT_FIELDS,
    TECHNICAL_EXPORT_FIELDS,
    ProfileExportKind,
    build_profile_export,
    profile_matches_export_kind,
)
from src.services.session_cleanup import invalidate_account_sessions

# Четыре независимые области имеют отдельные права:
#
#   /profiles                      -- профиль и контакты;
#   /profiles/{id}/account         -- учётная запись;
#   /profiles/{id}/subdivisions/*  -- связи с подразделениями;
#   /profiles/{id}/roles           -- роли доступа.
#
# Эндпоинты не принимают поля из других областей.
router = APIRouter(prefix="/profiles", tags=["profiles"])


class ContactInput(BaseModel):
    """Описывает проверенный контакт профиля."""

    type: str = Field(max_length=32)
    value: str = Field(min_length=1, max_length=255)

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in CONTACT_TYPES:
            raise ValueError(f"unknown contact type '{v}'")
        return v

    @field_validator("value")
    @classmethod
    def _trim_value(cls, v: str, info: ValidationInfo) -> str:
        return normalize_contact_value(str(info.data.get("type") or ""), v)


def _validate_funding_type(value: str) -> str:
    """Проверяет вид затрат: пусто или один из кодов `FUNDING_TYPES`."""
    value = value.strip()
    if value and value not in FUNDING_TYPES:
        raise ValueError(f"unknown funding type '{value}'")
    return value


def _validate_folder_url(value: str) -> str:
    """Проверяет ссылку на личную папку: пусто или абсолютный http(s)-адрес."""
    value = value.strip()
    if not value:
        return ""
    if not value.startswith(("http://", "https://")):
        raise ValueError("ссылка должна начинаться с http:// или https://")
    return value


class ProfileCreate(BaseModel):
    surname: str = Field(default="", max_length=255)
    first_name: str = Field(default="", max_length=255)
    patronymic: str = Field(default="", max_length=255)
    full_name: str = Field(default="", max_length=512)
    role_ids: list[int] = Field(default_factory=list)
    subdivision_ids: list[int] = Field(default_factory=list)
    contacts: list[ContactInput] = Field(default_factory=list)
    study_group_id: int | None = None
    personal_folder_url: str = Field(default="", max_length=512)
    # Данные обучающегося из учебных ведомостей. У сотрудника они пусты.
    birth_date: date | None = None
    personal_number: str = Field(default="", max_length=32)
    funding_type: str = Field(default="", max_length=16)
    is_active: bool = True

    @field_validator("personal_folder_url")
    @classmethod
    def _folder_url(cls, v: str) -> str:
        return _validate_folder_url(v)

    @field_validator("personal_number")
    @classmethod
    def _number(cls, v: str) -> str:
        return v.strip()

    @field_validator("funding_type")
    @classmethod
    def _funding(cls, v: str) -> str:
        return _validate_funding_type(v)


class ProfileUpdate(BaseModel):

    surname: str | None = Field(default=None, max_length=255)
    first_name: str | None = Field(default=None, max_length=255)
    patronymic: str | None = Field(default=None, max_length=255)
    full_name: str | None = Field(default=None, max_length=512)
    contacts: list[ContactInput] | None = None
    study_group_id: int | None = None
    # Пустая строка стирает ссылку; отсутствие поля сохраняет текущую.
    personal_folder_url: str | None = Field(default=None, max_length=512)
    # У даты рождения пустой строки нет, поэтому «стереть» и «не трогать» здесь
    # различаются не значением, а тем, пришло ли поле вообще (`model_fields_set`).
    birth_date: date | None = None
    # Пустая строка стирает значение; отсутствие поля сохраняет текущее.
    personal_number: str | None = Field(default=None, max_length=32)
    funding_type: str | None = Field(default=None, max_length=16)
    is_active: bool | None = None

    @field_validator("personal_folder_url")
    @classmethod
    def _folder_url(cls, v: str | None) -> str | None:
        return None if v is None else _validate_folder_url(v)

    @field_validator("personal_number")
    @classmethod
    def _number(cls, v: str | None) -> str | None:
        return None if v is None else v.strip()

    @field_validator("funding_type")
    @classmethod
    def _funding(cls, v: str | None) -> str | None:
        return None if v is None else _validate_funding_type(v)


class ProfileRolesUpdate(BaseModel):
    role_ids: list[int] = Field(default_factory=list)


class ProfilePermissionsUpdate(BaseModel):
    permissions: list[str] = Field(max_length=500)
    # Отсутствие поля сохраняет запреты при обращении старого клиента.
    denied_permissions: list[str] | None = Field(default=None, max_length=500)


def _permission_payload(profile: Profile) -> dict:
    inherited = closure({code for role in profile.roles for code in role.permission_codes})
    return {
        "direct_permissions": sorted(profile.direct_permissions or []),
        "denied_permissions": sorted(profile.denied_permissions or []),
        "inherited_permissions": sorted(inherited),
        "effective_permissions": profile.permission_codes,
    }


@router.get("/{profile_id}/permissions")
async def get_profile_permissions(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(require_permission(PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL)),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    if PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL not in context.permissions:
        raise _forbidden("Недостаточно прав для настройки личных разрешений")
    profile = await _load_for(session, context, profile_id, RES_ACCOUNTS, ACT_MANAGE)
    return _permission_payload(profile)


@router.put("/{profile_id}/permissions")
async def set_profile_permissions(
    profile_id: int,
    body: ProfilePermissionsUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(require_permission(PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL)),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    # Проверка нужна и здесь: внутренние вызовы используют ту же границу доступа.
    if PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL not in context.permissions:
        raise _forbidden("Недостаточно прав для настройки личных разрешений")
    profile = await _load_for(session, context, profile_id, RES_ACCOUNTS, ACT_MANAGE)
    codes = sorted(set(body.permissions))
    denied = sorted(set(
        body.denied_permissions if body.denied_permissions is not None
        else profile.denied_permissions or []
    ))
    invalid = sorted(
        code for code in set(codes) | set(denied)
        if code not in PERMISSION_BY_CODE or PERMISSION_BY_CODE[code].internal
    )
    if invalid:
        raise HTTPException(status_code=400, detail="Недопустимые разрешения: " + ", ".join(invalid))
    if set(codes) & set(denied):
        raise HTTPException(status_code=400, detail="Одно право нельзя одновременно разрешить и запретить")
    if denied:
        try:
            await RoleRepository(session).ensure_admin_remains(excluding_profile_id=profile.id)
        except LastAdminError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    before = sorted(profile.direct_permissions or [])
    denied_before = sorted(profile.denied_permissions or [])
    profile.direct_permissions = codes
    profile.denied_permissions = denied
    await session.commit()
    get_app_logger().action(
        actor_type="admin", actor_id=identity.user_id, actor_name=identity.username,
        action="update", entity_type="profile_permissions", entity_id=profile.id,
        summary=f"Изменены личные права: {profile.full_name}",
        details_json={"before": before, "after": codes,
                      "denied_before": denied_before, "denied_after": denied,
                      "denied_added": sorted(set(denied) - set(denied_before)),
                      "denied_removed": sorted(set(denied_before) - set(denied)),
                      "added": sorted(set(codes) - set(before)),
                      "removed": sorted(set(before) - set(codes))},
    )
    return _permission_payload(profile)


class MessengerBindingUpdate(BaseModel):

    # PostgreSQL BIGINT — знаковый int64. Строковые JSON-значения также принимаются,
    # чтобы браузер не преобразовывал и не округлял ID через JavaScript Number.
    max_user_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    telegram_user_id: int | None = Field(default=None, gt=0, le=2**63 - 1)


class ProfileAccountCreate(BaseModel):
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=255)
    is_active: bool = True


class ProfileAccountUpdate(BaseModel):
    username: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=255)
    is_active: bool | None = None


class ProfileExportFilters(BaseModel):
    """Те же условия, что и у списка. Выгружается всё, что под них подходит.

    Появились вместе с серверной пагинацией: до неё клиент присылал готовый
    список `profile_ids` — id всех отфильтрованных строк, которые у него и так
    были в памяти. Теперь у него на руках только текущая страница, и «выгрузить
    всё, что нашёл фильтр» может собрать лишь сам сервер.
    """

    # Одно значение (как присылал прежний фронтенд) или список: фильтры
    # таблицы допускают множественный выбор.
    role: str | list[str] | None = None
    subdivision_id: int | list[int] | None = None
    study_group_id: int | list[int] | None = None
    direction_id: int | list[int] | None = None
    funding_type: str | list[str] | None = None
    curated: bool = False
    search: str = ""
    sort: str = SORT_FULL_NAME
    order: str = "asc"


class ProfileExportRequest(BaseModel):
    kind: ProfileExportKind
    fields: list[str] = Field(min_length=1, max_length=30)
    # Ровно одно из двух. `profile_ids` остаётся для выгрузки точечной выборки
    # (отмеченные строки), `filters` выгружает всё, что нашёл фильтр.
    profile_ids: list[int] | None = Field(default=None, max_length=10_000)
    filters: ProfileExportFilters | None = None
    # Сбросить пароли выгружаемых сотрудников и добавить их в файл. Поле
    # необязательное: старый закэшированный бандл фронтенда его не присылает и
    # работает как раньше.
    reset_passwords: bool = False

    @field_validator("fields", "profile_ids")
    @classmethod
    def _unique_items(cls, values: list | None) -> list | None:
        if values is not None and len(values) != len(set(values)):
            raise ValueError("значения не должны повторяться")
        return values

    @model_validator(mode="after")
    def _exactly_one_selection(self) -> "ProfileExportRequest":
        if bool(self.profile_ids) == (self.filters is not None):
            raise ValueError("укажите либо profile_ids, либо filters")
        return self


def _compose_full_name(surname: str, first_name: str, patronymic: str) -> str:
    return " ".join(part for part in (surname, first_name, patronymic) if part).strip()


def _contact_pairs(contacts: list[ContactInput]) -> list[tuple[str, str]]:
    return [(c.type, c.value) for c in contacts]


# Поля персональных данных намеренно остались в `ProfileCreate`/`ProfileUpdate` --
# старый закэшированный бандл фронтенда не должен получать 422, -- но при включённом
# сокрытии их значения игнорируются. Само правило общее с ботом, поэтому живёт в
# `services/policy.py`.
_personal_fields_hidden = personal_fields_hidden


def _forbidden(detail: str = "Профиль вне вашей зоны доступа") -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def _load_profile(session: AsyncSession, profile_id: int) -> Profile:
    profile = await ProfileRepository(session).get_by_id(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Профиль не найден")
    return profile


async def _load_for(
    session: AsyncSession,
    context: AuthorizationContext,
    profile_id: int,
    resource: str,
    action: str,
) -> Profile:
    profile = await _load_profile(session, profile_id)
    if not context.allows_profile(profile, resource, action):
        raise _forbidden()
    return profile


async def _check_assignable_roles(
    session: AsyncSession, context: AuthorizationContext, role_ids: list[int]
) -> list:
    roles = await RoleRepository(session).get_by_ids(role_ids)
    if len(roles) != len(set(role_ids)):
        raise HTTPException(status_code=400, detail="Указана несуществующая роль")
    if not context.is_system_admin:
        for role in roles:
            if role.grants_system_admin:
                raise _forbidden(
                    "Роль администратора назначается только администратором"
                )
        # Назначать можно только роли ниже собственной. Глобальный распорядитель
        # ролей (зам. директора и директор) под это правило не подпадает: у него
        # нет вышестоящей кафедры, а без исключения директор не смог бы завести
        # себе замену. Ограничение адресовано руководству кафедры.
        if not context.is_global(RES_ROLES, ACT_ASSIGN):
            too_high = sorted(
                role.name or role.code
                for role in roles
                if role.level >= context.role_level
            )
            if too_high:
                raise _forbidden(
                    "Назначать можно только роли ниже вашей: "
                    + ", ".join(too_high)
                )
    return roles


async def _validate_subdivisions(
    session: AsyncSession, context: AuthorizationContext, subdivision_ids: list[int]
) -> None:
    if not subdivision_ids:
        return
    subdivisions = await SubdivisionRepository(session).get_by_ids(subdivision_ids)
    if len(subdivisions) != len(set(subdivision_ids)):
        raise HTTPException(
            status_code=400, detail="Указано несуществующее подразделение"
        )
    if context.is_global(RES_MEMBERSHIPS, ACT_MANAGE):
        return
    if not context.contains_subdivisions(subdivision_ids):
        raise _forbidden("Подразделение вне вашей зоны доступа")


async def _validate_study_group(
    session: AsyncSession, context: AuthorizationContext, study_group_id: int | None
) -> None:
    if study_group_id is None:
        return
    group = await StudyGroupRepository(session).get_by_id(study_group_id)
    if group is None:
        raise HTTPException(
            status_code=400, detail="Указана несуществующая учебная группа"
        )
    subdivision_id = group.direction.subdivision_id if group.direction else None
    if not context.allows_group(subdivision_id, group.id, RES_MEMBERSHIPS, ACT_MANAGE):
        raise _forbidden("Учебная группа вне вашей зоны доступа")


def _matches_filters(
    profile: Profile,
    role: str | None,
    subdivision_id: int | None,
    study_group_id: int | None,
) -> bool:
    if role is not None and role not in profile.role_codes:
        return False
    if subdivision_id is not None and subdivision_id not in profile.subdivision_ids:
        return False
    return not (study_group_id is not None and profile.study_group_id != study_group_id)


def _apply_profile_fields(
    profile: Profile, body: ProfileUpdate, *, hide_personal: bool
) -> None:
    """Применяет скалярные поля профиля без записи связанных сущностей."""
    for field_name in ("surname", "first_name", "patronymic"):
        value = getattr(body, field_name)
        if value is not None:
            setattr(profile, field_name, value)
    if body.full_name is not None:
        profile.full_name = body.full_name
    elif any(v is not None for v in (body.surname, body.first_name, body.patronymic)):
        profile.full_name = _compose_full_name(
            profile.surname, profile.first_name, profile.patronymic
        )
    if body.personal_folder_url is not None:
        profile.personal_folder_url = body.personal_folder_url
    if "birth_date" in body.model_fields_set and not hide_personal:
        profile.birth_date = body.birth_date
    if body.personal_number is not None and not hide_personal:
        profile.personal_number = body.personal_number
    if body.funding_type is not None:
        profile.funding_type = body.funding_type


async def _apply_profile_activation(
    session: AsyncSession, profile: Profile, is_active: bool | None
) -> None:
    if is_active is None or is_active == profile.is_active:
        return
    if not is_active:
        try:
            await RoleRepository(session).ensure_admin_remains(
                excluding_profile_id=profile.id
            )
        except LastAdminError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if profile.account is not None:
            await invalidate_account_sessions(session, profile.account.id)
    profile.is_active = is_active


async def _apply_profile_relations(
    session: AsyncSession,
    repo: ProfileRepository,
    context: AuthorizationContext,
    profile: Profile,
    body: ProfileUpdate,
    *,
    hide_personal: bool,
) -> None:
    if "study_group_id" in body.model_fields_set:
        await _validate_study_group(session, context, body.study_group_id)
        await repo.set_study_group(profile, body.study_group_id)
    if body.contacts is not None and not hide_personal:
        await repo.set_contacts(profile, _contact_pairs(body.contacts))


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Вид затрат «не указан» в фильтре: пустая строка в запросе исторически значила
# «без отбора», поэтому для пустого значения у фильтра свой маркер.
FUNDING_NOT_SET = "none"


def _filter_values(value):
    """Значение фильтра справочника → список или None («без отбора»).

    Принимает и одиночное значение старого клиента, и список нового. Пустые
    строки отбрасываются: прежний фронтенд присылал их вместо «все».
    """
    if value is None:
        return None
    values = value if isinstance(value, list) else [value]
    values = [item for item in values if item != ""]
    return list(dict.fromkeys(values)) or None


def _funding_values(value):
    values = _filter_values(value)
    if values is None:
        return None
    return ["" if item == FUNDING_NOT_SET else item.strip() for item in values]


def _profile_query(
    context: AuthorizationContext,
    identity: VerifiedIdentity,
    *,
    role: str | list[str] | None,
    subdivision_id: int | list[int] | None,
    study_group_id: int | list[int] | None,
    direction_id: int | list[int] | None,
    funding_type: str | list[str] | None,
    kind: str | None,
    curated: bool,
    search: str,
    sort: str,
    order: str,
) -> ProfileQuery:
    """Переводит запрос и область доступа в условия выборки.

    Своя карточка видна всегда, даже без права на справочник: у рядового
    сотрудника `profiles.view.*` нет вовсе, но себя в списке он находить должен.
    Раньше это делалось дописыванием строки после запроса; при пагинации такая
    строка ломала бы и `total`, и границы страниц, поэтому теперь она приходит
    из того же `WHERE`.
    """
    if kind is not None and kind not in (KIND_STAFF, KIND_STUDENT):
        raise HTTPException(status_code=400, detail="Неизвестный тип профилей")
    if sort not in (SORT_FULL_NAME, SORT_POSITION, SORT_GROUP):
        raise HTTPException(status_code=400, detail="Неизвестный порядок сортировки")
    curated = curated or context.scope_for(RES_PROFILES, ACT_VIEW) == "curated"
    scope = list_filter(context, RES_PROFILES, ACT_VIEW)
    if scope is None:
        # Права на справочник нет: пустой список подразделений не совпадает ни
        # с чем, и в выборке остаётся только собственная карточка.
        scope_ids: list[int] | None = []
        include_self = True
    else:
        scope_ids = None if scope.everything else sorted(scope.subdivision_ids)
        include_self = scope.include_self
    if context.scope_for(RES_PROFILES, ACT_VIEW)=="curated":scope_ids=None;include_self=False
    return ProfileQuery(
        scope_subdivision_ids=scope_ids,
        role_codes=_filter_values(role),
        subdivision_ids=_filter_values(subdivision_id),
        study_group_ids=_filter_values(study_group_id),
        direction_ids=_filter_values(direction_id),
        funding_types=_funding_values(funding_type),
        kind=kind,
        curated_group_ids=sorted(context.curated_group_ids) if curated else None,
        search=search or "",
        sort=sort,
        descending=order == "desc",
        # Своя карточка не должна прорываться сквозь «мои студенты»: там отбор
        # идёт по курируемым группам, и куратор сам себе не студент.
        always_include_profile_id=(
            identity.user_id if include_self and not curated else None
        ),
    )


@router.get("")
async def list_profiles(
    # Фильтры повторяются в строке запроса (`?subdivision_id=1&subdivision_id=2`):
    # подходит профиль с любым из значений. Одиночный параметр работает как раньше.
    role: Annotated[list[str] | None, Query()] = None,
    subdivision_id: Annotated[list[int] | None, Query()] = None,
    study_group_id: Annotated[list[int] | None, Query()] = None,
    direction_id: Annotated[list[int] | None, Query()] = None,
    funding_type: Annotated[list[str] | None, Query()] = None,
    kind: str | None = None,
    # Только обучающиеся групп, которые курирует сам вызывающий («Мои студенты»).
    curated: bool = False,
    search: str = "",
    sort: str = SORT_FULL_NAME,
    order: str = "asc",
    # Без `limit` отдаётся вся выборка. Умолчания здесь нет намеренно: страницу
    # просит тот, кто её рисует, а внутренние потребители и выгрузка,
    # не передающие `limit`, не должны молча получать усечённый список.
    # Ограничения живут в `Annotated`, а не в значении по умолчанию: так у
    # параметра остаётся обычное значение и функцию можно вызывать напрямую.
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    include_academic: bool = False,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Страница справочника. Отбор, сортировку и счёт выполняет база.

    `total` — размер всей выборки под теми же условиями, до `limit`: по нему
    рисуется пагинация и им же подписан результат фильтрации.
    """
    query = _profile_query(
        context,
        identity,
        role=role,
        subdivision_id=subdivision_id,
        study_group_id=study_group_id,
        direction_id=direction_id,
        funding_type=funding_type,
        kind=kind,
        curated=curated,
        search=search,
        sort=sort,
        order=order,
    )
    if include_academic and(kind!='student'or limit is None):
        raise HTTPException(status_code=400,detail='Статистика доступна в постраничном списке студентов')
    page = await ProfileRepository(session).page(query, limit=limit, offset=offset)
    rows=[serialize_profile(p,profile_mask(context,p),context)for p in page.items]
    if include_academic:
        from src.services.academic_statistics import batch_profile_statistics
        allowed=[p for p in page.items if context.can_view_profile(p)]
        stats=await batch_profile_statistics(session,allowed)
        for row in rows:row['academic_statistics']=stats.get(row['id'])
    return {
        "items": rows,
        "total": page.total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/filters")
async def list_profile_filters(
    kind: str | None = None,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Варианты для выпадающих фильтров справочника.

    Раньше фронтенд собирал их из загруженного списка людей. С серверной
    пагинацией так нельзя: на странице 25 человек, и фильтр «Все роли» съёжился
    бы до ролей этих двадцати пяти. Считаем по всей области доступа сразу —
    один запрос вместо тысяч строк на клиенте.
    """
    query = _profile_query(
        context,
        identity,
        role=None,
        subdivision_id=None,
        study_group_id=None,
        direction_id=None,
        funding_type=None,
        kind=kind,
        curated=False,
        search="",
        sort=SORT_FULL_NAME,
        order="asc",
    )
    repo = ProfileRepository(session)
    roles, subdivision_ids = await repo.filter_facets(query)
    return {
        "roles": [{"code": code, "name": name} for code, name in roles],
        "subdivision_ids": subdivision_ids,
    }


def _guard_password_reset(
    context: AuthorizationContext, kind: ProfileExportKind
) -> None:
    """Пропускает к сбросу паролей только администратора.

    Сброс не «расширенный экспорт», а массовая смена доступа, поэтому права на
    выгрузку справочника (`profiles.view.*`) для него мало. Проверок три, и
    каждая закрывает свой промах: чужая роль, чужой справочник и учётные записи
    как отдельный ресурс.
    """
    if not context.is_system_admin:
        raise _forbidden("Сброс паролей выполняет только администратор")
    if kind != "employees":
        raise HTTPException(
            status_code=400,
            detail="Сброс паролей доступен только при выгрузке сотрудников",
        )
    if context.scope_for(RES_ACCOUNTS, ACT_MANAGE) is None:
        raise _forbidden("Нет права управления учётными записями")


async def _reset_export_passwords(
    session: AsyncSession,
    context: AuthorizationContext,
    profiles: list[Profile],
) -> dict[int, IssuedCredentials]:
    """Сбрасывает пароли отобранных сотрудников, не закрывая транзакцию."""
    if len(profiles) > MAX_PASSWORD_RESET:
        raise HTTPException(
            status_code=400,
            detail=(
                f"За один раз можно сбросить пароли не более чем "
                f"{MAX_PASSWORD_RESET} сотрудникам. Сузьте фильтр."
            ),
        )
    # Область доступа проверяется ещё раз и по каждому человеку отдельно: у
    # администратора она всегда шире некуда, но функция не должна открыться
    # сама собой, если право на учётные записи когда-нибудь размягчат.
    for profile in profiles:
        if not context.allows_profile(profile, RES_ACCOUNTS, ACT_MANAGE):
            raise _forbidden()
    return await reset_accounts(
        session, profiles, actor_profile_id=context.profile_id
    )


@router.post("/export")
async def export_profiles(
    body: ProfileExportRequest,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_PROFILES, ACT_VIEW)),
):
    """Выгружает выбранные строки справочника, не обходя его область доступа."""
    if body.reset_passwords:
        _guard_password_reset(context, body.kind)
    allowed_fields = {field.key for field in EXPORT_FIELDS[body.kind]}
    unknown_fields = [field for field in body.fields if field not in allowed_fields]
    if unknown_fields:
        raise HTTPException(
            status_code=400,
            detail=f"Неизвестные поля экспорта: {', '.join(unknown_fields)}",
        )
    # Отказ, а не колонка заглушек: если MAX ID и Telegram ID запрошены тем, кому
    # они не положены, файл не должен выглядеть выгруженным.
    if not context.is_system_admin:
        technical = [field for field in body.fields if field in TECHNICAL_EXPORT_FIELDS]
        if technical:
            raise _forbidden(
                "MAX ID и Telegram ID выгружает только администратор"
            )

    repo = ProfileRepository(session)
    if body.profile_ids:
        loaded = await repo.get_by_ids(body.profile_ids)
        loaded_by_id = {profile.id: profile for profile in loaded}
        candidates = [
            loaded_by_id[profile_id]
            for profile_id in body.profile_ids
            if profile_id in loaded_by_id
        ]
    else:
        filters = body.filters
        assert filters is not None  # гарантировано валидатором модели
        query = _profile_query(
            context,
            identity,
            role=filters.role,
            subdivision_id=filters.subdivision_id,
            study_group_id=filters.study_group_id,
            direction_id=filters.direction_id,
            funding_type=filters.funding_type,
            kind=KIND_STAFF if body.kind == "employees" else KIND_STUDENT,
            curated=filters.curated,
            search=filters.search,
            sort=filters.sort,
            order=filters.order,
        )
        candidates = (await repo.page(query)).items
    # Область доступа фильтр не заменяет: и точечная выборка, и выгрузка по
    # фильтрам проходят одну и ту же проверку по каждому человеку.
    profiles = [
        profile
        for profile in candidates
        if context.can_view_profile(profile)
        and profile_matches_export_kind(profile, body.kind)
    ]
    credentials = None
    if body.reset_passwords:
        credentials = await _reset_export_passwords(session, context, profiles)
    # Файл собирается ДО коммита: пароли пока живут только в памяти, и падение
    # `openpyxl` откатит сброс целиком, вместо того чтобы оставить сотрудников
    # с паролями, которых никто не видел.
    payload = build_profile_export(
        profiles, body.fields, context, body.kind, credentials=credentials
    )
    if credentials is not None:
        await session.commit()
        get_app_logger().action(
            actor_type="admin",
            actor_id=identity.user_id,
            actor_name=identity.username,
            action="account_reset",
            entity_type="account",
            summary=f"Сброшены пароли сотрудников: {len(credentials)}",
            # Пароли не логируются нигде и никогда: единственный их носитель --
            # скачанный файл.
            details_json={
                "profiles_count": len(credentials),
                "created_count": sum(1 for c in credentials.values() if c.created),
                "usernames": sorted(c.username for c in credentials.values()),
            },
        )
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="report_export",
        entity_type="profile",
        summary=(
            "Экспортированы сотрудники"
            if body.kind == "employees"
            else "Экспортированы студенты"
        ),
        details_json={
            "kind": body.kind,
            "fields": body.fields,
            "profiles_count": len(profiles),
            "reset_passwords": body.reset_passwords,
        },
    )
    return payload


@router.get(
    "/audit-actors",
    dependencies=[Depends(require_permission(PERM_AUDIT_ACTIONS_VIEW_GLOBAL))],
)
async def list_audit_actors(
    session: AsyncSession = Depends(get_db_session),
):
    """Минимальный справочник ФИО для журнала действий."""
    profiles = await ProfileRepository(session).list()
    return {
        "items": [
            {
                "id": profile.id,
                "full_name": profile.full_name,
                "max_user_id": profile.max_user_id,
                "telegram_user_id": profile.telegram_user_id,
            }
            for profile in profiles
        ]
    }


@router.get("/{profile_id}")
async def get_profile(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    from src.db.models import ProfileAlias
    canonical_id = await session.scalar(select(ProfileAlias.canonical_profile_id).where(ProfileAlias.profile_id == profile_id))
    if canonical_id is not None:
        profile_id = canonical_id
    profile = await _load_profile(session, profile_id)
    if not context.can_view_profile(profile):
        raise _forbidden()
    from src.services.staff_appointments import appointment_refs
    result = serialize_profile(profile, profile_mask(context, profile), context)
    result["staff_appointments"] = (await appointment_refs(session, [profile.id])).get(profile.id, [])
    return result


@router.get('/{profile_id}/work-folders')
async def profile_work_folders(profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from sqlalchemy import exists, and_, or_, func
    from src.db.models import ProfileAlias, StaffRoleFolder, Subdivision, ProfileRole, Role, ProfileSubdivision, CuratorGroup, StudyGroup, Direction
    canonical = await session.scalar(select(ProfileAlias.canonical_profile_id).where(ProfileAlias.profile_id == profile_id))
    profile = await _load_profile(session, canonical if canonical is not None else profile_id)
    if not context.can_view_profile(profile):
        raise _forbidden()
    if not profile_mask(context, profile).account:
        return {'curator_folder_url': '', 'curator_folders': [], 'educational_work_folders': []}
    rows = (await session.execute(select(StaffRoleFolder.role_code, StaffRoleFolder.subdivision_id, Subdivision.name,
        StaffRoleFolder.folder_url).join(Subdivision, Subdivision.id == StaffRoleFolder.subdivision_id)
        .where(StaffRoleFolder.profile_id == profile.id,
            exists(select(ProfileRole.profile_id).join(Role,Role.id == ProfileRole.role_id)
                .where(ProfileRole.profile_id == profile.id, Role.code == StaffRoleFolder.role_code)),
            or_(and_(StaffRoleFolder.role_code == 'educational_work_responsible',
                exists(select(ProfileSubdivision.profile_id).where(ProfileSubdivision.profile_id == profile.id,
                    ProfileSubdivision.subdivision_id == StaffRoleFolder.subdivision_id))),
                and_(StaffRoleFolder.role_code == 'curator',exists(select(CuratorGroup.profile_id)
                    .join(StudyGroup, StudyGroup.id == CuratorGroup.study_group_id).join(Direction, Direction.id == StudyGroup.direction_id)
                    .where(CuratorGroup.profile_id == profile.id,
                        func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id) == StaffRoleFolder.subdivision_id)))))
        .order_by(Subdivision.name, Subdivision.id))).all()
    from src.services.staff_work_folders import primary_work_folder
    primary=primary_work_folder(profile,rows)
    return {**primary,'curator_folder_url': profile.personal_folder_url or '',
        'curator_folders': [{'subdivision_id': row.subdivision_id,
            'subdivision_name': row.name, 'url': row.folder_url} for row in rows if row.role_code == 'curator'],
        'educational_work_folders': [{'subdivision_id': row.subdivision_id,
            'subdivision_name': row.name, 'url': row.folder_url} for row in rows if row.role_code == 'educational_work_responsible']}


@router.get('/{profile_id}/curator-event-activity')
async def curator_event_activity(profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from src.db.models import CuratorGroup, ProfileAlias, StudyGroup
    from src.api.routers.study_groups import _require_group_scope
    from src.repositories.structure_repository import StudyGroupRepository
    from src.services.policy import ACT_VIEW
    from src.services.event_activity import activity_for_groups
    canonical = await session.scalar(select(ProfileAlias.canonical_profile_id).where(ProfileAlias.profile_id == profile_id))
    profile = await _load_profile(session, canonical or profile_id)
    if not context.can_view_profile(profile):
        raise _forbidden()
    ids = list(await session.scalars(select(CuratorGroup.study_group_id).where(CuratorGroup.profile_id == profile.id)))
    groups = []
    # Authorization is scoped to each group; knowing another employee does not
    # grant access to all of their groups. Repositories keep the existing policy.
    for group in (await session.scalars(select(StudyGroup).where(StudyGroup.id.in_(ids)))).unique().all():
        try:_require_group_scope(context, group, ACT_VIEW)
        except HTTPException:continue
        groups.append(group.id)
    return await activity_for_groups(session, groups, curator_id=profile.id)


class BirthdayGreetingsUpdate(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: StrictBool


@router.get("/{profile_id}/academic-statistics")
async def academic_profile_statistics(profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from src.services.birthdays import canonical_profile_id
    from src.services.academic_statistics import profile_statistics
    profile_id = await canonical_profile_id(session, profile_id)
    profile = await _load_profile(session, profile_id)
    if not context.can_view_profile(profile):
        raise _forbidden()
    return await profile_statistics(session, profile_id)


@router.patch("/{profile_id}/birthday-greetings")
async def update_birthday_greetings(profile_id: int, body: BirthdayGreetingsUpdate,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from src.services.birthdays import canonical_profile_id, can_edit_birthday_greetings
    profile_id = await canonical_profile_id(session, profile_id)
    await session.execute(select(Profile.id).where(Profile.id == profile_id).with_for_update())
    profile = await _load_profile(session, profile_id)
    if not can_edit_birthday_greetings(context, profile):
        raise _forbidden()
    profile.birthday_greetings_enabled = body.enabled
    await session.commit()
    return {"profile_id": profile.id, "birthday_greetings_enabled": body.enabled}


@router.get("/{profile_id}/survey")
async def get_profile_survey(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
) -> dict:
    """Ответы студента на опрос поступивших — для одноимённой вкладки карточки.

    Видимость та же, что и у самой карточки: отдельного права у опроса нет, а
    прятать ответы от того, кто и так видит профиль целиком, было бы притворством.
    Вопросы отдаются все, включая неотвеченные, — так вкладка показывает и то, где
    человек остановился.
    """
    profile = await _load_profile(session, profile_id)
    if not context.can_view_profile(profile):
        raise _forbidden()
    answers = {
        answer.question_id: answer
        for answer in await SurveyRepository(session).list_for_profile(profile_id)
    }
    items = []
    for question in student_survey.SURVEY_QUESTIONS:
        answer = answers.get(question.id)
        items.append(
            {
                "question_id": question.id,
                "question": question.text,
                "multiple": question.multiple,
                "answered": answer is not None,
                "skipped": bool(answer.skipped) if answer is not None else False,
                "text": answer.text_answer if answer is not None else "",
                "options": (
                    student_survey.option_texts(question.id, list(answer.option_ids))
                    if answer is not None
                    else []
                ),
            }
        )
    answered = sum(1 for item in items if item["answered"])
    return {
        "items": items,
        "answered_count": answered,
        "total": student_survey.TOTAL_QUESTIONS,
    }


# ---------------------------------------------------------------------------
# The person
# ---------------------------------------------------------------------------
@router.post("", status_code=status.HTTP_201_CREATED)
async def create_profile(
    body: ProfileCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_PROFILES, ACT_UPDATE)),
):
    await _validate_subdivisions(session, context, body.subdivision_ids)
    await _check_assignable_roles(session, context, body.role_ids)
    await _validate_study_group(session, context, body.study_group_id)
    if (
        not context.is_global(RES_PROFILES, ACT_UPDATE)
        and not body.subdivision_ids
        and body.study_group_id is None
    ):
        raise HTTPException(
            status_code=400,
            detail="Укажите подразделение или учебную группу из вашей зоны доступа",
        )
    if body.role_ids and not context.can_assign_roles_at_all:
        raise _forbidden("Назначение ролей вам недоступно")
    repo = ProfileRepository(session)
    hide_personal = _personal_fields_hidden()
    full_name = body.full_name or _compose_full_name(
        body.surname, body.first_name, body.patronymic
    )
    profile = await repo.create(
        surname=body.surname,
        first_name=body.first_name,
        patronymic=body.patronymic,
        full_name=full_name,
        personal_folder_url=body.personal_folder_url,
        birth_date=None if hide_personal else body.birth_date,
        personal_number="" if hide_personal else body.personal_number,
        funding_type=body.funding_type,
        is_active=body.is_active,
    )
    await repo.set_roles(profile, body.role_ids)
    await repo.set_subdivisions(profile, body.subdivision_ids)
    await repo.set_study_group(profile, body.study_group_id)
    if not hide_personal:
        await repo.set_contacts(profile, _contact_pairs(body.contacts))
    await session.commit()
    fresh = await repo.get_by_id(profile.id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="create",
        entity_type="profile",
        entity_id=profile.id,
        summary=f"Создан профиль: {fresh.full_name}",
        details_json={
            "role_ids": body.role_ids,
            "subdivision_ids": body.subdivision_ids,
        },
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


@router.put("/{profile_id}")
async def update_profile(
    profile_id: int,
    body: ProfileUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_PROFILES, ACT_UPDATE)),
):
    repo = ProfileRepository(session)
    hide_personal = _personal_fields_hidden()
    profile = await _load_for(session, context, profile_id, RES_PROFILES, ACT_UPDATE)

    _apply_profile_fields(profile, body, hide_personal=hide_personal)
    await _apply_profile_activation(session, profile, body.is_active)
    await _apply_profile_relations(
        session,
        repo,
        context,
        profile,
        body,
        hide_personal=hide_personal,
    )
    await session.commit()
    fresh = await repo.get_by_id(profile_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="profile",
        entity_id=profile_id,
        summary=f"Изменён профиль: {fresh.full_name}",
        details_json={"changed_fields": sorted(body.model_fields_set)},
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


@router.delete("/{profile_id}")
async def delete_profile(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Удаляет профиль; для отзыва входа следует удалить только учётную запись."""
    if not context.is_system_admin:
        raise _forbidden("Удаление профиля доступно только администратору")
    repo = ProfileRepository(session)
    profile = await _load_profile(session, profile_id)
    try:
        await RoleRepository(session).ensure_admin_remains(
            excluding_profile_id=profile.id
        )
    except LastAdminError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = profile.full_name
    if profile.account is not None:
        await invalidate_account_sessions(session, profile.account.id)
    await repo.delete(profile)
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="profile",
        entity_id=profile_id,
        summary=f"Удалён профиль: {name}",
        details_json={},
    )
    return {"status": "deleted"}


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
@router.post(
    "/{profile_id}/subdivisions/{subdivision_id}", status_code=status.HTTP_201_CREATED
)
async def link_subdivision(
    profile_id: int,
    subdivision_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_MEMBERSHIPS, ACT_MANAGE)),
):
    profile = await _load_for(session, context, profile_id, RES_MEMBERSHIPS, ACT_MANAGE)
    await _validate_subdivisions(session, context, [subdivision_id])
    repo = ProfileRepository(session)
    added = await repo.add_subdivision(profile, subdivision_id)
    await session.commit()
    fresh = await repo.get_by_id(profile_id)
    if added:
        get_app_logger().action(
            actor_type="admin",
            actor_id=identity.user_id,
            actor_name=identity.username,
            action="update",
            entity_type="profile",
            entity_id=profile_id,
            summary=f"Добавлено подразделение профилю: {fresh.full_name}",
            details_json={
                "subdivision_id": subdivision_id,
                "after": fresh.subdivision_ids,
            },
        )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


@router.delete("/{profile_id}/subdivisions/{subdivision_id}")
async def unlink_subdivision(
    profile_id: int,
    subdivision_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_MEMBERSHIPS, ACT_MANAGE)),
):
    """Удаляет одну связь профиля с подразделением, не затрагивая остальные."""
    profile = await _load_for(session, context, profile_id, RES_MEMBERSHIPS, ACT_MANAGE)
    await _validate_subdivisions(session, context, [subdivision_id])
    repo = ProfileRepository(session)
    removed = await repo.remove_subdivision(profile, subdivision_id)
    await session.commit()
    fresh = await repo.get_by_id(profile_id)
    if removed:
        get_app_logger().action(
            actor_type="admin",
            actor_id=identity.user_id,
            actor_name=identity.username,
            action="update",
            entity_type="profile",
            entity_id=profile_id,
            summary=f"Снято подразделение с профиля: {fresh.full_name}",
            details_json={
                "subdivision_id": subdivision_id,
                "after": fresh.subdivision_ids,
            },
        )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
@router.put("/{profile_id}/roles")
async def set_profile_roles(
    profile_id: int,
    body: ProfileRolesUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ROLES, ACT_ASSIGN)),
):
    profile = await _load_for(session, context, profile_id, RES_ROLES, ACT_ASSIGN)
    if context.profile_id == profile.id and not context.is_system_admin:
        raise _forbidden("Нельзя менять собственные роли")
    roles = await _check_assignable_roles(session, context, body.role_ids)
    repo = ProfileRepository(session)
    before = sorted(profile.role_codes)
    if not any(role.grants_system_admin for role in roles):
        try:
            await RoleRepository(session).ensure_admin_remains(
                excluding_profile_id=profile.id
            )
        except LastAdminError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    await repo.set_roles(profile, body.role_ids)
    await session.commit()
    fresh = await repo.get_by_id(profile_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="profile_roles",
        entity_id=profile_id,
        summary=f"Изменены роли профиля: {fresh.full_name}",
        details_json={
            "target_profile_id": profile_id,
            "before": before,
            "after": sorted(fresh.role_codes),
            "actor_scope": context.scope_for(RES_ROLES, ACT_ASSIGN),
        },
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
@router.put("/{profile_id}/messenger-bindings")
async def set_messenger_bindings(
    profile_id: int,
    body: MessengerBindingUpdate,
    background_tasks: BackgroundTasks = None,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    if not context.is_system_admin:
        raise _forbidden(
            "Изменение привязок мессенджеров доступно только администратору"
        )
    repo = ProfileRepository(session)
    profile = await _load_profile(session, profile_id)
    changed: list[str] = []
    binding_changes: list[dict[str, object]] = []
    if (
        "max_user_id" in body.model_fields_set
        and body.max_user_id != profile.max_user_id
    ):
        if body.max_user_id is not None:
            existing = await repo.get_by_max_user_id(body.max_user_id)
            if existing is not None and existing.id != profile.id:
                raise HTTPException(
                    status_code=400, detail="MAX ID уже привязан к другому профилю"
                )
        old_user_id = profile.max_user_id
        profile.max_user_id = body.max_user_id
        changed.append("max_user_id")
        binding_changes.append(
            {
                "channel": "max",
                "old_user_id": old_user_id,
                "new_user_id": body.max_user_id,
            }
        )
    if (
        "telegram_user_id" in body.model_fields_set
        and body.telegram_user_id != profile.telegram_user_id
    ):
        if body.telegram_user_id is not None:
            existing = await repo.get_by_telegram_user_id(body.telegram_user_id)
            if existing is not None and existing.id != profile.id:
                raise HTTPException(
                    status_code=400, detail="Telegram ID уже привязан к другому профилю"
                )
        old_user_id = profile.telegram_user_id
        profile.telegram_user_id = body.telegram_user_id
        changed.append("telegram_user_id")
        binding_changes.append(
            {
                "channel": "telegram",
                "old_user_id": old_user_id,
                "new_user_id": body.telegram_user_id,
            }
        )
    await session.commit()
    fresh = await repo.get_by_id(profile_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="profile",
        entity_id=profile_id,
        summary=f"Изменены привязки мессенджеров: {fresh.full_name}",
        details_json={"changed_fields": changed},
    )
    if background_tasks is not None and binding_changes:
        background_tasks.add_task(
            notify_dialog_binding_changes,
            get_settings(),
            profile_id=profile_id,
            full_name=fresh.full_name,
            changes=binding_changes,
        )
    return serialize_profile(fresh, ProfileMask.full())


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
@router.post("/{profile_id}/account", status_code=status.HTTP_201_CREATED)
async def create_profile_account(
    profile_id: int,
    body: ProfileAccountCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
):
    profile = await _load_for(session, context, profile_id, RES_ACCOUNTS, ACT_MANAGE)
    accounts = AccountRepository(session)
    if await accounts.get_by_profile_id(profile_id) is not None:
        raise HTTPException(status_code=400, detail="У профиля уже есть учётная запись")
    if await accounts.get_by_username(body.username) is not None:
        raise HTTPException(status_code=400, detail="Такой логин уже занят")
    await accounts.create(
        profile_id=profile_id,
        username=body.username,
        password_hash=hash_password(body.password),
        is_active=body.is_active,
    )
    await session.commit()
    fresh = await ProfileRepository(session).get_by_id(profile_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="create",
        entity_type="account",
        entity_id=profile_id,
        summary=f"Создан логин для профиля: {profile.full_name}",
        details_json={"username": body.username, "is_active": body.is_active},
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


@router.put("/{profile_id}/account")
async def update_profile_account(
    profile_id: int,
    body: ProfileAccountUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
):
    profile = await _load_for(session, context, profile_id, RES_ACCOUNTS, ACT_MANAGE)
    accounts = AccountRepository(session)
    account = await accounts.get_by_profile_id(profile_id)
    if account is None:
        raise HTTPException(status_code=404, detail="У профиля нет учётной записи")
    changed: list[str] = []
    if body.username is not None and body.username != account.username:
        existing = await accounts.get_by_username(body.username)
        if existing is not None and existing.id != account.id:
            raise HTTPException(status_code=400, detail="Такой логин уже занят")
        account.username = body.username
        changed.append("username")
    if body.password is not None:
        account.password_hash = hash_password(body.password)
        changed.append("password")
    if body.is_active is not None and body.is_active != account.is_active:
        if not body.is_active:
            try:
                await RoleRepository(session).ensure_admin_remains(
                    excluding_profile_id=profile.id
                )
            except LastAdminError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        account.is_active = body.is_active
        changed.append("is_active")
    if "password" in changed or "is_active" in changed:
        await invalidate_account_sessions(session, account.id)
    await session.commit()
    fresh = await ProfileRepository(session).get_by_id(profile_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="account",
        entity_id=profile_id,
        summary=f"Изменён доступ профиля: {profile.full_name}",
        details_json={"changed_fields": changed},
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


@router.delete("/{profile_id}/account")
async def delete_profile_account(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
):
    """Отзывает доступ к сайту, сохраняя профиль, связи и привязки ботов."""
    profile = await _load_for(session, context, profile_id, RES_ACCOUNTS, ACT_MANAGE)
    accounts = AccountRepository(session)
    account = await accounts.get_by_profile_id(profile_id)
    if account is None:
        raise HTTPException(status_code=404, detail="У профиля нет учётной записи")
    try:
        await RoleRepository(session).ensure_admin_remains(
            excluding_profile_id=profile.id
        )
    except LastAdminError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    username = account.username
    await invalidate_account_sessions(session, account.id)
    await session.delete(account)
    await session.commit()
    fresh = await ProfileRepository(session).get_by_id(profile_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="account",
        entity_id=profile_id,
        summary=f"Удалён логин профиля: {profile.full_name}",
        details_json={"username": username},
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


# Read-only curator projections preserve the existing general directory routes.
from src.services.curator_dashboard import (DashboardQuery, GroupsQuery, StudentQuery, WorkQuery,
    students_query as curator_students_query, groups_query as curator_groups_query,
    work_query as curator_dashboard_work_query)


@router.post('/curator/students/query')
async def query_curator_students(body: StudentQuery,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    return await curator_students_query(session, context, body)


@router.post('/curator/groups/query')
async def query_curator_groups(body: GroupsQuery,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    return await curator_groups_query(session, context, body)


@router.post('/curator/work/query')
async def query_curator_work(body: WorkQuery,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    return await curator_dashboard_work_query(session, context, body)
