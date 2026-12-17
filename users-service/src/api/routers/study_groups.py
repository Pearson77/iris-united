from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    get_authorization_context,
    get_current_identity,
    get_db_session,
    require_scope,
)
from src.app_logger import get_app_logger
from src.config import get_settings
from src.db.models import (
    EDUCATION_LEVELS,
    STUDENT_CURATOR_ROLE,
    CuratorGroup,
    DirectionProfile,
    Profile,
    StudyGroup,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.broadcast_policy import group_reason
from src.services.policy import (
    ACT_MANAGE,
    ACT_VIEW,
    RES_GROUPS,
    AuthorizationContext,
    list_filter,
)
from src.services.profile_export import (
    build_study_group_roster_export,
    build_study_groups_export,
)

router = APIRouter(prefix="/study-groups", tags=["study-groups"])


def _validate_education_level(value: str | None) -> str | None:
    if value in (None, ""):
        return value
    if value not in EDUCATION_LEVELS:
        raise ValueError(f"unknown education_level '{value}'")
    return value


def _validate_chat_link(value: str | None) -> str | None:
    """Ссылка на чат группы: либо пусто, либо http(s)-адрес.

    Схему проверяем, потому что ссылку отправляют человеку в мессенджер и
    подставляют в рассылки: строка без схемы там не станет ссылкой, а молча
    приедет получателю мусором.
    """
    if value is None:
        return None
    link = value.strip()
    if link and not link.startswith(("http://", "https://")):
        raise ValueError("ссылка на чат должна начинаться с http:// или https://")
    return link


def _validate_mailing_email(value: str | None) -> str | None:
    if value is None:
        return None
    email = value.strip().lower()
    if email and not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}", email):
        raise ValueError("Укажите один корректный адрес почты для рассылки")
    return email


class StudyGroupCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    direction_id: int
    profile_id: int | None = None
    slug: str | None = Field(default=None, max_length=255)
    curator_ids: list[int] = Field(default_factory=list)
    student_curator_ids: list[int] = Field(default_factory=list)
    course: int | None = Field(default=None, ge=1, le=9)
    education_level: str | None = Field(default=None, max_length=16)
    max_chat_link: str | None = Field(default=None, max_length=512)
    mailing_email: str | None = Field(default=None, max_length=254)
    reference_notes: str | None = Field(default=None, max_length=10000)

    @field_validator("education_level")
    @classmethod
    def _known_level(cls, v: str | None) -> str | None:
        return _validate_education_level(v)

    @field_validator("mailing_email")
    @classmethod
    def _mailing_email(cls, v: str | None) -> str | None:
        return _validate_mailing_email(v)

    @field_validator("max_chat_link")
    @classmethod
    def _chat_link(cls, v: str | None) -> str | None:
        return _validate_chat_link(v)


class StudyGroupsExportRequest(BaseModel):
    # Id строк в порядке таблицы: фильтры и сортировка перечня живут во
    # фронтенде, поэтому сервер получает уже готовую выборку.
    ids: list[int] = Field(max_length=5000)


class StudyGroupUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    direction_id: int | None = None
    profile_id: int | None = None
    slug: str | None = Field(default=None, max_length=255)
    # Кураторы-преподаватели и кураторы-студенты приходят разными списками, хотя
    # ложатся в одну таблицу: у них разные справочники и разные права в группе.
    # Отсутствие списка оставляет своих кураторов как есть — пустой список снимает.
    curator_ids: list[int] | None = None
    student_curator_ids: list[int] | None = None
    course: int | None = Field(default=None, ge=1, le=9)
    education_level: str | None = Field(default=None, max_length=16)
    # Ссылка на чат группы в MAX. Пустая строка снимает ссылку, отсутствие поля
    # оставляет текущую (см. model_fields_set ниже).
    max_chat_link: str | None = Field(default=None, max_length=512)
    mailing_email: str | None = Field(default=None, max_length=254)
    reference_notes: str | None = Field(default=None, max_length=10000)
    # Староста группы: id профиля из состава группы, либо null — снять назначение.
    # Отсутствие поля в payload оставляет текущее значение (см. model_fields_set ниже).
    headman_profile_id: int | None = None

    @field_validator("education_level")
    @classmethod
    def _known_level(cls, v: str | None) -> str | None:
        return _validate_education_level(v)

    @field_validator("mailing_email")
    @classmethod
    def _mailing_email(cls, v: str | None) -> str | None:
        return _validate_mailing_email(v)

    @field_validator("max_chat_link")
    @classmethod
    def _chat_link(cls, v: str | None) -> str | None:
        return _validate_chat_link(v)


