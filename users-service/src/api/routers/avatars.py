from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    get_authorization_context,
    get_current_identity,
    get_db_session,
    get_files_client,
)
from src.api.serialization import profile_mask, serialize_profile
from src.app_logger import get_app_logger
from src.config import Settings, get_settings
from src.db.models import Profile
from src.permissions.catalog import PERM_PROFILE_AVATAR_UPDATE_SELF
from src.repositories.profile_repository import ProfileRepository
from src.services.auth_service import VerifiedIdentity
from src.services.avatar_service import discard_avatar, set_profile_avatar
from src.services.files_client import FilesClient, FilesServiceError
from src.services.policy import ACT_UPDATE, RES_PROFILES, AuthorizationContext


router = APIRouter(tags=["avatars"])


async def _load_profile(session: AsyncSession, profile_id: int) -> Profile:
    profile = await ProfileRepository(session).get_by_id(profile_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Профиль не найден"
        )
    return profile


async def _load_editable_profile(
    session: AsyncSession, context: AuthorizationContext, profile_id: int
) -> Profile:
    profile = await _load_profile(session, profile_id)
    if not context.allows_profile(profile, RES_PROFILES, ACT_UPDATE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Профиль вне вашей зоны доступа",
        )
    return profile


async def _store(
    session: AsyncSession,
    identity: VerifiedIdentity,
    context: AuthorizationContext,
    profile: Profile,
    file: UploadFile,
    *,
    files: FilesClient,
    settings: Settings,
    own: bool,
) -> dict:
    previous_file_id = await set_profile_avatar(
        profile, file, files=files, max_bytes=settings.avatar_max_bytes
    )
    await session.commit()

    await discard_avatar(previous_file_id, files=files)
    fresh = await ProfileRepository(session).get_by_id(profile.id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="profile",
        entity_id=profile.id,
        summary=(
            "Обновлён свой аватар"
            if own
            else f"Обновлён аватар профиля: {fresh.full_name}"
        ),
        details_json={"avatar_file_id": fresh.avatar_file_id},
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


async def _remove(
    session: AsyncSession,
    identity: VerifiedIdentity,
    context: AuthorizationContext,
    profile: Profile,
    *,
    files: FilesClient,
    own: bool,
) -> dict:
    previous_file_id = profile.avatar_file_id
    profile.avatar_file_id = None
    await session.commit()
    await discard_avatar(previous_file_id, files=files)
    fresh = await ProfileRepository(session).get_by_id(profile.id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="profile",
        entity_id=profile.id,
        summary=(
            "Удалён свой аватар" if own else f"Удалён аватар профиля: {fresh.full_name}"
        ),
        details_json={"avatar_file_id": previous_file_id},
    )
    return serialize_profile(fresh, profile_mask(context, fresh), context)


def _require_self_avatar(context: AuthorizationContext) -> None:
    if not context.has(PERM_PROFILE_AVATAR_UPDATE_SELF):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
        )


@router.post("/me/avatar")
async def upload_my_avatar(
    file: UploadFile,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    files: FilesClient = Depends(get_files_client),
    settings: Settings = Depends(get_settings),
):
    _require_self_avatar(context)
    profile = await _load_profile(session, identity.user_id)
    return await _store(
        session,
        identity,
        context,
        profile,
        file,
        files=files,
        settings=settings,
        own=True,
    )


@router.delete("/me/avatar")
async def delete_my_avatar(
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    files: FilesClient = Depends(get_files_client),
):
    _require_self_avatar(context)
    profile = await _load_profile(session, identity.user_id)
    return await _remove(session, identity, context, profile, files=files, own=True)


@router.post("/profiles/{profile_id}/avatar")
async def upload_profile_avatar(
    profile_id: int,
    file: UploadFile,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    files: FilesClient = Depends(get_files_client),
    settings: Settings = Depends(get_settings),
):
    profile = await _load_editable_profile(session, context, profile_id)
    own = profile.id == identity.user_id
    return await _store(
        session,
        identity,
        context,
        profile,
        file,
        files=files,
        settings=settings,
        own=own,
    )


@router.delete("/profiles/{profile_id}/avatar")
async def delete_profile_avatar(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
    files: FilesClient = Depends(get_files_client),
):
    profile = await _load_editable_profile(session, context, profile_id)
    return await _remove(
        session,
        identity,
        context,
        profile,
        files=files,
        own=profile.id == identity.user_id,
    )


# -- reading ------------------------------------------------------------------------


@router.get("/profiles/{profile_id}/avatar")
async def get_profile_avatar(
    profile_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
    files: FilesClient = Depends(get_files_client),
):
    profile = await _load_profile(session, profile_id)
    if not context.can_view_profile(profile):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Профиль вне вашей зоны доступа",
        )
    if profile.avatar_file_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="У профиля нет аватара"
        )

    file_id = profile.avatar_file_id
    try:
        return await files.proxy_content(
            file_id,
            headers={
                "Cache-Control": "private, max-age=86400",
                "ETag": f'"avatar-{file_id}"',
            },
        )
    except FilesServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось получить аватар: {exc}",
        )
