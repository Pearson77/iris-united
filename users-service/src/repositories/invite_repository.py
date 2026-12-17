from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Profile, RegistrationInvite, now_utc

# Сколько свежих выдач просматривается, когда журнал фильтруют по статусу.
SCAN_WINDOW = 2000


class InviteRepository:
    """Хранилище одноразовых ссылок регистрации."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        token_hash: str,
        profile_id: int,
        created_by_id: int | None,
        expires_at: datetime | None,
    ) -> RegistrationInvite:
        invite = RegistrationInvite(
            token_hash=token_hash,
            profile_id=profile_id,
            created_by_id=created_by_id,
            expires_at=expires_at,
        )
        self.session.add(invite)
        await self.session.flush()
        return invite

    async def get_by_id(self, invite_id: int) -> RegistrationInvite | None:
        result = await self.session.execute(
            select(RegistrationInvite).where(RegistrationInvite.id == invite_id)
        )
        return result.scalar_one_or_none()

    async def lock_by_token_hash(self, token_hash: str) -> RegistrationInvite | None:
        """Забирает ссылку под блокировку строки — на время погашения.

        Блокировка нужна не ради самой ссылки, а ради гонки двух `/start` подряд:
        без неё оба увидели бы непогашенный токен, и второй продолжил бы привязку
        уже занятого профиля.
        """
        result = await self.session.execute(
            select(RegistrationInvite)
            .where(RegistrationInvite.token_hash == token_hash)
            # Профиль и его справочники загружаются через LEFT JOIN. PostgreSQL
            # запрещает блокировать nullable-сторону такого join, поэтому явно
            # блокируем только строку одноразовой ссылки.
            .with_for_update(of=RegistrationInvite)
        )
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        profile_ids: list[int] | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> list[RegistrationInvite]:
        """Журнал выдач, свежие сверху.

        `profile_ids=None` — без ограничения области (глобальное право);
        пустой список означает «доступных профилей нет» и честно даёт пустую выдачу.

        Статус вычисляемый, поэтому фильтруется в Python, а не в SQL: разложить
        `expires_at` в условие пришлось бы отдельно для каждого из четырёх случаев.
        Чтобы фильтр не превращался в чтение всей таблицы, из базы берётся окно
        свежих выдач — журнал и так показывает последние, а не всю историю.
        """
        if profile_ids is not None and not profile_ids:
            return []
        query = select(RegistrationInvite).order_by(
            RegistrationInvite.created_at.desc(), RegistrationInvite.id.desc()
        )
        if profile_ids is not None:
            query = query.where(RegistrationInvite.profile_id.in_(profile_ids))
        query = query.limit(limit if status is None else max(limit, SCAN_WINDOW))
        result = await self.session.execute(query)
        invites = list(result.scalars().unique().all())
        if status is None:
            return invites
        moment = now_utc()
        return [i for i in invites if i.status(moment) == status][:limit]

    async def active_for_profile(self, profile_id: int) -> RegistrationInvite | None:
        """Действующая ссылка профиля, если она уже выдана.

        Нужна не для переиспользования токена (его всё равно не восстановить), а
        чтобы выдача новой погасила прежнюю: две живые ссылки на одного человека
        означали бы, что отозванная первая продолжает работать.
        """
        moment = now_utc()
        result = await self.session.execute(
            select(RegistrationInvite)
            .where(RegistrationInvite.profile_id == profile_id)
            .where(RegistrationInvite.used_at.is_(None))
            .where(RegistrationInvite.revoked_at.is_(None))
            .order_by(RegistrationInvite.created_at.desc())
        )
        for invite in result.scalars().unique().all():
            if not invite.is_expired(moment):
                return invite
        return None

    async def revoke_active_for_profile(
        self, profile_id: int, *, moment: datetime | None = None
    ) -> int:
        """Гасит все действующие ссылки профиля и возвращает их число."""
        stamp = moment or now_utc()
        result = await self.session.execute(
            select(RegistrationInvite)
            .where(RegistrationInvite.profile_id == profile_id)
            .where(RegistrationInvite.used_at.is_(None))
            .where(RegistrationInvite.revoked_at.is_(None))
        )
        revoked = 0
        for invite in result.scalars().unique().all():
            if invite.is_expired(stamp):
                continue
            invite.revoked_at = stamp
            revoked += 1
        await self.session.flush()
        return revoked

    async def mark_used(
        self, invite: RegistrationInvite, *, channel: str, user_id: int
    ) -> None:
        invite.used_at = now_utc()
        invite.used_channel = channel
        invite.used_user_id = user_id
        await self.session.flush()

    async def creators(self, invites: list[RegistrationInvite]) -> dict[int, Profile]:
        """Профили авторов выдач — для подписи «кто выдал» в журнале."""
        ids = sorted({i.created_by_id for i in invites if i.created_by_id is not None})
        if not ids:
            return {}
        result = await self.session.execute(select(Profile).where(Profile.id.in_(ids)))
        return {profile.id: profile for profile in result.scalars().unique().all()}