def _is_student_curator(link: CuratorGroup) -> bool:
    """Сообщает, ведёт ли группу куратор-студент, а не куратор-преподаватель.

    Связь у обоих одна и та же (`curator_groups`) — различает их роль человека.
    Разводить их в выдаче нужно, чтобы карточка группы не показывала студента
    там, где ожидают преподавателя: интерфейс берёт `curators[0]`.
    """
    return STUDENT_CURATOR_ROLE in link.curator.role_codes


def _person(profile: Profile) -> dict:
    return {"id": profile.id, "full_name": profile.full_name}


def _serialize(group: StudyGroup) -> dict:
    direction = group.direction
    subdivision = group.effective_subdivision
    headman = group.headman
    return {
        "id": group.id,
        "title": group.title,
        "slug": group.slug,
        "direction_id": group.direction_id,
        "direction_name": direction.catalog_profile.direction.name if direction and direction.catalog_profile else (direction.name if direction else None),
        "direction_code": direction.code if direction else None,
        "profile_id": group.profile_id,
        "profile_name": group.direction_profile.name if group.direction_profile else (direction.name if direction else None),
        "subdivision_id": subdivision.id if subdivision else None,
        "subdivision_name": subdivision.name if subdivision else None,
        "course": group.course,
        "education_level": group.education_level,
        "max_chat_link": group.max_chat_link,
        "mailing_email": group.mailing_email,
        "broadcast_eligible": not bool(group_reason(group)),
        "broadcast_ineligibility_reason": group_reason(group),
        "reference_notes": group.reference_notes,
        "curators": [
            _person(link.curator)
            for link in group.curator_links
            if not _is_student_curator(link)
        ],
        "student_curators": [
            _person(link.curator)
            for link in group.curator_links
            if _is_student_curator(link)
        ],
        "headman": _person(headman) if headman else None,
    }


def _serialize_student(profile: Profile, *, headman_id: int | None) -> dict:
    # Личный номер здесь отдаётся мимо `ProfileMask` — состав группы закрыт
    # правами на саму группу, а не на каждого человека. Временное сокрытие
    # персональных данных (USERS_HIDE_PERSONAL_FIELDS) действует и на этот путь:
    # иначе номер утёк бы через ростер группы.
    show_personal_number = not get_settings().hide_personal_fields
    return {
        "id": profile.id,
        "full_name": profile.full_name,
        "surname": profile.surname,
        "first_name": profile.first_name,
        "patronymic": profile.patronymic,
        "personal_number": profile.personal_number if show_personal_number else "",
        "is_active": profile.is_active,
        "has_bot": profile.max_user_id is not None
        or profile.telegram_user_id is not None,
        "is_headman": headman_id is not None and profile.id == headman_id,
    }


async def _require_direction(session: AsyncSession, direction_id: int) -> int:
    direction = await DirectionRepository(session).get_by_id(direction_id)
    if direction is None:
        raise HTTPException(
            status_code=400, detail="Указано несуществующее направление подготовки"
        )
    return direction.subdivision_id


async def _validate_profile(session: AsyncSession, profile_id: int | None, direction_id: int) -> None:
    if profile_id is None:
        return
    direction = await DirectionRepository(session).get_by_id(direction_id)
    profile = (await session.execute(select(DirectionProfile).where(DirectionProfile.id == profile_id))).scalar_one_or_none()
    if profile is None or direction is None or profile.direction_code != direction.code:
        raise HTTPException(status_code=400, detail="Профиль не относится к выбранному направлению подготовки")


def _group_subdivision_id(group: StudyGroup) -> int | None:
    return group.effective_subdivision_id


