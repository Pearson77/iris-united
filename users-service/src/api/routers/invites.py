"""Одноразовые ссылки регистрации в боте.

Ссылка выдаётся на конкретный профиль и заменяет собой ввод ФИО: по `/start` с
токеном бот привязывает аккаунт мессенджера сразу. Поэтому право здесь то же, что и
на управление доступом человека (`accounts.manage.*`), а не на просмотр профиля:
выдать ссылку — значит открыть кому-то вход в профиль.

Погашение живёт во внутреннем API (`/internal/login/invite/redeem`): его вызывает
sender-service, ведущий разговор в мессенджере.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    get_current_identity,
    get_db_session,
    require_scope,
)
from src.app_logger import get_app_logger
from src.config import Settings, get_settings
from src.db.models import INVITE_STATUSES, Profile, RegistrationInvite, now_utc
from src.repositories.invite_repository import InviteRepository
from src.repositories.profile_repository import ProfileRepository
from src.services.auth_service import VerifiedIdentity
from src.services.invite_service import (
    DEFAULT_TTL_HOURS,
    TTL_HOURS_MAX,
    TTL_HOURS_MIN,
    expires_at_for,
    new_token,
    profile_kind,
    resolve_bot_usernames,
    serialize_invite,
    token_hash,
)
from src.services.policy import (
    ACT_MANAGE,
    RES_ACCOUNTS,
    AuthorizationContext,
    list_filter,
)

router = APIRouter(prefix="/invites", tags=["invites"])

# Верхняя граница массовой выдачи — курс, а не институт: сотня ссылок ещё
# раздаётся руками, тысяча уже означает, что регистрацию надо запускать рассылкой.
BULK_LIMIT = 200


class InviteCreate(BaseModel):
    profile_id: int
    ttl_hours: int = Field(
        default=DEFAULT_TTL_HOURS, ge=TTL_HOURS_MIN, le=TTL_HOURS_MAX
    )


class InviteBulkCreate(BaseModel):
    profile_ids: list[int] = Field(default_factory=list)
    ttl_hours: int = Field(
        default=DEFAULT_TTL_HOURS, ge=TTL_HOURS_MIN, le=TTL_HOURS_MAX
    )


def _journal(
    identity: VerifiedIdentity,
    action: str,
    *,
    invite: RegistrationInvite,
    profile_name: str,
    summary: str,
) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action=action,
        entity_type="registration_invite",
        entity_id=invite.id,
        summary=summary,
        details_json={
            "invite_id": invite.id,
            "profile_id": invite.profile_id,
            "profile_name": profile_name,
            "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
        },
    )


async def _require_manageable_profile(
    session: AsyncSession, context: AuthorizationContext, profile_id: int
) -> Profile:
    profile = await ProfileRepository(session).get_by_id(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Профиль не найден")
    if not context.can_manage_account(profile):
        raise HTTPException(status_code=403, detail="Профиль вне вашей зоны доступа")
    return profile


async def _issue(
    session: AsyncSession,
    settings: Settings,
    *,
    profile: Profile,
    actor_id: int | None,
    ttl_hours: int,
) -> tuple[RegistrationInvite, str]:
    """Выдаёт ссылку профилю, погасив прежние действующие.

    Прежние гасятся не ради чистоты журнала: пока они живы, отозвать «ту, старую»
    невозможно — токена никто уже не помнит, а работает она по-прежнему.
    """
    repo = InviteRepository(session)
    await repo.revoke_active_for_profile(profile.id)
    token = new_token()
    invite = await repo.create(
        token_hash=token_hash(token),
        profile_id=profile.id,
        created_by_id=actor_id,
        expires_at=expires_at_for(ttl_hours),
    )
    return invite, token


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_invite(
    body: InviteCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
    settings: Settings = Depends(get_settings),
) -> dict:
    profile = await _require_manageable_profile(session, context, body.profile_id)
    if not profile.is_active:
        raise HTTPException(
            status_code=400,
            detail="Профиль отключён — сначала включите его, потом выдавайте ссылку",
        )
    invite, token = await _issue(
        session,
        settings,
        profile=profile,
        actor_id=identity.user_id,
        ttl_hours=body.ttl_hours,
    )
    await session.commit()
    bot_usernames = await resolve_bot_usernames(settings)
    _journal(
        identity,
        "invite_create",
        invite=invite,
        profile_name=profile.full_name,
        summary=f"Выдана ссылка регистрации для профиля #{profile.id} {profile.full_name}",
    )
    return serialize_invite(
        invite,
        profile_name=profile.full_name,
        profile_is_student=profile_kind(profile.role_codes) == "student",
        creator_name=identity.username,
        token=token,
        settings=settings,
        bot_usernames=bot_usernames,
    )


@router.post("/bulk", status_code=status.HTTP_201_CREATED)
async def create_invites_bulk(
    body: InviteBulkCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Массовая выдача — например, всей учебной группе разом.

    Профиль вне зоны доступа не роняет всю выдачу, а попадает в `skipped`: иначе
    одна чужая строка в списке группы оставляла бы куратора вообще без ссылок.
    """
    requested = list(dict.fromkeys(body.profile_ids))
    if not requested:
        raise HTTPException(status_code=400, detail="Не выбран ни один профиль")
    if len(requested) > BULK_LIMIT:
        raise HTTPException(
            status_code=400,
            detail=f"За один раз можно выдать не больше {BULK_LIMIT} ссылок",
        )

    profiles = {
        profile.id: profile
        for profile in await ProfileRepository(session).get_by_ids(requested)
    }
    bot_usernames = await resolve_bot_usernames(settings)
    items: list[dict] = []
    skipped: list[dict] = []
    for profile_id in requested:
        profile = profiles.get(profile_id)
        if profile is None:
            skipped.append(
                {"profile_id": profile_id, "full_name": "", "reason": "not_found"}
            )
            continue
        if not context.can_manage_account(profile):
            skipped.append(
                {
                    "profile_id": profile_id,
                    "full_name": profile.full_name,
                    "reason": "forbidden",
                }
            )
            continue
        if not profile.is_active:
            skipped.append(
                {
                    "profile_id": profile_id,
                    "full_name": profile.full_name,
                    "reason": "inactive",
                }
            )
            continue
        invite, token = await _issue(
            session,
            settings,
            profile=profile,
            actor_id=identity.user_id,
            ttl_hours=body.ttl_hours,
        )
        items.append(
            serialize_invite(
                invite,
                profile_name=profile.full_name,
                profile_is_student=profile_kind(profile.role_codes) == "student",
                creator_name=identity.username,
                token=token,
                settings=settings,
                bot_usernames=bot_usernames,
            )
        )
    await session.commit()
    if items:
        get_app_logger().action(
            actor_type="user",
            actor_id=identity.user_id,
            actor_name=identity.username,
            action="invite_create_bulk",
            entity_type="registration_invite",
            entity_id=None,
            summary=f"Выдано ссылок регистрации: {len(items)}",
            details_json={
                "profile_ids": [item["profile_id"] for item in items],
                "skipped": skipped,
                "ttl_hours": body.ttl_hours,
            },
        )
    return {"items": items, "skipped": skipped}


