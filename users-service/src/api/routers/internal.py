from __future__ import annotations

import logging
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt, StrictBool
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_db_session, require_internal_token
from src.app_logger import get_app_logger
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES
from src.db.models import (
    SUBDIVISION_TYPE_RANK,
    CHANNEL_MAX,
    FUNDING_TYPES,
    STUDENT_ROLE,
    Direction,
    Contact,
    ProfileContact,
    ProfileRole,
    Role,
    DirectionProfile,
    CatalogDirection,
    MessengerAccount,
    Profile,
    ProfileSubdivision,
    StudyGroup,
    Subdivision,
    profile_channel_column,
)
from src.repositories.invite_repository import InviteRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import StudyGroupRepository
from src.repositories.survey_repository import SurveyRepository
from src.resources import student_survey
from src.services.audience_service import (
    ActorScope,
    AudienceService,
    build_actor_scope,
    decode_course,
    restricts_group_students,
    restricts_placeholders,
)
from src.services.broadcast_policy import education_groups, group_reason, profile_reason, membership_fingerprint
from src.services.group_curator_context import build_group_curator_contexts
from src.services.invite_service import (
    TOKEN_MAX_LENGTH,
    is_well_formed,
    profile_kind,
    token_hash,
)
from src.services.messenger_identity import max_profile_identity
from src.services.participant_matching import ParticipantMatcher, ParticipantRow
from src.services.staff_directory import list_staff
from src.services.staff_matching import StaffMatcher, StaffRow
from src.services.policy import (
    build_context,
    personal_fields_hidden,
    profile_role_level,
    profile_subdivision_ids,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
    include_in_schema=False,
)


@router.get("/academic-statistics")
async def academic_statistics(channel: Literal["max", "telegram"], user_id: int = Query(gt=0),
    session: AsyncSession = Depends(get_db_session)):
    from src.services.academic_statistics import messenger_statistics
    return await messenger_statistics(session, channel, user_id)


@router.get("/birthdays/candidates")
async def birthday_candidates(on: date, session: AsyncSession = Depends(get_db_session)):
    from src.services.birthdays import candidates
    return {"items": await candidates(session, on)}


@router.get("/birthdays/candidates/{profile_id}")
async def birthday_candidate(profile_id: int, on: date,
    session: AsyncSession = Depends(get_db_session)):
    from src.services.birthdays import candidates
    return {"items": await candidates(session, on, profile_id)}


class BotUserUpsert(BaseModel):
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    user_id: int | None = None
    max_user_id: int | None = None
    surname: str = ""
    first_name: str = ""
    patronymic: str = ""
    full_name: str = ""

    @property
    def messenger_user_id(self) -> int | None:
        """Возвращает идентификатор пользователя мессенджера."""
        return self.user_id if self.user_id is not None else self.max_user_id


def _compose_full_name(surname: str, first_name: str, patronymic: str) -> str:
    return " ".join(part for part in (surname, first_name, patronymic) if part).strip()


class MessengerIdentityIn(BaseModel):
    """Снимок публичных полей мессенджера, не официальное ФИО."""

    channel: Literal["max", "telegram"] = CHANNEL_MAX
    user_id: StrictInt = Field(gt=0, le=2**63 - 1)
    first_name: str = Field(default="", max_length=255)
    last_name: str = Field(default="", max_length=255)
    display_name: str = Field(default="", max_length=512)
    username: str = Field(default="", max_length=255)


async def _link_messenger_account(
    session: AsyncSession, *, channel: str, user_id: int, profile_id: int
) -> None:
    """Оставляет у профиля не более одного актуального снимка канала."""
    await session.execute(
        update(MessengerAccount)
        .where(
            MessengerAccount.profile_id == profile_id,
            MessengerAccount.channel == channel,
            MessengerAccount.user_id != user_id,
        )
        .values(profile_id=None)
    )
    account = await session.scalar(
        select(MessengerAccount).where(
            MessengerAccount.channel == channel,
            MessengerAccount.user_id == user_id,
        )
    )
    if account is not None:
        account.profile_id = profile_id


