from __future__ import annotations

import logging

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    get_auth_service,
    get_current_identity,
    get_db_session,
    request_context,
)
from src.api.serialization import avatar_url, serialize_profile
from src.app_logger import get_app_logger
from src.config import Settings, get_settings
from src.db.models import Account, Profile
from src.repositories.profile_repository import ProfileRepository
from src.services.auth_service import (
    AccountInactive,
    AuthService,
    ClientInfo,
    InvalidCredentials,
    VerifiedIdentity,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class IdentityResponse(BaseModel):
    user_id: int
    username: str

    profile_id: int
    full_name: str = ""
    surname: str = ""
    first_name: str = ""
    patronymic: str = ""
    roles: list[str]
    highest_role: str | None = None
    # Название старшей роли: фронтенд знает русские подписи только встроенных
    # ролей, а пользовательские подписаны только в базе.
    highest_role_name: str | None = None
    # Курирует ли человек хотя бы одну учебную группу. Раздел «Куратору» строится
    # вокруг «своих» групп, поэтому одних прав для него мало.
    curates_groups: bool = False
    permissions: list[str] = []

    avatar_url: str | None = None


def _identity_from_profile(account: Account, profile: Profile) -> IdentityResponse:
    return IdentityResponse(
        user_id=profile.id,
        username=account.username,
        profile_id=profile.id,
        full_name=profile.full_name,
        surname=profile.surname,
        first_name=profile.first_name,
        patronymic=profile.patronymic,
        roles=profile.role_codes,
        highest_role=profile.highest_role,
        highest_role_name=profile.highest_role_name,
        curates_groups=profile.curates_groups,
        permissions=profile.permission_codes,
        avatar_url=avatar_url(profile),
    )


def _set_session_cookies(
    response: Response, settings: Settings, access_token: str, refresh_token: str
) -> None:
    common = {
        "httponly": True,
        "secure": settings.cookie_secure,
        "samesite": settings.cookie_samesite,
        "domain": settings.cookie_domain or None,
        "path": "/",
    }
    response.set_cookie(
        ACCESS_COOKIE, access_token, max_age=settings.access_ttl_minutes * 60, **common
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.refresh_ttl_days * 24 * 60 * 60,
        **common,
    )


def _client_info(ctx: dict[str, str]) -> ClientInfo:
    """Тот же разбор заголовков, что идёт в журнал, — теперь ещё и в саму сессию,
    чтобы человек узнавал свои входы по браузеру, а не по префиксу токена."""
    return ClientInfo(
        user_agent=ctx.get("user_agent") or None, ip=ctx.get("ip") or None
    )


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        ACCESS_COOKIE, domain=settings.cookie_domain or None, path="/"
    )
    response.delete_cookie(
        REFRESH_COOKIE, domain=settings.cookie_domain or None, path="/"
    )


@router.post("/login", response_model=IdentityResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings),
):
    """Проверяет учётные данные и создаёт сессию."""
    ctx = request_context(request)
    try:
        result = await service.login(body.username, body.password, _client_info(ctx))
    except (InvalidCredentials, AccountInactive) as exc:
        logger.warning("failed login attempt for username=%s", body.username)
        get_app_logger().action(
            actor_type="admin",
            actor_id=None,
            actor_name=body.username,
            action="login_failed",
            entity_type="account",
            summary=f"Неудачная попытка входа: {body.username}",
            details_json={**ctx, "reason": type(exc).__name__},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный логин или пароль"
        )
    _set_session_cookies(response, settings, result.access_token, result.refresh_token)
    get_app_logger().action(
        actor_type="admin",
        actor_id=result.profile.id,
        actor_name=result.account.username,
        action="login",
        entity_type="account",
        entity_id=result.account.id,
        summary=f"Вход в систему: {result.account.username}",
        details_json={**ctx, "roles": result.profile.role_codes},
    )
    return _identity_from_profile(result.account, result.profile)