@router.get("")
async def list_invites(
    profile_id: int | None = None,
    invite_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=200, ge=1, le=1000),
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
) -> dict:
    """Журнал выдач в зоне доступа вызывающего."""
    if invite_status is not None and invite_status not in INVITE_STATUSES:
        raise HTTPException(status_code=400, detail="Неизвестный статус ссылки")

    profiles = ProfileRepository(session)
    scope = list_filter(context, RES_ACCOUNTS, ACT_MANAGE)
    if scope is not None and scope.everything:
        allowed_ids: list[int] | None = None
    else:
        subdivision_ids = sorted(scope.subdivision_ids) if scope else []
        allowed_ids = [
            profile.id for profile in await profiles.list_scoped(subdivision_ids)
        ]
    if profile_id is not None:
        await _require_manageable_profile(session, context, profile_id)
        allowed_ids = [profile_id]

    repo = InviteRepository(session)
    invites = await repo.list(
        profile_ids=allowed_ids, status=invite_status, limit=limit
    )
    creators = await repo.creators(invites)
    return {
        "items": [
            serialize_invite(
                invite,
                profile_name=invite.profile.full_name if invite.profile else "",
                profile_is_student=(
                    profile_kind(invite.profile.role_codes) == "student"
                    if invite.profile
                    else False
                ),
                creator_name=(
                    creators[invite.created_by_id].full_name
                    if invite.created_by_id in creators
                    else ""
                ),
            )
            for invite in invites
        ]
    }


@router.post("/{invite_id}/revoke")
async def revoke_invite(
    invite_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_ACCOUNTS, ACT_MANAGE)),
) -> dict:
    repo = InviteRepository(session)
    invite = await repo.get_by_id(invite_id)
    if invite is None:
        raise HTTPException(status_code=404, detail="Ссылка не найдена")
    profile = await _require_manageable_profile(session, context, invite.profile_id)
    if invite.used_at is not None:
        raise HTTPException(
            status_code=400, detail="Ссылка уже использована — отзывать нечего"
        )
    if invite.revoked_at is None:
        invite.revoked_at = now_utc()
        await session.commit()
        _journal(
            identity,
            "invite_revoke",
            invite=invite,
            profile_name=profile.full_name,
            summary=f"Отозвана ссылка регистрации профиля #{profile.id} {profile.full_name}",
        )
    return serialize_invite(
        invite,
        profile_name=profile.full_name,
        profile_is_student=profile_kind(profile.role_codes) == "student",
    )