@router.post("/messenger-identities")
async def upsert_messenger_identity(
    body: MessengerIdentityIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Сохраняет публичное имя, не изменяя кадровые поля профиля."""
    profile = await ProfileRepository(session).get_by_channel_user_id(
        body.channel, body.user_id
    )
    profile_id = profile.id if profile is not None else None
    if profile_id is not None:
        await session.execute(
            update(MessengerAccount)
            .where(
                MessengerAccount.profile_id == profile_id,
                MessengerAccount.channel == body.channel,
                MessengerAccount.user_id != body.user_id,
            )
            .values(profile_id=None)
        )

    statement = insert(MessengerAccount).values(
        profile_id=profile_id,
        channel=body.channel,
        user_id=body.user_id,
        first_name=body.first_name.strip(),
        last_name=body.last_name.strip(),
        display_name=body.display_name.strip(),
        username=body.username.strip(),
    )
    statement = statement.on_conflict_do_update(
        index_elements=[MessengerAccount.channel, MessengerAccount.user_id],
        set_={
            "profile_id": profile_id,
            "first_name": func.coalesce(
                func.nullif(statement.excluded.first_name, ""),
                MessengerAccount.first_name,
            ),
            "last_name": func.coalesce(
                func.nullif(statement.excluded.last_name, ""),
                MessengerAccount.last_name,
            ),
            "display_name": func.coalesce(
                func.nullif(statement.excluded.display_name, ""),
                MessengerAccount.display_name,
            ),
            "username": func.coalesce(
                func.nullif(statement.excluded.username, ""),
                MessengerAccount.username,
            ),
            "updated_at": func.now(),
        },
    )
    await session.execute(statement)
    await session.commit()
    return {"status": "ok", "profile_id": profile_id}


@router.post("/bot-users")
async def upsert_bot_user(
    body: BotUserUpsert, session: AsyncSession = Depends(get_db_session)
) -> dict:
    messenger_user_id = body.messenger_user_id
    if messenger_user_id is None:
        return {"status": "ignored", "reason": "no_user_id"}
    from src.services.messenger_identity import resolve_messenger_identity
    from src.db.models import ApprovedSecondaryMessengerBinding
    identity = await resolve_messenger_identity(session, body.channel, messenger_user_id)
    if identity is not None and identity.secondary:
        return {"status": "ok", "profile_id": identity.profile.id, "created": False}
    column = profile_channel_column(body.channel)
    profiles = ProfileRepository(session)
    roles = RoleRepository(session)
    profile = await profiles.get_by_channel_user_id(body.channel, messenger_user_id)
    if identity is None and profile is not None and await session.get(
        ApprovedSecondaryMessengerBinding, (profile.id, body.channel)
    ) is not None:
        return {"status": "ignored", "reason": "secondary_binding_unavailable"}
    full_name = body.full_name or _compose_full_name(
        body.surname, body.first_name, body.patronymic
    )

    created = False
    if profile is None:
        profile = await profiles.create(
            **{column: messenger_user_id},
            surname=body.surname,
            first_name=body.first_name,
            patronymic=body.patronymic,
            full_name=full_name or f"{body.channel.upper()} {messenger_user_id}",
        )
        created = True

        existing_role_ids: list[int] = []
    else:
        if body.surname:
            profile.surname = body.surname
        if body.first_name:
            profile.first_name = body.first_name
        if body.patronymic:
            profile.patronymic = body.patronymic
        if full_name:
            profile.full_name = full_name

        existing_role_ids = [role.id for role in profile.roles]

    student_role = await roles.get_by_code(STUDENT_ROLE)
    if student_role is not None and student_role.id not in existing_role_ids:
        await profiles.set_roles(profile, existing_role_ids + [student_role.id])

    await session.commit()
    return {"status": "ok", "profile_id": profile.id, "created": created}


class AudienceItemIn(BaseModel):
    type: str
    ids: list[int] = []
    codes: list[str] = []


class AudienceResolveIn(BaseModel):
    items: list[AudienceItemIn] = []
    # Права автора из X-User-Id вычисляются здесь и ограничивают каждый элемент.
    actor_id: int | None = None
    # Системный контекст доступен только планировщику по внутреннему токену.
    system_context: bool = False
    students_only: bool = False


async def _email_actor_scope(session: AsyncSession, actor_id: int | None, *, system_context=False):
    actor = await ProfileRepository(session).get_by_id(actor_id) if actor_id else None
    permissions = set(actor.permission_codes) if actor else set()
    scope = build_actor_scope(actor, permissions)
    if (system_context or not actor or
            not actor.is_active or not actor.account or not actor.account.is_active or scope.is_empty):
        raise HTTPException(403, "Нет права отправлять с iripnews@mirea.ru")
    return permissions, scope


class BroadcastEligibilityTarget(BaseModel):
    profile_id: StrictInt | None = None
    group_id: StrictInt | None = None
    max_user_id: StrictInt | None = None
    telegram_user_id: StrictInt | None = None
    email: str = ""
    student_audience: bool = False
    kind: Literal["person", "conversation", "entrant"] = "person"


class BroadcastEligibilityIn(BaseModel):
    actor_id: StrictInt | None = None
    system_context: bool = False
    targets: list[BroadcastEligibilityTarget] = Field(default_factory=list, max_length=1000)


@router.post("/broadcast/delivery-eligibility")
async def broadcast_delivery_eligibility(body: BroadcastEligibilityIn, session: AsyncSession = Depends(get_db_session)):
    """Live broadcast gate, also applied to stale/manual identities. No contacts returned."""
    repository = ProfileRepository(session)
    if body.system_context and body.actor_id is None:
        scope = ActorScope(institute_wide=True)
    else:
        _, scope = await _email_actor_scope(session, body.actor_id)
    # Resolve the whole batch once. Per-target ORM loads repeated all eager
    # profile relationships hundreds of times and exceeded the sender timeout.
    profile_ids = {t.profile_id for t in body.targets if t.kind != "conversation" and t.profile_id}
    identity_ids = {}
    account_ids = {}
    for channel in ("max", "telegram"):
        values = {getattr(t, channel + "_user_id") for t in body.targets
                  if t.kind != "conversation" and getattr(t, channel + "_user_id") is not None}
        if values:
            for pid, value in await session.execute(select(Profile.id, getattr(Profile, channel + "_user_id")).where(
                    getattr(Profile, channel + "_user_id").in_(values))):
                identity_ids.setdefault((channel, value), set()).add(pid)
                profile_ids.add(pid)
            for pid, value in await session.execute(select(MessengerAccount.profile_id, MessengerAccount.user_id).where(
                    MessengerAccount.channel == channel, MessengerAccount.user_id.in_(values))):
                if pid:
                    account_ids.setdefault((channel, value), set()).add(pid)
                    profile_ids.add(pid)
    from src.services.broadcast_email_policy import verified_email_edges, email_owner_sets
    from src.db.models import BroadcastEmailOwnership
    addresses = {t.email for t in body.targets if t.kind != "conversation" and t.email}
    owners = await email_owner_sets(session, addresses) if addresses else {}
    for ids in owners.values():
        profile_ids.update(ids)
    by_id = {p.id: p for p in await repository.get_by_ids(sorted(profile_ids))}
    approved = await verified_email_edges(session, by_id.values()) if addresses else set()
    known_edges = {(p.profile_id, p.email) for p in await session.scalars(
        select(BroadcastEmailOwnership).where(BroadcastEmailOwnership.profile_id.in_(profile_ids)))} if addresses else set()
    invalidated = known_edges - approved
    group_ids = {t.group_id for t in body.targets if t.kind == "conversation" and t.group_id}
    groups = {g.id: g for g in await session.scalars(select(StudyGroup).where(StudyGroup.id.in_(group_ids)))} if group_ids else {}
    results = []
    for target in body.targets:
        reason = ""
        if target.kind == "conversation":
            group = groups.get(target.group_id)
            reason = group_reason(group)
            if not reason and not AudienceService._group_in_scope(group, scope):
                reason = "Учебная группа вне области доступа"
        else:
            ids = {target.profile_id} if target.profile_id else set()
            for channel, value in (("max", target.max_user_id), ("telegram", target.telegram_user_id)):
                if value is not None:
                    ids.update(identity_ids.get((channel, value), ()))
                    ids.update(account_ids.get((channel, value), ()))
            if target.email:
                ids.update(owners.get(target.email.strip().casefold(), ()))
            profiles = [by_id[pid] for pid in sorted(ids) if pid in by_id]
            if not profiles and target.kind != "entrant":
                reason = "Получатель не подтверждён"
            if target.profile_id and target.profile_id not in {p.id for p in profiles}:
                reason = "Профиль получателя не найден"
            if target.email:
                email_key = target.email.strip().casefold()
                if (target.profile_id, email_key) in invalidated:
                    reason = reason or "Подтверждение почтового адреса изменилось"
                exact_edge = (target.profile_id, email_key) in approved
                if exact_edge and target.max_user_id is None and target.telegram_user_id is None:
                    profiles = [p for p in profiles if p.id == target.profile_id]
                elif len(owners.get(email_key, set())) > 1:
                    reason = reason or "Неоднозначная привязка почтового адреса"
            for profile in profiles:
                reason = reason or profile_reason(profile, student_audience=target.student_audience)
                if not reason and profile.id != body.actor_id and not AudienceService._profile_in_scope(profile, scope):
                    reason = "Получатель вне области доступа"
            # A saved identity must still belong to its profile. Never send a
            # stale MAX/TG ID after a contact was moved or disconnected.
            primary = next((p for p in profiles if p.id == target.profile_id), None)
            if primary:
                if target.student_audience and target.group_id is not None and target.group_id not in {g.id for g in education_groups(primary)}:
                    reason = reason or "Учебная запись получателя изменилась"
                if target.email and target.email.strip().casefold() not in {
                    c.value.strip().casefold() for c in primary.contacts if c.type == "email"}:
                    reason = reason or "Привязка почты получателя изменилась"
                for channel, value in (("max", target.max_user_id), ("telegram", target.telegram_user_id)):
                    known = {getattr(primary, f"{channel}_user_id")}
                    known.update(a.user_id for a in primary.messenger_accounts if a.channel == channel)
                    if value is not None and value not in known:
                        reason = reason or "Привязка мессенджера получателя изменилась"
        results.append({"allowed": not bool(reason), "reason": reason})
    return {"authorized": True, "results": results}


class MailingCatalogResolveIn(BaseModel):
    actor_id: StrictInt


@router.post("/email/routing-catalog")
async def email_routing_catalog(body: MailingCatalogResolveIn, session: AsyncSession = Depends(get_db_session)):
    _, scope = await _email_actor_scope(session, body.actor_id)
    from src.services.mailing_catalog import current_catalog
    aliases, errors, version = await current_catalog(session)
    groups = {g.id: g for g in await session.scalars(select(StudyGroup))}
    allowed = [alias for alias in aliases if all(
        gid in groups and AudienceService._group_in_scope(groups[gid], scope)
        for gid in alias["leaf_group_ids"])]
    return {"authorized": True, "version": version, "aliases": allowed,
            "unverified_count": len(errors)}


class GroupEmailResolveIn(BaseModel):
    group_ids: list[StrictInt] = Field(default_factory=list, max_length=1000)
    actor_id: StrictInt


@router.post("/email/groups")
async def group_email_audience(body: GroupEmailResolveIn, session: AsyncSession = Depends(get_db_session)) -> dict:
    permissions, scope = await _email_actor_scope(session, body.actor_id)
    ids = sorted(set(body.group_ids))
    items = [{"type": "study_group", "ids": ids}]
    if any(i <= 0 for i in ids) or await AudienceService(session).scope_violations(items, scope):
        raise HTTPException(403, "Учебные группы вне области доступа")
    groups = list(await session.scalars(select(StudyGroup).where(StudyGroup.id.in_(ids)))) if ids else []
    if {g.id for g in groups} != set(ids):
        raise HTTPException(403, "Учебная группа не найдена или недоступна")
    addresses = {g.mailing_email.strip().lower() for g in groups if g.mailing_email.strip()}
    ambiguous = set(await session.scalars(
        select(func.lower(func.trim(StudyGroup.mailing_email)))
        .where(func.lower(func.trim(StudyGroup.mailing_email)).in_(addresses))
        .group_by(func.lower(func.trim(StudyGroup.mailing_email))).having(func.count() > 1)
    )) if addresses else set()
    contexts = await build_group_curator_contexts(session, ids, broadcast_only=True) if ids else {}
    if restricts_group_students(permissions):
        for context in contexts.values():
            context["students"] = []
            context["students_restricted"] = True
    profiles = await ProfileRepository(session).list() if groups else []
    reasons = {g.id: group_reason(g) or (
        "Состав почтового списка не подтверждён после обновления учебного реестра"
        if not g.mailing_verified_fingerprint or g.mailing_verified_fingerprint != membership_fingerprint(g, profiles) else "")
        for g in groups}
    return {"authorized": True, "groups": [{"group_id": g.id, "title": g.title,
            "mailing_email": "" if reasons[g.id] else g.mailing_email,
            "suppression_reason": reasons[g.id],
            "max_chat_link": g.max_chat_link or "", "group_curator_context": [contexts[g.id]] if g.id in contexts else [],
            "ambiguous": g.mailing_email.strip().lower() in ambiguous} for g in groups]}


@router.post("/email/audience")
async def email_audience(
    body: AudienceResolveIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Strict email resolver; legacy messenger payload/summary stays unchanged.

    The institutional mailbox is available within the actor's existing
    broadcast-create scope. Profile/account activity and current permissions
    are checked again for every planned recipient and immediately before SMTP.
    """
    permissions, scope = await _email_actor_scope(session, body.actor_id, system_context=body.system_context)
    service = AudienceService(session)
    items = [item.model_dump() for item in body.items]
    # An authorized author can test the shared mailbox to their own contacts.
    # This exception is strictly self-only; it never broadens a group/unit scope.
    self_items = [i for i in items if i["type"] == "person" and i["ids"] == [body.actor_id]]
    scoped_items = [i for i in items if i not in self_items]
    if await service.scope_violations(scoped_items, scope):
        raise HTTPException(403, "Почтовая аудитория вне области доступа")
    student_items = [i for i in scoped_items if i["type"] in {"study_group", "all_students", "course"}]
    other_items = [i for i in scoped_items if i not in student_items]
    recipients_by_id = {}
    other_ids = set()
    for branch, students_only, branch_scope in (
        (student_items, True, scope), (other_items, False, scope),
        (self_items, False, ActorScope(institute_wide=True)),
    ):
        if not branch:
            continue
        payload = await service.resolve(
            branch, branch_scope, restricted=restricts_placeholders(permissions),
            students_restricted=restricts_group_students(permissions),
        )
        for recipient in payload["recipients"]:
            recipients_by_id.setdefault(recipient["profile_id"], recipient)
            if not students_only:
                other_ids.add(recipient["profile_id"])
    recipients = list(recipients_by_id.values())
    ids = [int(r["profile_id"]) for r in recipients]
    query = select(Profile.id).where(Profile.id.in_(ids), Profile.is_active.is_(True))
    # AudienceService already verifies current source enrollments; staff/admin
    # roles do not erase a simultaneously confirmed student membership.
    active = set(await session.scalars(query)) if ids else set()
    emails: dict[int, list[str]] = {}
    if active:
        rows = await session.execute(
            select(ProfileContact.profile_id, Contact.value)
            .join(Contact, Contact.id == ProfileContact.contact_id)
            .where(ProfileContact.profile_id.in_(active), Contact.type == "email")
            .order_by(Contact.id)
        )
        for pid, value in rows:
            emails.setdefault(pid, []).append(value)
    recipients = [{**r, "emails": emails.get(r["profile_id"], [])}
                  for r in recipients if r["profile_id"] in active]
    values = {str(value).strip().lower() for addresses in emails.values() for value in addresses}
    ambiguous = set()
    if values:
        ambiguous = set(await session.scalars(
            select(func.lower(func.trim(Contact.value)))
            .join(ProfileContact, ProfileContact.contact_id == Contact.id)
            .join(Profile, Profile.id == ProfileContact.profile_id)
            .where(Contact.type == "email", Profile.is_active.is_(True),
                   func.lower(func.trim(Contact.value)).in_(values))
            .group_by(func.lower(func.trim(Contact.value)))
            .having(func.count(func.distinct(ProfileContact.profile_id)) > 1)
        ))
    from src.services.broadcast_email_policy import verified_email_edges, invalidated_email_edges
    current_profiles = await ProfileRepository(session).get_by_ids(list(active))
    from src.services.broadcast_policy import education_groups
    group_ids_by_profile = {p.id: [g.id for g in education_groups(p)
        if service._group_in_scope(g, scope)] for p in current_profiles}
    approved_edges = await verified_email_edges(session, current_profiles)
    invalidated = await invalidated_email_edges(session, current_profiles)
    for recipient in recipients:
        recipient["study_group_ids"] = group_ids_by_profile.get(recipient["profile_id"], [])
        recipient["ambiguous_emails"] = [value for value in recipient["emails"]
            if (recipient["profile_id"], str(value).strip().casefold()) in invalidated or (
                str(value).strip().lower() in ambiguous and
                (recipient["profile_id"], str(value).strip().casefold()) not in approved_edges)]
    return {"recipients": recipients, "authorized": True}


@router.post("/email/selected-groups")
async def selected_group_email_audience(
    body: AudienceResolveIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Resolve group lists for the same scoped audience, including empty groups.

    This endpoint does not depend on bot registration or messenger availability.
    Direct person/role targets keep their existing individual email semantics.
    """
    _, scope = await _email_actor_scope(session, body.actor_id, system_context=body.system_context)
    service = AudienceService(session)
    items = [item.model_dump() for item in body.items]
    supported = {"all_students", "study_group", "department", "direction", "course"}
    if any(item["type"] not in supported for item in items):
        raise HTTPException(400, "Неподдерживаемый тип групповой почтовой аудитории")
    if await service.scope_violations(items, scope):
        raise HTTPException(403, "Почтовая аудитория вне области доступа")
    available = (await service.options(scope))["study_groups"]

    def matches(group, item):
        kind, ids = item["type"], item["ids"]
        if kind == "all_students":
            return True
        if kind == "study_group":
            return group["id"] in ids
        if kind == "department":
            return group["subdivision_id"] in ids
        if kind == "direction":
            return group["direction_id"] in ids
        if kind == "course":
            return any(group["course"] == course and (level is None or group["education_level"] == level)
                       for course, level in map(decode_course, ids))
        return False

    ids = sorted({group["id"] for group in available if any(matches(group, item) for item in items)})
    return await group_email_audience(GroupEmailResolveIn(group_ids=ids, actor_id=body.actor_id), session)


@router.post("/audience/resolve")
async def resolve_audience(
    body: AudienceResolveIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Разрешает аудиторию рассылки в профили с запретом при неизвестном авторе."""
    profiles = ProfileRepository(session)
    actor = await profiles.get_by_id(body.actor_id) if body.actor_id else None
    permissions = set(actor.permission_codes) if actor else set()
    if body.system_context and actor is None:
        scope = ActorScope(institute_wide=True)
        # Планировщик рассылает от имени системы, а не куратора: сужать его
        # набор плейсхолдеров нечем и незачем.
        restricted = False
        students_restricted = False
    else:
        scope = build_actor_scope(actor, permissions)
        restricted = restricts_placeholders(permissions)
        # Состав группы отмерен не порогом рассылок, а правом видеть учебные
        # группы: куратору-преподавателю `{group_students}` положен, хотя
        # остальные сужённые плейсхолдеры ему по-прежнему приходят пустыми.
        students_restricted = restricts_group_students(permissions)
    service = AudienceService(session)
    payload = await service.resolve(
        [item.model_dump() for item in body.items],
        scope,
        restricted=restricted,
        students_restricted=students_restricted,
    )
    if body.students_only:
        ids = [int(r["profile_id"]) for r in payload["recipients"]]
        profiles = await ProfileRepository(session).get_by_ids(ids)
        active_students = {p.id for p in profiles if not profile_reason(p, student_audience=True)}
        payload["recipients"] = [r for r in payload["recipients"] if r["profile_id"] in active_students]
        deliverable = sum(r.get("max_user_id") is not None or r.get("telegram_user_id") is not None
                          for r in payload["recipients"])
        payload["summary"] = {"total": len(payload["recipients"]), "deliverable": deliverable,
                              "undeliverable": len(payload["recipients"]) - deliverable}
    return payload


@router.post("/audience/validate")
async def validate_audience(
    body: AudienceResolveIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Сообщает, входит ли выбранная аудитория в зону доступа автора.

    Разрешение аудитории чужое молча отбрасывает — рассылка не уходит не тем
    людям, но и автор не узнаёт, что выбрал недоступное. Этот ответ позволяет
    sender-service отказать явно ещё на предпросмотре и при сохранении.
    """
    profiles = ProfileRepository(session)
    actor = await profiles.get_by_id(body.actor_id) if body.actor_id else None
    if body.system_context and actor is None:
        return {"allowed": True, "rejected": []}
    scope = build_actor_scope(actor, set(actor.permission_codes) if actor else set())
    rejected = await AudienceService(session).scope_violations(
        [item.model_dump() for item in body.items], scope
    )
    return {"allowed": not rejected, "rejected": rejected}


@router.get("/roles")
async def list_roles(session: AsyncSession = Depends(get_db_session)) -> dict:
    """Отдаёт каталог ролей сервисам, которые выбирают аудиторию по ролям.

    Публичный `/roles` закрыт правом `access.roles.view.global`, а вызывающему
    сервису роли нужны на своей странице со своими правами (например, настройки
    отчётов приёмной кампании под `bots.view.global`). Права здесь нет — только
    идентификатор, код, название и описание.
    """
    roles = await RoleRepository(session).list()
    return {
        "items": [
            {
                "id": role.id,
                "code": role.code,
                "name": role.name,
                "description": role.description,
            }
            for role in roles
        ]
    }


@router.get("/profiles/{profile_id}/authorization")
async def profile_authorization(
    profile_id: int, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Возвращает нижестоящему сервису актуальный контекст авторизации профиля."""
    from src.services.authorization_snapshot import authorization_snapshot
    return await authorization_snapshot(session,profile_id)


def _login_candidate_dict(profile) -> dict:
    return {
        "profile_id": profile.id,
        "full_name": profile.full_name,
        "curated_groups": [link.study_group.title for link in profile.curator_links],
        "subdivisions": [subdivision.name for subdivision in profile.subdivisions],
    }


def _bound_profile_dict(profile) -> dict:
    """Данные для приветствия после привязки: имя-отчество и личная папка.

    Отдаётся только в ответе на успешный `login/bind` — то есть тому, кто уже
    доказал, что профиль его. В кандидатах поиска ссылки на папку нет намеренно:
    по чужому ФИО её знать незачем.
    """
    return {
        "profile_id": profile.id,
        "full_name": profile.full_name,
        "first_name": profile.first_name,
        "patronymic": profile.patronymic,
        "personal_folder_url": profile.personal_folder_url,
    }


# Кем человек назвался кнопкой в приветствии бота. «staff» — куратор-преподаватель или
# куратор-студент (у обоих есть роль сверх «Студента»), «student» — поступивший, у
# которого только она и есть.
Audience = Literal["staff", "student"]
AUDIENCE_STUDENT = "student"


def _is_unbound_staff(profile, channel: str = CHANNEL_MAX) -> bool:
    bound = getattr(profile, profile_channel_column(channel))
    return bound is None and bool(set(profile.role_codes) - {STUDENT_ROLE})


def _is_unbound_student(profile, channel: str = CHANNEL_MAX) -> bool:
    bound = getattr(profile, profile_channel_column(channel))
    return bound is None and STUDENT_ROLE in set(profile.role_codes)


def _is_unbound_for(profile, audience: str, channel: str = CHANNEL_MAX) -> bool:
    if audience == AUDIENCE_STUDENT:
        return _is_unbound_student(profile, channel)
    return _is_unbound_staff(profile, channel)


class LoginSearchIn(BaseModel):
    full_name: str = ""
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    audience: Audience = "staff"


@router.post("/login/search")
async def login_search(
    body: LoginSearchIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    repo = ProfileRepository(session)
    finder = (
        repo.find_unbound_students_by_name
        if body.audience == AUDIENCE_STUDENT
        else repo.find_unbound_staff_by_name
    )
    matches = await finder(body.full_name, channel=body.channel)

    if not matches:
        logger.info(
            "login search miss: channel=%s audience=%s query=%r",
            body.channel,
            body.audience,
            (body.full_name or "")[:200],
        )
    return {"candidates": [_login_candidate_dict(profile) for profile in matches]}


class LoginCandidateIn(BaseModel):
    profile_id: int
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    audience: Audience = "staff"


@router.post("/login/candidate")
async def login_candidate(
    body: LoginCandidateIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    repo = ProfileRepository(session)
    profile = await repo.get_by_id(body.profile_id)
    if profile is None or not _is_unbound_for(profile, body.audience, body.channel):
        return {"candidate": None}
    return {"candidate": _login_candidate_dict(profile)}


class LoginBindIn(BaseModel):
    profile_id: int
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    audience: Audience = "staff"

    user_id: int | None = None
    max_user_id: int | None = None

    @property
    def messenger_user_id(self) -> int | None:
        """Возвращает идентификатор пользователя мессенджера."""
        return self.user_id if self.user_id is not None else self.max_user_id


def _journal_bind(
    *,
    channel: str,
    messenger_user_id: int | None,
    profile_id: int,
    status: str,
    reason: str = "",
    full_name: str = "",
) -> None:
    outcome = "успешно" if status == "ok" else f"отказано ({reason or status})"
    get_app_logger().action(
        actor_type="user",
        actor_id=None,
        actor_name=f"{channel}:{messenger_user_id}",
        action="login_bind",
        entity_type="profile",
        entity_id=profile_id,
        summary=f"Привязка аккаунта {channel} к профилю #{profile_id} {full_name}: {outcome}".strip(),
        details_json={
            "channel": channel,
            "messenger_user_id": messenger_user_id,
            "profile_id": profile_id,
            "status": status,
            "reason": reason,
        },
    )


@router.post("/login/bind")
async def login_bind(
    body: LoginBindIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    messenger_user_id = body.messenger_user_id
    if messenger_user_id is None:
        return {"status": "not_found"}
    column = profile_channel_column(body.channel)
    repo = ProfileRepository(session)

    def refuse(status: str, reason: str = "", full_name: str = "") -> dict:
        """Формирует ответ об отказе в операции."""
        _journal_bind(
            channel=body.channel,
            messenger_user_id=messenger_user_id,
            profile_id=body.profile_id,
            status=status,
            reason=reason,
            full_name=full_name,
        )
        return {"status": status, **({"reason": reason} if reason else {})}

    if not await repo.lock_by_id(body.profile_id):
        return refuse("not_found")
    target = await repo.get_by_id(body.profile_id)
    if target is None:
        return refuse("not_found")
    from src.services.messenger_identity import resolve_messenger_identity, has_secondary_binding
    identity = await resolve_messenger_identity(session, body.channel, messenger_user_id)
    if identity is not None and identity.secondary:
        if identity.profile.id != target.id:
            return refuse("conflict", "messenger_id_in_use", target.full_name)
        return {"status": "ok", "profile_id": target.id, "profile": _bound_profile_dict(target)}
    if identity is None and await has_secondary_binding(session, body.channel, messenger_user_id):
        return refuse("conflict", "secondary_binding_unavailable")
    if getattr(target, column) == messenger_user_id:
        await _link_messenger_account(
            session,
            channel=body.channel,
            user_id=messenger_user_id,
            profile_id=target.id,
        )
        await session.commit()
        return {
            "status": "ok",
            "profile_id": target.id,
            "profile": _bound_profile_dict(target),
        }
    if getattr(target, column) is not None:
        return refuse("conflict", "target_already_linked", target.full_name)
    # Роль решает, кому вообще можно привязываться: студент — только через кнопку
    # «Студент», сотрудник — только через «Куратор». Иначе кнопка в приветствии была бы
    # украшением, а по чужому ФИО можно было бы занять профиль не своего вида.
    if not _is_unbound_for(target, body.audience, body.channel):
        return refuse("ineligible", "", target.full_name)
    holder = await repo.get_by_channel_user_id(body.channel, messenger_user_id)
    if holder is not None and holder.id != target.id:
        return refuse("conflict", "messenger_id_in_use", target.full_name)
    setattr(target, column, messenger_user_id)
    try:
        await _link_messenger_account(
            session,
            channel=body.channel,
            user_id=messenger_user_id,
            profile_id=target.id,
        )
        await session.flush()
        await session.commit()
    except IntegrityError:
        await session.rollback()
        logger.warning(
            "login bind lost a race on the unique messenger id: channel=%s profile_id=%s",
            body.channel,
            body.profile_id,
            exc_info=True,
        )
        return refuse("conflict", "messenger_id_in_use")
    _journal_bind(
        channel=body.channel,
        messenger_user_id=messenger_user_id,
        profile_id=target.id,
        status="ok",
        full_name=target.full_name,
    )
    return {
        "status": "ok",
        "profile_id": target.id,
        "profile": _bound_profile_dict(target),
    }


# -- одноразовые ссылки регистрации ------------------------------------------------------
#
# Ссылку выдаёт администратор (`/invites`), а гасит бот: профиль в токене уже назван,
# поэтому шаг с вводом ФИО пропускается и привязка происходит сразу.


class InviteRedeemIn(BaseModel):
    token: str = Field(default="", max_length=TOKEN_MAX_LENGTH)
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    user_id: int


def _journal_invite(
    *,
    channel: str,
    messenger_user_id: int,
    invite_id: int | None,
    profile_id: int | None,
    status: str,
    full_name: str = "",
) -> None:
    outcome = "успешно" if status == "ok" else f"отказано ({status})"
    target = f"профиля #{profile_id} {full_name}".strip() if profile_id else "профиля"
    get_app_logger().action(
        actor_type="user",
        actor_id=None,
        actor_name=f"{channel}:{messenger_user_id}",
        action="invite_redeem",
        entity_type="registration_invite",
        entity_id=invite_id,
        summary=f"Регистрация по ссылке для {target}: {outcome}",
        details_json={
            "channel": channel,
            "messenger_user_id": messenger_user_id,
            "invite_id": invite_id,
            "profile_id": profile_id,
            "status": status,
        },
    )


@router.post("/login/invite/redeem")
async def login_invite_redeem(
    body: InviteRedeemIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Гасит ссылку и привязывает к профилю аккаунт мессенджера.

    Отказ возвращается статусом, а не HTTP-ошибкой: боту нужно не «что-то пошло не
    так», а причина, по которой человеку показывают одно из четырёх разных
    сообщений. Промах по токену специально неотличим от истечения на стороне
    подбора: `not_found` отвечает и на выдуманный токен, и на удалённую выдачу.
    """
    token = (body.token or "").strip()
    invites = InviteRepository(session)
    profiles = ProfileRepository(session)

    def refuse(status: str, invite_id: int | None = None, profile_id: int | None = None,
               full_name: str = "") -> dict:
        _journal_invite(
            channel=body.channel,
            messenger_user_id=body.user_id,
            invite_id=invite_id,
            profile_id=profile_id,
            status=status,
            full_name=full_name,
        )
        return {"status": status}

    if not is_well_formed(token):
        return refuse("not_found")
    invite = await invites.lock_by_token_hash(token_hash(token))
    if invite is None:
        return refuse("not_found")
    if invite.revoked_at is not None:
        return refuse("revoked", invite.id, invite.profile_id)
    if invite.used_at is not None:
        return refuse("used", invite.id, invite.profile_id)
    if invite.is_expired():
        return refuse("expired", invite.id, invite.profile_id)

    if not await profiles.lock_by_id(invite.profile_id):
        return refuse("not_found", invite.id, invite.profile_id)
    target = await profiles.get_by_id(invite.profile_id)
    if target is None:
        return refuse("not_found", invite.id, invite.profile_id)
    if not target.is_active:
        return refuse("ineligible", invite.id, target.id, target.full_name)

    from src.services.messenger_identity import resolve_messenger_identity
    identity = await resolve_messenger_identity(session, body.channel, body.user_id)
    if identity is not None and identity.secondary:
        if identity.profile.id != target.id:
            return refuse("conflict", invite.id, target.id, target.full_name)
        await invites.mark_used(invite, channel=body.channel, user_id=body.user_id)
        await session.commit()
        return {"status": "ok", "profile_id": target.id, "profile": _bound_profile_dict(target),
                "is_student": profile_kind(target.role_codes) == "student"}

    column = profile_channel_column(body.channel)
    bound_to = getattr(target, column)
    if bound_to is not None and bound_to != body.user_id:
        return refuse("conflict", invite.id, target.id, target.full_name)
    holder = await profiles.get_by_channel_user_id(body.channel, body.user_id)
    if holder is not None and holder.id != target.id:
        # Этот аккаунт мессенджера уже занят другим профилем: ссылка настоящая, но
        # открыл её не тот человек — либо тот же, но уже зарегистрированный.
        return refuse("conflict", invite.id, target.id, target.full_name)

    if bound_to is None:
        setattr(target, column, body.user_id)
    try:
        await _link_messenger_account(
            session,
            channel=body.channel,
            user_id=body.user_id,
            profile_id=target.id,
        )
        await invites.mark_used(invite, channel=body.channel, user_id=body.user_id)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        logger.warning(
            "invite redeem lost a race on the unique messenger id: channel=%s profile_id=%s",
            body.channel,
            invite.profile_id,
            exc_info=True,
        )
        return refuse("conflict", invite.id, invite.profile_id)

    _journal_invite(
        channel=body.channel,
        messenger_user_id=body.user_id,
        invite_id=invite.id,
        profile_id=target.id,
        status="ok",
        full_name=target.full_name,
    )
    return {
        "status": "ok",
        "profile_id": target.id,
        "profile": _bound_profile_dict(target),
        # Служебная роль сильнее сохранённой роли студента: бывший студент,
        # ставший сотрудником, после регистрации не должен попадать в опрос.
        "is_student": profile_kind(target.role_codes) == "student",
    }


class MessengerLookupIn(BaseModel):
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    user_id: int


@router.post("/profiles/by-messenger")
async def profile_by_messenger(
    body: MessengerLookupIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    from src.services.messenger_identity import resolve_messenger_identity
    identity = await resolve_messenger_identity(session, body.channel, body.user_id)
    profile = identity.profile if identity is not None else None
    if profile is None:
        return {"profile": None}
    return {
        "profile": {
            "profile_id": profile.id,
            "full_name": profile.full_name,
            "max_user_id": profile.max_user_id,
            "telegram_user_id": profile.telegram_user_id,
            # Признак нужен боту на `/start`: только поступившего он возвращает в
            # незаконченный опрос, а не отвечает «вы уже зарегистрированы».
            "is_student": profile_kind(profile.role_codes) == "student",
        }
    }


class ScopeInfoIn(BaseModel):
    profile_ids: list[int] = []


def _scope_info(profile) -> dict:
    """Собирает данные, по которым sender-service считает область видимости диалога.

    `/internal/profiles/{id}/context` для этого не годится: он берёт подразделение
    только из `profile_subdivisions`, а у студента подразделение достаётся цепочкой
    группа -> направление -> подразделение.
    """
    group = profile.study_group
    is_student = group is not None or STUDENT_ROLE in profile.role_codes
    # Название старшей роли отдаём готовым: у кастомных ролей его знает только
    # эта база, и восстановить его по коду на стороне переписки нечем.
    highest = profile.highest_role
    role_name = next(
        (role.name for role in profile.roles if role.code == highest and role.name), ""
    )
    max_identity = max_profile_identity(profile)
    return {
        "profile_id": profile.id,
        "is_active": bool(profile.is_active and (profile.account is None or profile.account.is_active)),
        "full_name": profile.full_name,
        "kind": "student" if is_student else "employee",
        "role": highest or "",
        "role_name": role_name,
        # Ранг старшей роли. Нужен рассылкам: руководству кафедры не показывают
        # институтские рассылки дирекции, а сравнивать роли по коду на стороне
        # sender-service нечем -- уровни живут только в этой базе.
        "role_level": profile_role_level(profile),
        "study_group_id": profile.study_group_id,
        "study_group_title": group.title if group is not None else "",
        "subdivision_ids": sorted(profile_subdivision_ids(profile)),
        "study_group_subdivision_id": group.effective_subdivision_id if group is not None else None,
        "max_user_id": profile.max_user_id,
        "max_display_name": max_identity[1] if max_identity is not None else "",
        "telegram_user_id": profile.telegram_user_id,
    }


@router.post("/profiles/scope-info")
async def profiles_scope_info(
    body: ScopeInfoIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Отдаёт снимок принадлежности профилей: группа, подразделения, привязки ботов."""
    requested = sorted({pid for pid in body.profile_ids if pid > 0})
    if not requested:
        return {"items": []}
    profiles = await ProfileRepository(session).get_by_ids(requested)
    # Primary fields remain backward compatible. Additional channel IDs come
    # solely from the existing explicit, fingerprint-bound approval registry.
    from sqlalchemy.orm import aliased
    from sqlalchemy import exists
    from src.db.models import ProfileAlias,ApprovedSecondaryMessengerBinding
    from src.services.messenger_identity import binding_fingerprint
    aliases=dict((await session.execute(select(ProfileAlias.profile_id,ProfileAlias.canonical_profile_id)
        .where(ProfileAlias.profile_id.in_(requested)))).all())
    targets=set(requested)|set(aliases.values())
    owner=aliased(Profile);target=aliased(Profile);target_alias=aliased(ProfileAlias);other_link=aliased(ApprovedSecondaryMessengerBinding)
    rows=(await session.execute(select(ApprovedSecondaryMessengerBinding.channel,
        ApprovedSecondaryMessengerBinding.canonical_profile_id,ApprovedSecondaryMessengerBinding.owner_fingerprint,
        ApprovedSecondaryMessengerBinding.canonical_fingerprint,owner.max_user_id.label('owner_max'),
        owner.telegram_user_id.label('owner_telegram'),target.max_user_id.label('target_max'),target.telegram_user_id.label('target_telegram'))
        .join(owner,owner.id==ApprovedSecondaryMessengerBinding.owner_profile_id)
        .join(ProfileAlias,ProfileAlias.profile_id==owner.id)
        .join(target,target.id==ApprovedSecondaryMessengerBinding.canonical_profile_id)
        .outerjoin(target_alias,target_alias.profile_id==target.id)
        .where(ApprovedSecondaryMessengerBinding.enabled.is_(True),
            ApprovedSecondaryMessengerBinding.canonical_profile_id.in_(targets),
            ProfileAlias.canonical_profile_id==target.id,target.is_active.is_(True),target_alias.profile_id.is_(None),
            ~exists(select(other_link.owner_profile_id).where(other_link.owner_profile_id==target.id))))).mappings().all()
    approved={}
    for row in rows:
        channel=row['channel'];owner_id=row['owner_max']if channel=='max'else row['owner_telegram']
        target_id=row['target_max']if channel=='max'else row['target_telegram']
        if (row['owner_fingerprint']!=binding_fingerprint(channel,owner_id)
            or row['canonical_fingerprint']!=binding_fingerprint(channel,target_id)
            or not row['owner_fingerprint']or not row['canonical_fingerprint']):continue
        if type(owner_id)is int and owner_id>0:approved.setdefault((row['canonical_profile_id'],channel),set()).add(owner_id)
    items=[]
    for profile in profiles:
        item=_scope_info(profile)
        item['canonical_profile_id']=aliases.get(profile.id,profile.id)
        for channel in ['max','telegram']:
            primary=getattr(profile,channel+'_user_id');ids=set(approved.get((profile.id,channel),set()))
            if type(primary)is int and primary>0:ids.add(primary)
            item[channel+'_user_ids']=sorted(ids)
        items.append(item)
    return {"items":items}


class StudyGroupLookupIn(BaseModel):
    ids: list[int] = []
    # Автор рассылки, для которой снимается контекст группы. От его прав зависит
    # состав `curator_context`: список студентов группы виден тому, кому открыты
    # сами учебные группы (см. `restricts_group_students`).
    actor_id: int | None = None


@router.post("/study-groups/lookup")
async def study_groups_lookup(
    body: StudyGroupLookupIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Названия учебных групп по идентификаторам.

    Нужно sender-service, который привязывает к группе чат MAX: связь между
    сервисами идёт по значению, а название хранится снимком — тем же приёмом, что
    и `study_group_title` у диалога. Запрос заодно отвечает на вопрос «а есть ли
    такая группа»: несуществующего идентификатора в ответе просто не будет.
    """
    requested = sorted({int(value) for value in body.ids if value > 0})
    if not requested:
        return {"items": []}
    rows = (
        await session.execute(
            select(
                StudyGroup.id,
                StudyGroup.title,
                StudyGroup.direction_id,
                StudyGroup.max_chat_link,
                func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).label("subdivision_id"),
                # Подписи направления и кафедры: sender-service показывает их в
                # таблице чатов и выгружает в файл, а восстановить по id ему
                # нечем -- справочник структуры живёт только здесь. Префикс и
                # сокращение отдаются рядом с полными названиями: в таблице
                # нужны короткие, в выгрузке -- читаемые.
                func.coalesce(CatalogDirection.name, Direction.name).label("direction_name"),
                Direction.group_prefix,
                Direction.code.label("direction_code"),
                Subdivision.name.label("subdivision_name"),
                Subdivision.short_name.label("subdivision_short_name"),
            )
            .join(Direction, Direction.id == StudyGroup.direction_id)
            .outerjoin(DirectionProfile, Direction.catalog_profile_id == DirectionProfile.id)
            .outerjoin(CatalogDirection, DirectionProfile.direction_code == CatalogDirection.code)
            .join(Subdivision, Subdivision.id == func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id))
            .where(StudyGroup.id.in_(requested))
            .order_by(StudyGroup.title, StudyGroup.id)
        )
    ).all()
    curator_contexts = await build_group_curator_contexts(session, requested, broadcast_only=True)
    # Состав группы — плейсхолдер `{group_students}`. Порог здесь свой: право
    # видеть учебные группы, то есть та же карточка группы, где куратор-преподаватель
    # этот список и так читает. Без автора в запросе состав не отдаётся — он нужен
    # только рассылке, а титулы групп спрашивают и другие вызовы.
    actor = (
        await ProfileRepository(session).get_by_id(body.actor_id)
        if body.actor_id
        else None
    )
    if actor is None or restricts_group_students(set(actor.permission_codes)):
        for context in curator_contexts.values():
            context["students"] = []
            # Пустой список без пометки sender-service прочитал бы как «в группе
            # нет студентов» и написал бы это в беседу. Отказ по правам и
            # действительно пустая группа — разные вещи.
            context["students_restricted"] = True
    return {
        "items": [
            {
                "id": row.id,
                "title": row.title,
                "direction_id": row.direction_id,
                "max_chat_link": row.max_chat_link or "",
                "direction_name": row.direction_name,
                "direction_prefix": row.group_prefix or row.direction_code,
                "subdivision_id": row.subdivision_id,
                "subdivision_name": row.subdivision_name,
                "subdivision_short_name": (
                    row.subdivision_short_name or row.subdivision_name
                ),
                "curator_context": curator_contexts.get(int(row.id)) or {
                    "group_id": int(row.id), "group_title": row.title, "teacher_curators": [],
                    "student_curators": [], "students": [], "students_restricted": True},
            }
            for row in rows
        ]
    }


class StudyGroupSearchIn(BaseModel):
    query: str = Field(default="", max_length=120)
    limit: int = Field(default=5, ge=1, le=20)


@router.post("/study-groups/search")
async def study_groups_search(
    body: StudyGroupSearchIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Подбирает учебную группу по тому, что человек написал боту.

    Отдельно от `/study-groups/lookup`: тот отвечает на вопрос «что это за
    идентификатор» и тянет направление с кураторами, а здесь ищут по названию, и
    ничего этого в ответе не нужно.

    `truncated` — «подошло больше, чем показываем»: по вводу «ИК» подойдёт полкурса,
    и человека надо просить уточнить, а не заваливать кнопками.
    """
    matches, truncated = await StudyGroupRepository(session).search_loose(
        body.query, limit=body.limit
    )
    return {
        "items": [
            {
                "id": group.id,
                "title": group.title,
                "course": group.course,
                "education_level": group.education_level,
            }
            for group in matches
        ],
        "truncated": truncated,
    }


# -- заявки на регистрацию ---------------------------------------------------------------
#
# Заявку ведёт sender-service: её создаёт разговор в мессенджере, там же живёт решение
# администратора. Сюда приходит только результат — «завести профиль» или «привязать к
# существующему», — потому что профили и роли живут здесь.


class RegistrationApproveIn(BaseModel):
    """Одобренная администратором заявка из бота.

    `profile_id` пуст — профиля нет, его надо создать. Заполнен — бот промахнулся
    (чаще всего опечатка в ФИО), и человека привязывают к уже заведённому профилю.
    """

    request_id: int
    channel: Literal["max", "telegram"] = CHANNEL_MAX
    user_id: StrictInt = Field(gt=0, le=2**63 - 1)
    profile_id: int | None = None
    surname: str = Field(default="", max_length=255)
    first_name: str = Field(default="", max_length=255)
    patronymic: str = Field(default="", max_length=255)
    full_name: str = Field(default="", max_length=512)
    study_group_id: int | None = None
    funding_type: str = Field(default="", max_length=16)
    personal_number: str = Field(default="", max_length=32)
    # Кто одобрил. У внутреннего маршрута своей аутентификации пользователя нет:
    # решение приняли на стороне sender-service, а журнал должен назвать человека.
    actor_id: int | None = None
    actor_name: str = Field(default="", max_length=255)


def _journal_registration(
    *,
    channel: str,
    messenger_user_id: int,
    request_id: int,
    profile_id: int | None,
    status: str,
    reason: str = "",
    full_name: str = "",
    created: bool = False,
    actor_id: int | None = None,
    actor_name: str = "",
) -> None:
    outcome = "успешно" if status == "ok" else f"отказано ({reason or status})"
    what = "создан профиль студента" if created else "привязан профиль"
    get_app_logger().action(
        actor_type="admin",
        actor_id=actor_id,
        actor_name=actor_name or f"{channel}:{messenger_user_id}",
        action="registration_request_approve",
        entity_type="profile",
        entity_id=profile_id,
        summary=(
            f"Заявка на регистрацию #{request_id} ({full_name}): {what}, {outcome}"
        ).strip(),
        details_json={
            "channel": channel,
            "messenger_user_id": messenger_user_id,
            "request_id": request_id,
            "profile_id": profile_id,
            "status": status,
            "reason": reason,
            "created": created,
        },
    )


@router.post("/registration/approve")
async def registration_approve(
    body: RegistrationApproveIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Заводит студента по заявке из бота либо привязывает его к готовому профилю.

    Отказы отдаются статусом при HTTP 200 — как и остальное login-API: боту и
    админ-панели нужна причина, а не «что-то пошло не так».
    """
    repo = ProfileRepository(session)
    column = profile_channel_column(body.channel)

    def refuse(
        status: str,
        reason: str = "",
        *,
        holder: Profile | None = None,
        full_name: str = "",
    ) -> dict:
        """Формирует ответ об отказе и пишет его в журнал."""
        _journal_registration(
            channel=body.channel,
            messenger_user_id=body.user_id,
            request_id=body.request_id,
            profile_id=body.profile_id,
            status=status,
            reason=reason,
            full_name=full_name or (holder.full_name if holder else ""),
            actor_id=body.actor_id,
            actor_name=body.actor_name,
        )
        payload: dict = {"status": status}
        if reason:
            payload["reason"] = reason
        if holder is not None:
            # Кто занял идентификатор: по нему sender закрывает заявку, не спрашивая
            # администратора второй раз и не пугая человека повторным сообщением.
            payload["profile_id"] = holder.id
            payload["full_name"] = holder.full_name
        return payload

    from src.services.messenger_identity import resolve_messenger_identity, has_secondary_binding
    identity = await resolve_messenger_identity(session, body.channel, body.user_id)
    if identity is not None and identity.secondary:
        return refuse("conflict", "messenger_id_in_use", holder=identity.profile)
    if identity is None and await has_secondary_binding(session, body.channel, body.user_id):
        return refuse("conflict", "secondary_binding_unavailable")

    if body.funding_type and body.funding_type not in FUNDING_TYPES:
        return refuse("invalid", "invalid_funding_type")

    group: StudyGroup | None = None
    if body.study_group_id is not None:
        group = await session.get(StudyGroup, int(body.study_group_id))
        if group is None:
            return refuse("invalid_group")

    hide_personal = personal_fields_hidden()

    if body.profile_id is None:
        full_name = body.full_name.strip() or _compose_full_name(
            body.surname, body.first_name, body.patronymic
        )
        if not full_name:
            return refuse("invalid", "empty_name")
        holder = await repo.get_by_channel_user_id(body.channel, body.user_id)
        if holder is not None:
            # Человек успел зарегистрироваться сам, пока заявка ждала решения.
            return refuse("conflict", "messenger_id_in_use", holder=holder)
        role = await RoleRepository(session).get_by_code(STUDENT_ROLE)
        if role is None:
            return refuse("invalid", "student_role_missing")
        profile = await repo.create(
            surname=body.surname,
            first_name=body.first_name,
            patronymic=body.patronymic,
            full_name=full_name,
            personal_number="" if hide_personal else body.personal_number,
            funding_type=body.funding_type,
            is_active=True,
        )
        setattr(profile, column, body.user_id)
        await repo.set_roles(profile, [role.id])
        await repo.set_study_group(profile, body.study_group_id)
        try:
            await _link_messenger_account(
                session,
                channel=body.channel,
                user_id=body.user_id,
                profile_id=profile.id,
            )
            await session.flush()
            await session.commit()
        except IntegrityError:
            # Профиля до этого не было, блокировать было нечего: от двойного
            # одобрения защищают UNIQUE на `profiles.max_user_id` и на
            # `messenger_accounts(channel, user_id)`, а не проверка выше — между
            # SELECT и INSERT состояние успевает измениться.
            await session.rollback()
            logger.warning(
                "registration approve lost a race on the unique messenger id: "
                "channel=%s request_id=%s",
                body.channel,
                body.request_id,
                exc_info=True,
            )
            holder = await repo.get_by_channel_user_id(body.channel, body.user_id)
            return refuse("conflict", "messenger_id_in_use", holder=holder)
        fresh = await repo.get_by_id(profile.id)
        _journal_registration(
            channel=body.channel,
            messenger_user_id=body.user_id,
            request_id=body.request_id,
            profile_id=fresh.id,
            status="ok",
            full_name=fresh.full_name,
            created=True,
            actor_id=body.actor_id,
            actor_name=body.actor_name,
        )
        return {
            "status": "ok",
            "created": True,
            "profile_id": fresh.id,
            "profile": _bound_profile_dict(fresh),
            "study_group_title": group.title if group is not None else "",
        }

    if not await repo.lock_by_id(body.profile_id):
        return refuse("not_found")
    target = await repo.get_by_id(body.profile_id)
    if target is None:
        return refuse("not_found")
    if getattr(target, column) not in (None, body.user_id):
        return refuse("conflict", "target_already_linked", full_name=target.full_name)
    if not target.is_active or STUDENT_ROLE not in set(target.role_codes):
        # Привязать заявку студента к сотруднику или к отключённому профилю нельзя:
        # кнопка в приветствии уже сказала, кем человек себя считает.
        return refuse("ineligible", full_name=target.full_name)
    holder = await repo.get_by_channel_user_id(body.channel, body.user_id)
    if holder is not None and holder.id != target.id:
        return refuse("conflict", "messenger_id_in_use", holder=holder)
    setattr(target, column, body.user_id)
    if body.study_group_id is not None:
        # Администратор мог заодно поправить группу; пустое поле её не стирает.
        await repo.set_study_group(target, body.study_group_id)
    try:
        await _link_messenger_account(
            session,
            channel=body.channel,
            user_id=body.user_id,
            profile_id=target.id,
        )
        await session.flush()
        await session.commit()
    except IntegrityError:
        await session.rollback()
        logger.warning(
            "registration approve lost a race while linking an existing profile: "
            "channel=%s request_id=%s profile_id=%s",
            body.channel,
            body.request_id,
            body.profile_id,
            exc_info=True,
        )
        return refuse("conflict", "messenger_id_in_use")
    fresh = await repo.get_by_id(target.id)
    _journal_registration(
        channel=body.channel,
        messenger_user_id=body.user_id,
        request_id=body.request_id,
        profile_id=fresh.id,
        status="ok",
        full_name=fresh.full_name,
        actor_id=body.actor_id,
        actor_name=body.actor_name,
    )
    linked_group = group or fresh.study_group
    return {
        "status": "ok",
        "created": False,
        "profile_id": fresh.id,
        "profile": _bound_profile_dict(fresh),
        "study_group_title": linked_group.title if linked_group is not None else "",
    }


@router.get("/profiles/{profile_id}/context")
async def profile_context(
    profile_id: int, session: AsyncSession = Depends(get_db_session)
) -> dict:
    profiles = ProfileRepository(session)
    profile = await profiles.get_by_id(profile_id)
    if profile is None:
        return {
            "profile_id": profile_id,
            "full_name": "",
            "max_user_id": None,
            "telegram_user_id": None,
            "subdivision_id": None,
            "subdivision_name": "",
        }
    row = (
        await session.execute(
            select(Subdivision.id, Subdivision.name)
            .join(
                ProfileSubdivision, ProfileSubdivision.subdivision_id == Subdivision.id
            )
            .where(ProfileSubdivision.profile_id == profile_id)
            .order_by(Subdivision.id)
            .limit(1)
        )
    ).first()
    return {
        "profile_id": profile.id,
        "full_name": profile.full_name,
        "max_user_id": profile.max_user_id,
        "telegram_user_id": profile.telegram_user_id,
        "subdivision_id": row.id if row else None,
        "subdivision_name": row.name if row else "",
    }


# -- опрос поступивших ------------------------------------------------------------------
#
# Каталог вопросов и ответы живут здесь, а задаёт вопросы бот (sender-service): он
# отвечает за разговор в мессенджере, но не за то, что и о чём спрашивают.


@router.get("/survey/questions")
async def survey_questions() -> dict:
    return {
        "items": [student_survey.as_dict(item) for item in student_survey.SURVEY_QUESTIONS]
    }


class SurveyStateIn(BaseModel):
    profile_id: int
    channel: Literal["max", "telegram"] | None = None
    user_id: StrictInt | None = Field(default=None, gt=0)


def _survey_state(answered: set[str], chat_link: str = "") -> dict:
    upcoming = student_survey.next_question(answered)
    return {
        "next_question": student_survey.as_dict(upcoming) if upcoming else None,
        "answered_count": len(answered),
        "total": student_survey.TOTAL_QUESTIONS,
        "completed": upcoming is None,
        # Ссылка на чат учебной группы: бот отправляет её тем, кто дошёл до конца
        # опроса. Отдаётся вместе с состоянием, а не отдельным запросом, потому что
        # спрашивают её ровно в тот момент, когда состояние уже спросили.
        "chat_link": chat_link,
    }


async def _study_group_chat_link(session: AsyncSession, profile_id: int) -> str:
    """Ссылка на чат группы профиля; пусто, если группы или ссылки нет.

    Запрос точечный, а не через `ProfileRepository`: тот тянет роли, подразделения
    и кураторство, а состояние опроса спрашивают после каждого ответа.
    """
    link = (
        await session.execute(
            select(StudyGroup.max_chat_link)
            .join(Profile, Profile.study_group_id == StudyGroup.id)
            .where(Profile.id == profile_id)
        )
    ).scalar_one_or_none()
    return link or ""


@router.post("/survey/state")
async def survey_state(
    body: SurveyStateIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Место, на котором человек остановился: первый вопрос без ответа."""
    from src.services.messenger_identity import survey_reader_profile_id
    profile_id = await survey_reader_profile_id(session, body.profile_id, channel=body.channel, user_id=body.user_id)
    answered = await SurveyRepository(session).answered_ids(profile_id)
    return _survey_state(
        answered, await _study_group_chat_link(session, profile_id)
    )


class SurveyAnswerIn(BaseModel):
    profile_id: int
    question_id: str
    option_ids: list[str] = []
    text: str = ""
    skipped: bool = False
    channel: Literal["max", "telegram"] | None = None
    user_id: StrictInt | None = Field(default=None, gt=0)


@router.post("/survey/answer")
async def survey_answer(
    body: SurveyAnswerIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    from src.services.messenger_identity import survey_reader_profile_id
    profile_id = await survey_reader_profile_id(session, body.profile_id, channel=body.channel, user_id=body.user_id, writing=True)
    chat_link = await _study_group_chat_link(session, profile_id)
    question = student_survey.question(body.question_id)
    if question is None:
        return {"status": "unknown_question", **_survey_state(set(), chat_link)}
    repo = SurveyRepository(session)
    # Чужие коды вариантов отбрасываем молча: клавиатуру рисовали мы сами, а лишний
    # код в ответе означал бы устаревшее сообщение, а не осмысленный выбор.
    known = {option.id for option in question.options}
    await repo.upsert(
        profile_id,
        question.id,
        option_ids=[code for code in body.option_ids if code in known],
        text_answer=body.text.strip() if not question.is_choice else "",
        skipped=body.skipped,
    )
    await session.commit()
    answered = await repo.answered_ids(profile_id)
    # Баллов «Инициативного студента» регистрационный опрос не приносит: их
    # дают опросы из рассылок (sender-service, галочка «Опрос за баллы»).
    return {"status": "ok", **_survey_state(answered, chat_link)}


# -- мероприятия ---------------------------------------------------------------------
#
# events-service ведёт мероприятия института, но не знает ни людей, ни структуру:
# его база отдельная, и профили с кафедрами он видит только отсюда.


@router.get("/subdivisions")
async def internal_subdivisions(
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Плоский справочник кафедр.

    Нужен импорту плана мероприятий (сопоставить «Кафедра цифровых и аддитивных
    технологий» из XLSX с записью) и фильтрам отчётов. Ни людей, ни структуры
    ниже кафедры здесь нет намеренно: спрашивающему нужен именно справочник.
    """
    # Порядок — как везде: администрация, кафедры, остальные.
    type_rank = case(
        SUBDIVISION_TYPE_RANK, value=Subdivision.type, else_=len(SUBDIVISION_TYPE_RANK)
    )
    rows = (
        await session.execute(
            select(
                Subdivision.id,
                Subdivision.name,
                Subdivision.short_name,
                Subdivision.slug,
                Subdivision.type,
                Subdivision.parent_id,
            ).order_by(type_rank, Subdivision.name, Subdivision.id)
        )
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "name": row.name,
                "short_name": row.short_name,
                "slug": row.slug,
                "type": row.type,
                "parent_id": row.parent_id,
            }
            for row in rows
        ]
    }


class ParticipantIn(BaseModel):
    full_name: str = Field(default="", max_length=512)
    group_title: str = Field(default="", max_length=255)
    row_number: int = Field(default=0, ge=0)


class MatchParticipantsIn(BaseModel):
    # Пачкой, а не по человеку на запрос: в списке участников их до сотни, и
    # сотня HTTP-вызовов превратила бы загрузку файла в минуту ожидания.
    items: list[ParticipantIn] = Field(default_factory=list, max_length=2000)
    historical_identity_only: StrictBool = False


@router.post("/profiles/match-participants")
async def match_participants(
    body: MatchParticipantsIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Сопоставляет строки «ФИО + группа» из списка участников с профилями.

    Возвращает на каждую строку статус: `matched`, `ambiguous` (со списком
    кандидатов) или `not_found`. Неоднозначное разбирает человек — приписать
    участие однофамильцу дешевле всего и заметнее всего портит статистику
    уникальных студентов.
    """
    rows = [
        ParticipantRow(
            full_name=item.full_name,
            group_title=item.group_title,
            row_number=item.row_number,
        )
        for item in body.items
    ]
    if body.historical_identity_only:
        from src.services.historical_participant_identity import match_historical_identities
        return await match_historical_identities(session, rows)
    matches = await ParticipantMatcher(session).match(rows)
    return {"items": [match.as_dict() for match in matches]}


class StaffNameIn(BaseModel):
    full_name: str = Field(default="", max_length=512)
    subdivision_id: int | None = None
    key: str = Field(default="", max_length=64)


class MatchStaffIn(BaseModel):
    items: list[StaffNameIn] = Field(default_factory=list, max_length=2000)


@router.post("/profiles/match-staff")
async def match_staff(
    body: MatchStaffIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Сопоставляет ФИО ответственных за мероприятия с профилями сотрудников.

    Только точные совпадения (полное ФИО или фамилия с инициалами) и только
    однозначные: найденный профиль получает право вести мероприятие. Кафедра
    строки различает однофамильцев. На каждую строку -- `matched`,
    `ambiguous` или `not_found`; кандидатов не отдаём, выбор здесь не нужен.
    """
    rows = [
        StaffRow(
            full_name=item.full_name,
            subdivision_id=item.subdivision_id,
            key=item.key,
        )
        for item in body.items
    ]
    return {"items": await StaffMatcher(session).match(rows)}



class ProfileExportDetailsIn(BaseModel):
    profile_ids: list[int] = Field(default_factory=list, max_length=10000)
    actor_id: int = Field(gt=0)

@router.post("/profiles/export-details")
async def profile_export_details(body: ProfileExportDetailsIn, session: AsyncSession = Depends(get_db_session)):
    from src.services.policy import load_context
    from src.api.serialization import serialize_profile, profile_mask, contact_refs
    context = await load_context(session, body.actor_id)
    if not context.is_active:
        raise HTTPException(status_code=403, detail="Нет доступа к профилям")
    from src.db.models import ProfileAlias
    aliases = dict((await session.execute(select(ProfileAlias.profile_id, ProfileAlias.canonical_profile_id)
        .where(ProfileAlias.profile_id.in_(body.profile_ids)))).all())
    resolved = sorted({aliases.get(pid, pid) for pid in body.profile_ids})
    profiles = await ProfileRepository(session).get_by_ids(resolved)
    items = []
    for p in profiles:
        if not context.can_view_profile(p):
            continue
        mask = profile_mask(context, p)
        item = serialize_profile(p, mask, context)
        # Explicit export of contacts is governed by object permissions. The
        # temporary presentation flag still hides them on ordinary web cards.
        if mask.contacts:
            item["contacts"] = contact_refs(p)
        def group_details(group):
            return {
                "direction_name": group.direction.catalog_profile.direction.name if group.direction and group.direction.catalog_profile else (group.direction.name if group.direction else ""),
                "profile_name": group.direction_profile.name if group.direction_profile else (group.direction.name if group.direction else ""),
                "subdivision_name": group.effective_subdivision.name if group.effective_subdivision else "",
            }
        if p.study_group is not None:
            item["study_group"].update(group_details(p.study_group))
        groups = {link.study_group.id: link.study_group for link in p.broadcast_enrollments if link.study_group is not None}
        for group_item in item["current_study_groups"]:
            group = groups.get(group_item["id"])
            if group is not None:
                group_item.update(group_details(group))
        items.append(item)
        for old_id, canonical_id in aliases.items():
            if canonical_id == p.id:
                items.append({**item, 'id': old_id, 'canonical_profile_id': p.id})
    return {"items": items}


class DepartmentPeopleIn(BaseModel):
    subdivision_ids: list[int] = Field(default_factory=list, max_length=50)


@router.post("/events/department-people")
async def event_department_people(body: DepartmentPeopleIn, session: AsyncSession = Depends(get_db_session)):
    from src.db.models import Profile, ProfileSubdivision, StaffAppointment
    units = list(dict.fromkeys(body.subdivision_ids))
    departments = (await session.scalars(select(Subdivision).where(Subdivision.id.in_(units), Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES)))).all()
    appointments = (await session.scalars(select(StaffAppointment).where(StaffAppointment.subdivision_id.in_(units)))).all()
    positions = {}
    for appointment in appointments:
        positions.setdefault((appointment.profile_id, appointment.subdivision_id), []).append(appointment.position)
    appointed_ids = {a.profile_id for a in appointments}
    heads = {d.head_profile_id for d in departments if d.head_profile_id}
    people = (await session.scalars(select(Profile).where(Profile.is_active.is_(True), or_(
        Profile.id.in_(select(ProfileSubdivision.profile_id).where(ProfileSubdivision.subdivision_id.in_(units))),
        Profile.id.in_(appointed_ids | heads))))).unique().all()
    department_ids = set(await session.scalars(select(Subdivision.id).where(Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES))))
    def person(p, unit):
        if p is None:
            return None
        roles = {role.code: role.name for role in p.roles}
        job = next((roles[code] for code in ("academic_acting_department_head", "department_head", "academic_professor", "academic_associate_professor", "academic_senior_lecturer", "academic_assistant", "teacher", "educational_work_responsible", "curator") if code in roles), "Сотрудник кафедры")
        local_positions = positions.get((p.id, unit), [])
        if local_positions:
            priority = ["И. о. заведующего кафедрой", "Заведующий кафедрой", "Профессор", "Доцент", "Старший преподаватель", "Преподаватель", "Ассистент"]
            job = min(local_positions, key=lambda value: (priority.index(value) if value in priority else len(priority), value))
        return {"profile_id": p.id, "full_name": p.full_name, "position": job,
            "curated_group_count": len(p.curator_links), "role_codes": list(roles)}
    items = []
    by_id = {d.id: d for d in departments}
    for unit in units:
        d = by_id.get(unit)
        if d is None:
            continue
        staff = [p for p in people if (unit in p.subdivision_ids or (p.id, unit) in positions or p.id == d.head_profile_id)
            and set(p.role_codes) - {"student", "student_curator"}]
        head = next((p for p in staff if p.id == d.head_profile_id), None)
        if head is None and d.head_profile_id is None:
            candidates = [p for p in staff if unit in p.subdivision_ids and len(set(p.subdivision_ids) & department_ids) == 1
                and set(p.role_codes) & {"department_head", "academic_acting_department_head"}]
            head = candidates[0] if len(candidates) == 1 else None
        education = next((p for p in sorted(staff, key=lambda p: p.id)
            if unit in p.subdivision_ids and "educational_work_responsible" in p.role_codes), None)
        excluded = {p.id for p in (head, education) if p is not None}
        alternatives = sorted((p for p in staff if p.id not in excluded), key=lambda p: (-len(p.curator_links), p.id))
        accompany = education if education is not None and (head is None or education.id != head.id) else next(iter(alternatives), None)
        # Утверждённое пользователем исключение относится только к документам НЭ.
        # Реальные назначения заведующего и права сотрудника не меняются.
        signatory = head
        local_head_positions = positions.get((head.id, unit), []) if head else []
        acting = any(value.casefold().replace(" ", "").startswith("и.о.") for value in local_head_positions)
        if not local_head_positions:
            acting = head is not None and "academic_acting_department_head" in head.role_codes
        signature_role = "и. о. зав. кафедрой" if acting else "зав. кафедрой"
        control_exception = False
        if d.short_name == "НЭ":
            signatory = next((p for p in staff if p.full_name.strip() == "Миронов Алексей Николаевич"
                and "deputy_department_head" in p.role_codes), None)
            signature_role = "зам. зав. кафедрой"
            control_exception = True
        extra = {}
        if (d.short_name or '').strip().upper() == 'ЦАТ':
            # The department head signs/controls, but does not organize or
            # accompany CAT events. Keep real HR/VR assignments unchanged.
            eligible = [p for p in staff if head is None or p.id != head.id]
            def is_local_vr(p):
                return unit in p.subdivision_ids and 'educational_work_responsible' in p.role_codes
            def local_curated_count(p):
                return sum(link.study_group is not None and link.study_group.effective_subdivision_id == unit
                    for link in p.curator_links)
            eligible.sort(key=lambda p: (0 if is_local_vr(p) else 1, -local_curated_count(p), p.id))
            # An arbitrary HR colleague is not evidence of event responsibility.
            # Only confirmed VR staff or a curator may become an automatic default;
            # other staff remain candidates for preserving an explicit past choice.
            accompany = next((p for p in eligible if is_local_vr(p) or local_curated_count(p)), None)
            extra = {'event_responsible': person(accompany, unit),
                'organizer_candidates': [person(p, unit) for p in eligible]}
        items.append({"subdivision_id": unit, "name": d.name, "short_name": d.short_name,
            "head": person(head, unit), "education_responsible": person(education, unit), "accompanying": person(accompany, unit),
            "signatory": person(signatory, unit), "signature_role": signature_role, "control_exception": control_exception, **extra})
    return {"items": items}


class EventStudentSelectionRowIn(BaseModel):
    profile_id: int = Field(gt=0)
    study_group_id: int = Field(gt=0)


class EventGroupContextIn(BaseModel):
    group_ids: list[int] = Field(default_factory=list, max_length=500)


@router.post('/events/group-context')
async def event_group_context(body: EventGroupContextIn, session: AsyncSession = Depends(get_db_session)):
    from src.services.event_group_context import group_context
    return await group_context(session, body.group_ids)


class EventStudentDirectoryIn(BaseModel):
    action: Literal["catalog", "candidates", "resolve", "bulk"]
    selected_only: bool = False
    allowed_department_ids: list[int] = Field(default_factory=list, max_length=50)
    department_ids: list[int] = Field(default_factory=list, max_length=50)
    education_levels: list[str] = Field(default_factory=list, max_length=10)
    courses: list[str] = Field(default_factory=list, max_length=30)
    direction_ids: list[int] = Field(default_factory=list, max_length=100)
    program_ids: list[int] = Field(default_factory=list, max_length=100)
    group_ids: list[int] = Field(default_factory=list, max_length=300)
    selected_rows: list[EventStudentSelectionRowIn] = Field(default_factory=list, max_length=2000)
    search: str = Field(default="", max_length=120)
    sort: Literal["full_name", "group", "selected"] = "full_name"
    order: Literal["asc", "desc"] = "asc"
    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=50, ge=1, le=200)
    rows: list[EventStudentSelectionRowIn] = Field(default_factory=list, max_length=2000)


@router.post("/events/student-directory")
async def event_student_directory(body: EventStudentDirectoryIn, session: AsyncSession = Depends(get_db_session)):
    from src.services.event_student_directory import directory_catalog, directory_candidates, resolve_selection, directory_bulk
    if any(value <= 0 for value in [*body.allowed_department_ids, *body.department_ids]) or (body.allowed_department_ids and not set(body.department_ids) <= set(body.allowed_department_ids)):
        raise HTTPException(status_code=422, detail="Некорректный набор кафедр")
    for value in body.courses:
        pieces = value.rsplit(":", 1)
        if len(pieces) != 2 or not pieces[0] or not pieces[1].isdigit() or not 1 <= int(pieces[1]) <= 10:
            raise HTTPException(status_code=422, detail="Курс должен иметь вид bachelor:1")
    if body.action == "catalog":
        return await directory_catalog(session, body.allowed_department_ids)
    if body.action == "resolve":
        return await resolve_selection(session, body.allowed_department_ids, body.rows)
    if body.action == "bulk":
        return await directory_bulk(session, body)
    return await directory_candidates(session, body)

class StaffDirectoryIn(BaseModel):
    # None -- без фильтра; пустой список -- пустой ответ (пустая область не
    # расширяется до всего штата).
    subdivision_ids: list[int] | None = Field(default=None, max_length=1000)
    profile_ids: list[int] | None = Field(default=None, max_length=5000)


@router.post("/profiles/staff")
async def staff_directory(
    body: StaffDirectoryIn, session: AsyncSession = Depends(get_db_session)
) -> dict:
    """Справочник активных сотрудников: ФИО и подразделения.

    Нужен поиску научных статей (science-service): кандидаты для нечёткого
    сопоставления авторов и состав подразделений для области `unit`.
    """
    return {
        "items": await list_staff(
            session,
            subdivision_ids=body.subdivision_ids,
            profile_ids=body.profile_ids,
        )
    }