def _require_group_scope(
    context: AuthorizationContext, group: StudyGroup, action: str
) -> None:
    if not context.allows_group(
        _group_subdivision_id(group), group.id, RES_GROUPS, action
    ):
        raise HTTPException(
            status_code=403, detail="Учебная группа вне вашей зоны доступа"
        )


async def _validate_curators(
    session: AsyncSession, context: AuthorizationContext, curator_ids: list[int]
) -> None:
    """Проверяет существование кураторов и доступ к их профилям."""
    unique_ids = list(dict.fromkeys(curator_ids))
    found = await ProfileRepository(session).get_by_ids(unique_ids)
    if len(found) != len(unique_ids):
        raise HTTPException(
            status_code=400, detail="В списке кураторов указан несуществующий профиль"
        )
    for profile in found:
        if not context.can_view_profile(profile):
            raise HTTPException(
                status_code=403,
                detail=f"Профиль «{profile.full_name}» вне вашей зоны доступа",
            )


async def _validate_headman(
    session: AsyncSession, group_id: int, profile_id: int
) -> None:
    """Проверяет принадлежность старосты выбранной группе."""
    found = await ProfileRepository(session).get_by_ids([profile_id])
    if not found:
        raise HTTPException(
            status_code=400, detail="Указан несуществующий профиль старосты"
        )
    if found[0].study_group_id != group_id:
        raise HTTPException(
            status_code=400,
            detail="Старостой можно назначить только студента этой группы",
        )


async def _apply_group_definition(
    session: AsyncSession,
    repo: StudyGroupRepository,
    context: AuthorizationContext,
    group: StudyGroup,
    body: StudyGroupUpdate,
) -> None:
    if body.direction_id is not None:
        target_subdivision_id = await _require_direction(session, body.direction_id)
        if not context.allows_subdivision(
            target_subdivision_id, RES_GROUPS, ACT_MANAGE
        ):
            raise HTTPException(
                status_code=403, detail="Новое направление вне вашей зоны доступа"
            )
        group.direction_id = body.direction_id
        if "profile_id" not in body.model_fields_set:
            direction = await DirectionRepository(session).get_by_id(body.direction_id)
            group.profile_id = direction.catalog_profile_id
    if "profile_id" in body.model_fields_set:
        await _validate_profile(session, body.profile_id, group.direction_id)
        group.profile_id = body.profile_id
    if body.title is not None:
        group.title = body.title
    slug_source = body.slug if body.slug is not None else body.title
    if slug_source is not None:
        group.slug = await repo.make_slug(
            slug_source, current=group.slug, exclude_id=group.id
        )
    if "course" in body.model_fields_set:
        group.course = body.course
    if "education_level" in body.model_fields_set:
        group.education_level = body.education_level or ""
    if "max_chat_link" in body.model_fields_set:
        group.max_chat_link = body.max_chat_link or ""
    if "mailing_email" in body.model_fields_set:
        group.mailing_email = body.mailing_email or ""
    if "reference_notes" in body.model_fields_set:
        group.reference_notes = (body.reference_notes or "").strip()


async def _apply_group_memberships(
    session: AsyncSession,
    repo: StudyGroupRepository,
    context: AuthorizationContext,
    group: StudyGroup,
    body: StudyGroupUpdate,
) -> None:
    if "headman_profile_id" in body.model_fields_set:
        if body.headman_profile_id is not None:
            await _validate_headman(session, group.id, body.headman_profile_id)
        await repo.set_headman(group, body.headman_profile_id)
    if body.curator_ids is not None or body.student_curator_ids is not None:
        # Связь одна на оба вида кураторов, поэтому запись всегда идёт полным
        # списком. Вид, которого в payload нет, переносится из текущего состава:
        # иначе сохранение формы, знающей только про преподавателей, молча
        # снимало бы с группы кураторов-студентов.
        teachers = (
            body.curator_ids
            if body.curator_ids is not None
            else [
                link.profile_id
                for link in group.curator_links
                if not _is_student_curator(link)
            ]
        )
        students = (
            body.student_curator_ids
            if body.student_curator_ids is not None
            else [
                link.profile_id
                for link in group.curator_links
                if _is_student_curator(link)
            ]
        )
        # Проверяется только присланное: перенесённый вид — это уже стоящее
        # назначение, которого редактор не касался. Требовать права на него
        # значило бы ронять правку названия из-за куратора с чужой кафедры.
        submitted = [
            *(body.curator_ids or []),
            *(body.student_curator_ids or []),
        ]
        await _validate_curators(session, context, submitted)
        await repo.set_curators(group, [*teachers, *students])


