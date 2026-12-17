from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.db.models import (
    CHANNEL_MAX,
    CURATOR_ROLE,
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
    CuratorGroup,
    Profile,
    ProfileRole,
    Role,
    StudyGroup,
)
from src.services.broadcast_policy import education_groups, group_reason, profile_reason
from src.services.messenger_identity import max_profile_identity

_CONTACT_TYPES = ("email", "phone", "telegram", "vk")


def _alphabetical(value: object) -> str:
    return str(value or "").strip().casefold().replace("ё", "е")


def _student_sort_key(profile: Profile) -> tuple[str, str, str, int]:
    return (
        _alphabetical(profile.surname),
        _alphabetical(profile.first_name),
        _alphabetical(profile.patronymic),
        int(profile.id),
    )


def _student_payload(profile: Profile) -> dict[str, Any]:
    max_user_id = int(profile.max_user_id) if profile.max_user_id is not None else None
    max_display_name = ""
    if max_user_id is not None:
        account = next(
            (
                item
                for item in profile.messenger_accounts
                if item.channel == CHANNEL_MAX and item.user_id == max_user_id
            ),
            None,
        )
        max_display_name = str(account.display_name or "").strip() if account else ""
        if not max_display_name:
            max_display_name = (
                " ".join(
                    part.strip()
                    for part in (profile.surname, profile.first_name)
                    if part.strip()
                )
                or profile.full_name.strip()
            )

    return {
        "profile_id": int(profile.id),
        "full_name": profile.full_name,
        "surname": profile.surname,
        "first_name": profile.first_name,
        "patronymic": profile.patronymic,
        "max_user_id": max_user_id,
        "max_display_name": max_display_name,
    }


def _curator_payload(profile: Profile) -> dict[str, Any]:
    contacts: dict[str, list[str]] = {kind: [] for kind in _CONTACT_TYPES}
    for contact in profile.contacts:
        if contact.type in contacts and contact.value.strip():
            contacts[contact.type].append(contact.value.strip())
    for values in contacts.values():
        values[:] = sorted(dict.fromkeys(values), key=str.casefold)

    identity = max_profile_identity(profile)
    return {
        "profile_id": profile.id,
        "full_name": profile.full_name,
        "max_user_id": identity[0] if identity else None,
        "max_display_name": identity[1] if identity else "",
        "contacts": contacts,
    }


async def build_group_curator_contexts(
    session: AsyncSession, group_ids: Iterable[int], *, broadcast_only: bool = False
) -> dict[int, dict[str, Any]]:
    """Возвращает детерминированный снимок кураторов указанных групп."""
    requested = sorted({int(value) for value in group_ids if int(value) > 0})
    if not requested:
        return {}

    groups = (
        await session.execute(
            select(StudyGroup.id, StudyGroup.title)
            .where(StudyGroup.id.in_(requested))
            .order_by(StudyGroup.title, StudyGroup.id)
        )
    ).all()
    contexts: dict[int, dict[str, Any]] = {
        int(row.id): {
            "group_id": int(row.id),
            "group_title": row.title,
            "teacher_curators": [],
            "student_curators": [],
            "students": [],
        }
        for row in groups
    }
    if not contexts:
        return {}

    if broadcast_only:
        groups = list(await session.scalars(select(StudyGroup).where(StudyGroup.id.in_(contexts))))
        allowed_ids = {g.id for g in groups if not group_reason(g)}
        contexts = {gid: value for gid, value in contexts.items() if gid in allowed_ids}
    student_profiles = (
        (
            await session.execute(
                select(Profile)
                .join(ProfileRole, ProfileRole.profile_id == Profile.id)
                .join(Role, Role.id == ProfileRole.role_id)
                .where(
                    True if broadcast_only else Profile.study_group_id.in_(contexts),
                    Profile.is_active.is_(True),
                    True if broadcast_only else Role.code.in_((STUDENT_ROLE, STUDENT_CURATOR_ROLE)),
                )
                .options(selectinload(Profile.messenger_accounts))
            )
        )
        .scalars()
        .unique()
        .all()
    )
    for profile in sorted(student_profiles, key=_student_sort_key):
        if broadcast_only and profile_reason(profile, student_audience=True):
            continue
        group_ids = [g.id for g in education_groups(profile)] if broadcast_only else [profile.study_group_id]
        for group_id in group_ids:
            context = contexts.get(int(group_id or 0))
            if context is not None:
                context["students"].append(_student_payload(profile))

    links = (
        (
            await session.execute(
                select(CuratorGroup)
                .where(CuratorGroup.study_group_id.in_(contexts))
                .options(
                    selectinload(CuratorGroup.curator).selectinload(
                        Profile.role_links
                    ),
                    selectinload(CuratorGroup.curator).selectinload(
                        Profile.contact_links
                    ),
                    selectinload(CuratorGroup.curator).selectinload(
                        Profile.messenger_accounts
                    ),
                )
                .order_by(CuratorGroup.study_group_id, CuratorGroup.profile_id)
            )
        )
        .scalars()
        .unique()
        .all()
    )
    for link in links:
        context = contexts.get(int(link.study_group_id))
        if context is None:
            continue
        profile = link.curator
        if broadcast_only and profile_reason(profile):
            continue
        roles = set(profile.role_codes)
        payload = _curator_payload(profile)
        if CURATOR_ROLE in roles:
            context["teacher_curators"].append(payload)
        if STUDENT_CURATOR_ROLE in roles:
            context["student_curators"].append(payload)

    for context in contexts.values():
        for key in ("teacher_curators", "student_curators"):
            context[key].sort(
                key=lambda item: (
                    str(item.get("full_name") or "").casefold(),
                    int(item.get("profile_id") or 0),
                )
            )
    return contexts
