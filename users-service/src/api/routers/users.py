from __future__ import annotations

from fastapi import APIRouter, Depends

from src.api.dependencies import get_authorization_context, get_db_session
from src.api.serialization import subdivision_refs
from src.db.models import Account
from src.repositories.account_repository import AccountRepository
from src.services.policy import ACT_MANAGE, RES_ACCOUNTS, AuthorizationContext
from sqlalchemy.ext.asyncio import AsyncSession

# Read-only: «кто вообще может войти на сайт», for the administration overview.
#


router = APIRouter(prefix="/users", tags=["users"])


def _serialize(account: Account) -> dict:
    profile = account.profile
    return {
        "id": account.id,
        "username": account.username,
        "is_active": account.is_active,
        # Последний заход на сайт (вход или обновление сессии из браузера); None —
        # не заходил ни разу с момента появления поля.
        "last_login_at": (
            account.last_login_at.isoformat()
            if account.last_login_at is not None
            else None
        ),
        "profile_id": profile.id,
        "full_name": profile.full_name,
        "highest_role": profile.highest_role,
        "roles": [
            {"id": link.role.id, "code": link.role.code, "name": link.role.name}
            for link in profile.role_links
        ],
        "permissions": profile.permission_codes,
        "subdivisions": subdivision_refs(profile),
        "subdivision_ids": profile.subdivision_ids,
        # Показываем только наличие привязки; идентификаторы доступны администратору.
        "has_max_binding": profile.max_user_id is not None,
        "has_telegram_binding": profile.telegram_user_id is not None,
    }


@router.get("")
async def list_accounts(
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    if context.scope_for(RES_ACCOUNTS, ACT_MANAGE) is None:
        return {"items": []}
    accounts = await AccountRepository(session).list()
    visible = [a for a in accounts if context.can_manage_account(a.profile)]
    return {"items": [_serialize(a) for a in visible]}