@router.get("")
async def list_study_groups(
    direction_id: int | None = None,
    course: int | None = None,
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Список учебных групп в области доступа пользователя.

    Без `limit` отдаёт всё — на это опирается кеш структуры во фронтенде,
    который строит из полного списка варианты фильтров. С `limit`/`offset`
    листание идёт в БД, а `total` считается по той же области доступа.
    """
    scope = list_filter(context, RES_GROUPS, ACT_VIEW)
    # Область доступа переводится в условия запроса: None у subdivision_ids —
    # «без ограничения», иначе группа проходит по своей кафедре либо по кураторству.
    if scope is None:
        scope_args = {
            "subdivision_ids": None,
            "group_ids": context.curated_group_ids,
        }
    elif scope.everything:
        scope_args = {"subdivision_ids": None, "group_ids": None}
    else:
        scope_args = {
            "subdivision_ids": scope.subdivision_ids,
            "group_ids": context.curated_group_ids,
        }

    repo = StudyGroupRepository(session)
    items = await repo.list(
        direction_id=direction_id,
        course=course,
        limit=limit,
        offset=offset,
        **scope_args,
    )
    total = await repo.count(direction_id=direction_id, course=course, **scope_args)
    return {"items": [_serialize(g) for g in items], "total": total}


@router.post("/export")
async def export_study_groups(
    body: StudyGroupsExportRequest,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Перечень учебных групп одним XLSX в порядке переданных id.

    Отдельного права на выгрузку нет — как и у самого перечня. Группы вне
    области доступа и несуществующие id молча отбрасываются: список собран
    фронтендом из того, что он видел, и расхождение означает лишь устаревший кеш.
    """
    ids = list(dict.fromkeys(body.ids))
    found = {
        group.id: group
        for group in await StudyGroupRepository(session).get_by_ids(ids)
        if context.allows_group(
            _group_subdivision_id(group), group.id, RES_GROUPS, ACT_VIEW
        )
    }
    groups = [found[group_id] for group_id in ids if group_id in found]
    counts = await StudyGroupRepository(session).student_counts(list(found))
    payload = build_study_groups_export(groups, counts)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="report_export",
        entity_type="study_group",
        entity_id=None,
        summary="Выгружен перечень учебных групп",
        details_json={"groups_count": len(groups)},
    )
    return payload


@router.get("/{group_id}/students")
async def list_group_students(
    group_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    group = await StudyGroupRepository(session).get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_VIEW)
    students = await ProfileRepository(session).list_filtered(study_group_id=group_id)
    items = [
        _serialize_student(p, headman_id=group.headman_profile_id) for p in students
    ]
    # Староста — первым в списке, остальные сохраняют порядок по ФИО из репозитория.
    items.sort(key=lambda item: not item["is_headman"])
    return {"items": items}


@router.get("/{group_id}/event-activity/{event_id}")
async def group_event_summary(group_id: int, event_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from src.services.event_activity import summary_for_group
    group = await StudyGroupRepository(session).get_by_id(group_id)
    if group is None:raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_VIEW)
    return await summary_for_group(session, group_id, event_id)


@router.get("/{group_id}/event-activity")
async def group_event_activity(group_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from src.services.event_activity import activity_for_groups
    group = await StudyGroupRepository(session).get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_VIEW)
    return await activity_for_groups(session, [group_id])


@router.get("/{group_id}/academic-statistics")
async def group_academic_statistics(group_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from src.services.academic_statistics import group_statistics
    group = await StudyGroupRepository(session).get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_VIEW)
    return await group_statistics(session, group)


