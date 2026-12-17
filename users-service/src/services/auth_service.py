from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.core.security import hash_password, is_legacy_hash, verify_password
from src.db.models import ADMIN_ROLE, Account, Profile
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.session_repository import SessionRepository


class InvalidCredentials(Exception):
    pass


class AccountInactive(Exception):
    pass


@dataclass(slots=True)
class ClientInfo:
    """Кто и откуда попросил сессию — то, что человек увидит в «Активных сессиях».

    Собирается из заголовков запроса (`request_context`), поэтому целиком под
    контролем клиента: показываем как есть, ни одного решения на этом не строим.
    """

    user_agent: str | None = None
    ip: str | None = None


@dataclass(slots=True)
class AuthResult:
    access_token: str
    refresh_token: str
    account: Account
    profile: Profile


@dataclass(slots=True)
class VerifiedIdentity:
    user_id: int
    username: str
    roles: list[str]
    highest_role: str | None
    permissions: list[str]

    full_name: str = ""
    surname: str = ""
    first_name: str = ""
    patronymic: str = ""

    # Название старшей роли: у пользовательских ролей его знает только база.
    highest_role_name: str | None = None
    # Курирует ли человек хотя бы одну учебную группу (раздел «Куратору»).
    curates_groups: bool = False

    avatar_file_id: int | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_expired(expires_at: datetime) -> bool:

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= _utcnow()


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.profiles = ProfileRepository(session)
        self.accounts = AccountRepository(session)
        self.roles = RoleRepository(session)
        self.sessions = SessionRepository(session)

    async def ensure_bootstrap(self) -> None:
        await self.roles.ensure_seed()
        existing_accounts = await self.accounts.list()
        if existing_accounts:
            return
        if (
            not self.settings.bootstrap_admin_username
            or not self.settings.bootstrap_admin_password
        ):
            return
        admin_role = await self.roles.get_by_code(ADMIN_ROLE)
        if admin_role is None:
            raise RuntimeError("bootstrap admin role is missing after role seeding")
        profile = await self.profiles.create(
            full_name=self.settings.bootstrap_admin_username
        )
        await self.accounts.create(
            profile_id=profile.id,
            username=self.settings.bootstrap_admin_username,
            password_hash=hash_password(self.settings.bootstrap_admin_password),
        )
        await self.profiles.set_roles(profile, [admin_role.id])

    async def login(
        self, username: str, password: str, client: ClientInfo | None = None
    ) -> AuthResult:
        """Проверяет учётные данные и создаёт сессию."""
        account = await self.accounts.get_by_username(username)
        if account is None:
            raise InvalidCredentials()
        if not verify_password(password, account.password_hash):
            raise InvalidCredentials()
        profile = account.profile
        if not account.is_active or not profile.is_active:
            raise AccountInactive()
        if is_legacy_hash(account.password_hash):
            account.password_hash = hash_password(password)
        return await self._issue_session(account, profile, client=client)

    async def _issue_session(
        self,
        account: Account,
        profile: Profile,
        *,
        client: ClientInfo | None = None,
        sid: str | None = None,
        created_at: datetime | None = None,
    ) -> AuthResult:
        """Выдать пару токенов одному устройству.

        `sid` и `created_at` передаются при обновлении сессии: устройство то же, что и
        было, меняются только токены — иначе в списке сессий каждая ротация выглядела
        бы как новый вход.
        """
        access_token = secrets.token_urlsafe(32)
        refresh_token = secrets.token_urlsafe(48)
        now = _utcnow()
        # Отметка последнего захода ставится здесь, а не в `login`: через эту же
        # точку проходит обновление токенов, и без неё «последний вход» у человека,
        # не выходившего из аккаунта месяц, показывал бы дату месячной давности.
        account.last_login_at = now
        device_sid = sid or uuid.uuid4().hex
        client = client or ClientInfo()
        await self.sessions.delete_expired(now)
        await self.sessions.create_access(
            access_token,
            account.id,
            account.username,
            now + timedelta(minutes=self.settings.access_ttl_minutes),
            sid=device_sid,
        )
        await self.sessions.create_refresh(
            refresh_token,
            account.id,
            account.username,
            now + timedelta(days=self.settings.refresh_ttl_days),
            sid=device_sid,
            user_agent=client.user_agent,
            ip=client.ip,
            created_at=created_at or now,
            last_seen_at=now,
        )
        return AuthResult(
            access_token=access_token,
            refresh_token=refresh_token,
            account=account,
            profile=profile,
        )

    async def refresh(
        self, refresh_token: str, client: ClientInfo | None = None
    ) -> AuthResult:
        """Обновляет токены пользовательской сессии."""
        record = await self.sessions.get_refresh(refresh_token)
        if record is None or _is_expired(record.expires_at):
            raise InvalidCredentials()
        account = await self.accounts.get_by_id(record.account_id)
        if account is None or not account.is_active or not account.profile.is_active:
            raise InvalidCredentials()
        # Клиентские данные переезжают на новую запись: запрос на обновление приходит
        # из того же браузера, но заголовков в нём может и не быть.
        carried = ClientInfo(
            user_agent=(
                client.user_agent if client and client.user_agent else record.user_agent
            ),
            ip=(client.ip if client and client.ip else record.ip),
        )
        sid = record.sid
        created_at = record.created_at
        await self.sessions.delete_refresh(refresh_token)
        await self.sessions.delete_all_access_for_account(account.id)
        return await self._issue_session(
            account, account.profile, client=carried, sid=sid, created_at=created_at
        )

    async def logout(self, access_token: str | None, refresh_token: str | None) -> None:
        """Завершает пользовательскую сессию."""
        if access_token:
            await self.sessions.delete_access(access_token)
        if refresh_token:
            await self.sessions.delete_refresh(refresh_token)

    async def verify(self, access_token: str) -> VerifiedIdentity | None:
        record = await self.sessions.get_access(access_token)
        if record is None or _is_expired(record.expires_at):
            return None
        account = await self.accounts.get_by_id(record.account_id)
        if account is None or not account.is_active:
            return None
        profile = account.profile
        if not profile.is_active:
            return None
        return VerifiedIdentity(
            user_id=profile.id,
            username=account.username,
            roles=profile.role_codes,
            highest_role=profile.highest_role,
            highest_role_name=profile.highest_role_name,
            curates_groups=profile.curates_groups,
            permissions=profile.permission_codes,
            full_name=profile.full_name,
            surname=profile.surname,
            first_name=profile.first_name,
            patronymic=profile.patronymic,
            avatar_file_id=profile.avatar_file_id,
        )