@router.post("/refresh", response_model=IdentityResponse)
async def refresh(
    request: Request,
    response: Response,
    users_refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings),
):
    """Обновляет токены пользовательской сессии."""
    if not users_refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Сессия не найдена"
        )
    ctx = request_context(request)
    try:
        result = await service.refresh(users_refresh_token, _client_info(ctx))
    except InvalidCredentials:
        _clear_session_cookies(response, settings)
        get_app_logger().action(
            actor_type="admin",
            actor_id=None,
            actor_name="",
            action="refresh_failed",
            entity_type="access_session",
            summary="Отклонён refresh-токен (недействителен или истёк)",
            details_json=ctx,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сессия недействительна или истекла",
        )
    _set_session_cookies(response, settings, result.access_token, result.refresh_token)
    get_app_logger().action(
        actor_type="admin",
        actor_id=result.profile.id,
        actor_name=result.account.username,
        action="refresh",
        entity_type="access_session",
        entity_id=result.account.id,
        summary=f"Обновление сессии: {result.account.username}",
        details_json=ctx,
    )
    return _identity_from_profile(result.account, result.profile)


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    users_access_token: str | None = Cookie(default=None, alias=ACCESS_COOKIE),
    users_refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings),
):
    """Завершает пользовательскую сессию."""
    identity = await service.verify(users_access_token) if users_access_token else None
    await service.logout(users_access_token, users_refresh_token)
    _clear_session_cookies(response, settings)
    if identity is not None:
        get_app_logger().action(
            actor_type="admin",
            actor_id=identity.user_id,
            actor_name=identity.username,
            action="logout",
            entity_type="account",
            entity_id=identity.user_id,
            summary=f"Выход из системы: {identity.username}",
            details_json=request_context(request),
        )
    return {"status": "ok"}


@router.get("/me", response_model=IdentityResponse)
async def me(identity: VerifiedIdentity = Depends(get_current_identity)):
    """Возвращает профиль текущего пользователя."""
    return IdentityResponse(
        user_id=identity.user_id,
        username=identity.username,
        profile_id=identity.user_id,
        full_name=identity.full_name,
        surname=identity.surname,
        first_name=identity.first_name,
        patronymic=identity.patronymic,
        roles=identity.roles,
        highest_role=identity.highest_role,
        highest_role_name=identity.highest_role_name,
        curates_groups=identity.curates_groups,
        permissions=identity.permissions,
        avatar_url=(
            f"/api/users/profiles/{identity.user_id}/avatar?v={identity.avatar_file_id}"
            if identity.avatar_file_id is not None
            else None
        ),
    )


@router.get("/me/profile")
async def me_profile(
    identity: VerifiedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
):
    profile = await ProfileRepository(session).get_by_id(identity.user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Профиль не найден"
        )
    return serialize_profile(profile)


UI_SCHEMES = ("", "violet", "green")


class PreferencesResponse(BaseModel):
    """Личные настройки интерфейса. Пустая строка — «не выбрано», портал берёт
    своё значение по умолчанию."""

    ui_scheme: str = ""


class PreferencesUpdate(BaseModel):
    ui_scheme: str = ""

    @field_validator("ui_scheme")
    @classmethod
    def _known_scheme(cls, v: str) -> str:
        if v not in UI_SCHEMES:
            raise ValueError(f"unknown ui_scheme '{v}'")
        return v


# Настройки оформления живут отдельно от /me/profile: они личные, а профиль
# сериализуется тем же кодом в списках и чужих карточках — там им не место.
@router.get("/me/preferences", response_model=PreferencesResponse)
async def me_preferences(
    identity: VerifiedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
):
    profile = await ProfileRepository(session).get_by_id(identity.user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Профиль не найден"
        )
    return PreferencesResponse(ui_scheme=profile.ui_scheme)


@router.put("/me/preferences", response_model=PreferencesResponse)
async def update_me_preferences(
    body: PreferencesUpdate,
    identity: VerifiedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
):
    profile = await ProfileRepository(session).get_by_id(identity.user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Профиль не найден"
        )
    profile.ui_scheme = body.ui_scheme
    await session.commit()
    return PreferencesResponse(ui_scheme=profile.ui_scheme)


@router.get("/verify")
async def verify(
    response: Response, identity: VerifiedIdentity = Depends(get_current_identity)
):
    response.headers["X-User-Id"] = str(identity.user_id)
    response.headers["X-User-Name"] = identity.username
    response.headers["X-User-Roles"] = ",".join(identity.roles)

    response.headers["X-User-Highest-Role"] = identity.highest_role or ""

    response.headers["X-User-Permissions"] = ",".join(identity.permissions)
    return {"status": "ok"}