@router.post("/{group_id}/academic-report/export")
async def export_academic_report(group_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context)):
    from base64 import b64encode
    from src.db.models import AcademicGroupReport
    group = await StudyGroupRepository(session).get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_VIEW)
    row = (await session.execute(select(AcademicGroupReport.source_name, AcademicGroupReport.workbook)
        .where(AcademicGroupReport.study_group_id == group_id,
            AcademicGroupReport.report_date >= get_settings().academic_reports_not_before))).first()
    if row is None or row.workbook is None:
        raise HTTPException(status_code=404, detail="Отчёт ещё не загружен")
    return {"file_name": row.source_name, "format": "xlsx", "content_base64": b64encode(row.workbook).decode('ascii')}


@router.post("/{group_id}/students/export")
async def export_group_students(
    group_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Список группы одним файлом. Права те же, что и у самого состава: карточка
    группы открыта всем, кто видит структуру, отдельного права на выгрузку нет."""
    group = await StudyGroupRepository(session).get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_VIEW)
    students = await ProfileRepository(session).list_filtered(study_group_id=group_id)
    # Порядок строк — как на странице: староста первым, дальше по ФИО.
    ordered = sorted(students, key=lambda p: p.id != group.headman_profile_id)
    payload = build_study_group_roster_export(group, ordered)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="report_export",
        entity_type="study_group",
        entity_id=group.id,
        summary=f"Выгружен список учебной группы {group.title}",
        details_json={"students_count": len(ordered)},
    )
    return payload


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_study_group(
    body: StudyGroupCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_GROUPS, ACT_MANAGE)),
):
    subdivision_id = await _require_direction(session, body.direction_id)
    if not context.allows_subdivision(subdivision_id, RES_GROUPS, ACT_MANAGE):
        raise HTTPException(
            status_code=403, detail="Направление вне вашей зоны доступа"
        )
    curator_ids = [*body.curator_ids, *body.student_curator_ids]
    await _validate_profile(session, body.profile_id, body.direction_id)
    await _validate_curators(session, context, curator_ids)
    repo = StudyGroupRepository(session)
    slug = await repo.make_slug(body.slug or body.title)
    group = await repo.create(
        title=body.title,
        slug=slug,
        direction_id=body.direction_id,
        profile_id=body.profile_id if body.profile_id is not None else (
            await DirectionRepository(session).get_by_id(body.direction_id)
        ).catalog_profile_id,
        course=body.course,
        education_level=body.education_level or "",
        max_chat_link=body.max_chat_link or "",
        mailing_email=body.mailing_email or "",
        reference_notes=(body.reference_notes or "").strip(),
    )
    if curator_ids:
        await repo.set_curators(group, curator_ids)
    await session.commit()
    fresh = await repo.get_by_id(group.id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="create",
        entity_type="study_group",
        entity_id=group.id,
        summary=f"Создана учебная группа: {group.title}",
        details_json={
            "direction_id": body.direction_id,
            "curator_ids": body.curator_ids,
            "student_curator_ids": body.student_curator_ids,
        },
    )
    return _serialize(fresh)


@router.put("/{group_id}")
async def update_study_group(
    group_id: int,
    body: StudyGroupUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_GROUPS, ACT_MANAGE)),
):
    repo = StudyGroupRepository(session)
    group = await repo.get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    _require_group_scope(context, group, ACT_MANAGE)
    await _apply_group_definition(session, repo, context, group, body)
    await _apply_group_memberships(session, repo, context, group, body)
    await session.commit()
    fresh = await repo.get_by_id(group_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="study_group",
        entity_id=group_id,
        summary=f"Изменена учебная группа: {fresh.title}",
        details_json={"slug": fresh.slug},
    )
    return _serialize(fresh)


@router.delete("/{group_id}")
async def delete_study_group(
    group_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Удаляет учебную группу; вместе с ней уходит и привязка её студентов."""
    if not context.is_system_admin:
        raise HTTPException(
            status_code=403,
            detail="Удаление учебных групп доступно только администратору",
        )
    repo = StudyGroupRepository(session)
    group = await repo.get_by_id(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Учебная группа не найдена")
    title = group.title
    await repo.delete(group)
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="study_group",
        entity_id=group_id,
        summary=f"Удалена учебная группа: {title}",
        details_json={},
    )
    return {"status": "deleted"}
