from __future__ import annotations

from src.db.models import CHANNEL_MAX, Profile


def max_profile_identity(profile: Profile) -> tuple[int, str] | None:
    """Возвращает MAX ID и безопасную подпись ссылки на профиль.

    Снимок MAX предпочтителен, но для существующей привязки без снимка
    используется официальное имя. Поэтому старые зарегистрированные профили не
    теряют действие «Профиль в MAX» после включения новой функциональности.
    """
    if profile.max_user_id is None:
        return None
    account = next(
        (
            item
            for item in profile.messenger_accounts
            if item.channel == CHANNEL_MAX and item.user_id == profile.max_user_id
        ),
        None,
    )
    messenger_name = ""
    if account is not None:
        messenger_name = str(account.display_name or account.username or "").strip()
    label = messenger_name or profile.first_name.strip() or profile.full_name.strip()
    return int(profile.max_user_id), label or "Профиль в MAX"


"""Separate physical binding ownership from an explicitly approved person reader.

Do not replace ProfileRepository.get_by_channel_user_id with this resolver: its
callers include registration ownership checks and public identity snapshot writes.
"""
from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException

from src.db.models import ApprovedSecondaryMessengerBinding, Profile, ProfileAlias, profile_channel_column
from src.repositories.profile_repository import ProfileRepository


def binding_fingerprint(channel: str, user_id: int | None) -> str:
    if channel not in {"max", "telegram"} or user_id is None:
        return ""
    return sha256(f"{channel}:{int(user_id)}".encode("ascii")).hexdigest()


@dataclass(frozen=True)
class MessengerIdentity:
    owner_profile_id: int
    profile: Profile
    secondary: bool = False


async def has_secondary_binding(session: AsyncSession, channel: str, user_id: int) -> bool:
    if channel not in {"max", "telegram"}:
        return False
    return await session.scalar(select(ApprovedSecondaryMessengerBinding.owner_profile_id)
        .join(Profile, Profile.id == ApprovedSecondaryMessengerBinding.owner_profile_id)
        .where(ApprovedSecondaryMessengerBinding.channel == channel,
               getattr(Profile, profile_channel_column(channel)) == user_id).limit(1)) is not None


async def resolve_messenger_identity(session: AsyncSession, channel: str, user_id: int) -> MessengerIdentity | None:
    if channel not in {"max", "telegram"} or isinstance(user_id, bool) or user_id <= 0:
        return None
    owner = await ProfileRepository(session).get_by_channel_user_id(channel, user_id)
    if owner is None:
        return None
    link = await session.get(ApprovedSecondaryMessengerBinding, (owner.id, channel), populate_existing=True)
    alias = await session.get(ProfileAlias, owner.id)
    if link is None:
        # Never follow an unapproved alias, including a shadow using another channel.
        return None if alias else MessengerIdentity(owner.id, owner)
    if not link.enabled:
        # Staging a disabled approval must not change a still separate active profile.
        return MessengerIdentity(owner.id, owner) if alias is None and owner.is_active else None
    if alias is None or alias.canonical_profile_id != link.canonical_profile_id:
        return None
    target = await ProfileRepository(session).get_by_id(link.canonical_profile_id)
    if target is None or not target.is_active or target.id == owner.id:
        return None
    if await session.get(ProfileAlias, target.id) is not None:
        return None
    # Direct-only approval; chains are denied even when another link is disabled.
    if await session.scalar(select(ApprovedSecondaryMessengerBinding.owner_profile_id).where(
        ApprovedSecondaryMessengerBinding.owner_profile_id == target.id).limit(1)) is not None:
        return None
    column = profile_channel_column(channel)
    if (binding_fingerprint(channel, getattr(owner, column)) != link.owner_fingerprint
        or binding_fingerprint(channel, getattr(target, column)) != link.canonical_fingerprint
        or not link.owner_fingerprint or not link.canonical_fingerprint):
        return None
    return MessengerIdentity(owner.id, target, True)


async def survey_reader_profile_id(session: AsyncSession, profile_id: int, *, channel: str | None,
                                   user_id: int | None, writing: bool = False) -> int:
    """Old dialog IDs may map to a person, but cannot author a new answer alone."""
    alias = await session.get(ProfileAlias, profile_id)
    canonical = profile_id
    if alias is not None:
        links = (await session.scalars(select(ApprovedSecondaryMessengerBinding).where(
            ApprovedSecondaryMessengerBinding.owner_profile_id == profile_id,
            ApprovedSecondaryMessengerBinding.enabled.is_(True)))).all()
        canonical = None
        raw = await ProfileRepository(session).get_by_id(profile_id)
        for link in links:
            actor = getattr(raw, profile_channel_column(link.channel)) if raw else None
            identity = await resolve_messenger_identity(session, link.channel, actor) if actor is not None else None
            if identity is not None and identity.secondary:
                canonical = identity.profile.id
                break
        if canonical is None:
            raise HTTPException(409, 'Messenger identity is no longer available')
    if (channel is None) != (user_id is None):
        raise HTTPException(422, 'channel and user_id must be supplied together')
    if channel is not None:
        actor = await resolve_messenger_identity(session, channel, user_id)
        if actor is None or actor.profile.id != canonical:
            raise HTTPException(409, 'Messenger identity changed; restart registration')
    else:
        family = await session.scalar(select(ApprovedSecondaryMessengerBinding.owner_profile_id)
            .join(ProfileAlias, ProfileAlias.profile_id == ApprovedSecondaryMessengerBinding.owner_profile_id)
            .where((ApprovedSecondaryMessengerBinding.owner_profile_id == profile_id)
            | (ApprovedSecondaryMessengerBinding.canonical_profile_id == profile_id)).limit(1))
        if family is not None or alias is not None:
            raise HTTPException(409, 'Trusted messenger actor required for consolidated identity')
    return canonical
