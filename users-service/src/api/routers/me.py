"""Предоставляет безопасное самообслуживание профиля и учётной записи."""

from __future__ import annotations

from fastapi import APIRouter, Body, Cookie, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationInfo, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    get_authorization_context,
    get_current_identity,
    get_db_session,
)
from src.api.serialization import ProfileMask, serialize_profile
from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.security import hash_password, verify_password
from src.db.models import CONTACT_TYPES
from src.permissions.catalog import (
    PERM_ACCOUNT_MANAGE_SELF,
    PERM_PROFILE_CONTACTS_UPDATE_SELF,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.session_repository import SessionRepository
from src.services.auth_service import VerifiedIdentity
from src.services.contact_validation import normalize_contact_value
from src.services.policy import AuthorizationContext

router = APIRouter(prefix="/me", tags=["me"])


SELF_MASK = ProfileMask(contacts=True, account=True, technical=False)


class SelfContact(BaseModel):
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


class SelfContactsUpdate(BaseModel):

    contacts: list[SelfContact] = Field(default_factory=list)


class SelfPasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=255)
    new_password: str = Field(min_length=8, max_length=255)


def _require(context: AuthorizationContext, code: str) -> None:
    if not context.has(code):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
        )


async def _own_profile(session: AsyncSession, identity: VerifiedIdentity):
    profile = await ProfileRepository(session).get_by_id(identity.user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Профиль не найден"
        )
    return profile


@router.put("/contacts")
async def update_my_contacts(
    body: SelfContactsUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    _require(context, PERM_PROFILE_CONTACTS_UPDATE_SELF)
    # Пока действует временное сокрытие персональных данных, весь смысл этого
    # эндпоинта закрыт: контактов человек не видит, и «сохранить» ему нечего.
    # Отвечаем отказом, а не тихим 200 без записи, — молча делать вид, что
    # изменения приняты, хуже, чем честно сказать, что раздел недоступен.
    if get_settings().hide_personal_fields:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Редактирование контактов временно недоступно",
        )
    profile = await _own_profile(session, identity)
    repo = ProfileRepository(session)
    before = sorted((c.type, c.value) for c in profile.contacts)
    await repo.set_contacts(profile, [(c.type, c.value) for c in body.contacts])
    await session.commit()
    fresh = await repo.get_by_id(identity.user_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="profile",
        entity_id=identity.user_id,
        summary="Изменены свои контакты",
        details_json={
            "before": [list(pair) for pair in before],
            "after": [[c.type, c.value] for c in body.contacts],
        },
    )
    return serialize_profile(fresh, SELF_MASK)


@router.post("/password")
async def change_my_password(
    body: SelfPasswordChange,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    users_access_token: str | None = Cookie(default=None, alias=ACCESS_COOKIE),
    users_refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
):
    _require(context, PERM_ACCOUNT_MANAGE_SELF)
    accounts = AccountRepository(session)
    account = await accounts.get_by_profile_id(identity.user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="У профиля нет учётной записи")
    if not verify_password(body.current_password, account.password_hash):
        get_app_logger().action(
            actor_type="admin",
            actor_id=identity.user_id,
            actor_name=identity.username,
            action="password_change_failed",
            entity_type="account",
            entity_id=account.id,
            summary=f"Неудачная смена пароля: {identity.username}",
            details_json={},
        )
        raise HTTPException(status_code=400, detail="Текущий пароль указан неверно")
    account.password_hash = hash_password(body.new_password)
    sessions = SessionRepository(session)
    await sessions.delete_refresh_for_account_except(account.id, users_refresh_token)
    await sessions.delete_access_for_account_except(account.id, users_access_token)
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="account",
        entity_id=account.id,
        summary=f"Изменён свой пароль: {identity.username}",
        details_json={},
    )
    return {"status": "ok"}


def _isoformat(value) -> str | None:
    return value.isoformat() if value else None


@router.get("/sessions")
async def list_my_sessions(
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    users_refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
):
    _require(context, PERM_ACCOUNT_MANAGE_SELF)
    accounts = AccountRepository(session)
    account = await accounts.get_by_profile_id(identity.user_id)
    if account is None:
        return {"items": []}
    records = await SessionRepository(session).list_refresh_for_account(account.id)
    return {
        "items": [
            {
                "id": record.sid or record.token[:12],
                "user_agent": record.user_agent,
                "ip": record.ip,
                "created_at": _isoformat(record.created_at),
                "last_seen_at": _isoformat(record.last_seen_at),
                "expires_at": _isoformat(record.expires_at),
                "current": record.token == users_refresh_token,
            }
            for record in records
        ]
    }


@router.delete("/sessions/{sid}")
async def revoke_my_session(
    sid: str,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    users_refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
):
    _require(context, PERM_ACCOUNT_MANAGE_SELF)
    accounts = AccountRepository(session)
    account = await accounts.get_by_profile_id(identity.user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="У профиля нет учётной записи")
    sessions = SessionRepository(session)
    if users_refresh_token:
        current = await sessions.get_refresh(users_refresh_token)
        if current is not None and current.sid == sid:
            raise HTTPException(
                status_code=400, detail="Текущий сеанс завершается кнопкой «Выйти»"
            )
    removed = await sessions.delete_device(account.id, sid)
    if not removed:
        raise HTTPException(status_code=404, detail="Сессия не найдена")
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="access_session",
        entity_id=account.id,
        summary=f"Завершён свой сеанс на устройстве: {identity.username}",
        details_json={"sid": sid},
    )
    return {"status": "ok", "removed": removed}


@router.delete("/sessions")
async def revoke_my_sessions(
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    keep_current: bool = Body(default=True, embed=True),
    users_access_token: str | None = Cookie(default=None, alias=ACCESS_COOKIE),
    users_refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
):
    _require(context, PERM_ACCOUNT_MANAGE_SELF)
    accounts = AccountRepository(session)
    account = await accounts.get_by_profile_id(identity.user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="У профиля нет учётной записи")
    sessions = SessionRepository(session)
    # Считаем завершённые УСТРОЙСТВА (refresh-строки): именно они показаны человеку
    # как сессии, и число в «Завершено сессий: N» должно совпадать со списком.
    removed = await sessions.delete_refresh_for_account_except(
        account.id, users_refresh_token if keep_current else None
    )
    await sessions.delete_access_for_account_except(
        account.id, users_access_token if keep_current else None
    )
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="access_session",
        entity_id=account.id,
        summary=f"Завершены свои сессии: {identity.username}",
        details_json={"removed": removed, "kept_current": keep_current},
    )
    return {"status": "ok", "removed": removed}
