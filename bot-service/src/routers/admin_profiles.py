from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from src.app_logger import get_app_logger
from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, CHANNELS
from src.dependencies import (
    current_user_id,
    get_max_client,
    get_telegram_client,
    require_permission,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/profiles", tags=["bot-profiles"])

VIEW = require_permission("bots.view.global", "bots.manage.global")
MANAGE = require_permission("bots.manage.global")

MAX_AVATAR_SIZE = 5 * 1024 * 1024
ALLOWED_AVATAR_TYPES = {"image/jpeg", "image/png"}


class BotProfileUpdateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=16000)


def _known_channel(channel: str) -> str:
    if channel not in CHANNELS:
        raise HTTPException(status_code=404, detail="Неизвестный канал")
    return channel


def _client(request: Request, channel: str) -> Any:
    return (
        get_max_client(request)
        if channel == CHANNEL_MAX
        else get_telegram_client(request)
    )


def _public_profile(channel: str, data: dict[str, Any]) -> dict[str, Any]:
    avatar_version = str(data.get("avatar_version") or "")
    if channel == CHANNEL_TELEGRAM and avatar_version:
        avatar_url = f"/api/bot/profiles/telegram/avatar?v={avatar_version}"
    else:
        avatar_url = str(
            data.get("full_avatar_url") or data.get("avatar_url") or ""
        )
    return {
        "channel": channel,
        "account": str(data.get("username") or ""),
        "name": str(data.get("first_name") or data.get("name") or ""),
        "description": str(data.get("description") or ""),
        "avatar_url": avatar_url,
    }


async def _read_profile(request: Request, channel: str) -> dict[str, Any]:
    client = _client(request, channel)
    data = (
        await client.get_me()
        if channel == CHANNEL_MAX
        else await client.get_my_profile()
    )
    return _public_profile(channel, data)


def _journal(request: Request, channel: str, action: str, summary: str) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=current_user_id(request),
        actor_name=request.headers.get("x-user-name", ""),
        action=action,
        entity_type="bot_profile",
        summary=summary,
        details_json={"channel": channel},
    )


@router.get("/{channel}", dependencies=[Depends(VIEW)])
async def get_profile(channel: str, request: Request) -> dict[str, Any]:
    _known_channel(channel)
    try:
        return await _read_profile(request, channel)
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to read %s bot profile: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.put("/{channel}", dependencies=[Depends(MANAGE)])
async def update_profile(
    channel: str, body: BotProfileUpdateRequest, request: Request
) -> dict[str, Any]:
    _known_channel(channel)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Имя бота не может быть пустым")
    if channel == CHANNEL_TELEGRAM and len(body.description) > 512:
        raise HTTPException(
            status_code=422,
            detail="Описание Telegram-бота не может быть длиннее 512 символов",
        )
    try:
        data = await _client(request, channel).set_my_profile(
            name=name, description=body.description.strip()
        )
        profile = _public_profile(channel, data)
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to update %s bot profile: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))
    _journal(
        request,
        channel,
        "bot_profile_updated",
        f"Изменены имя и описание бота ({channel})",
    )
    return profile


@router.post("/{channel}/avatar", dependencies=[Depends(MANAGE)])
async def upload_avatar(
    channel: str,
    request: Request,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    _known_channel(channel)
    content_type = (file.content_type or "").lower()
    if content_type not in ALLOWED_AVATAR_TYPES:
        raise HTTPException(status_code=415, detail="Допустимы только JPEG и PNG")
    content = await file.read(MAX_AVATAR_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="Файл пуст")
    if len(content) > MAX_AVATAR_SIZE:
        raise HTTPException(status_code=413, detail="Размер аватара не должен превышать 5 МБ")
    try:
        data = await _client(request, channel).set_my_profile_photo(
            content,
            filename=file.filename or "bot-avatar",
            content_type=content_type,
        )
        profile = _public_profile(channel, data)
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to update %s bot avatar: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))
    _journal(
        request,
        channel,
        "bot_avatar_updated",
        f"Изменён аватар бота ({channel})",
    )
    return profile


@router.delete("/{channel}/avatar", dependencies=[Depends(MANAGE)])
async def delete_avatar(channel: str, request: Request) -> dict[str, Any]:
    _known_channel(channel)
    try:
        data = await _client(request, channel).remove_my_profile_photo()
        profile = _public_profile(channel, data)
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to delete %s bot avatar: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))
    _journal(
        request,
        channel,
        "bot_avatar_deleted",
        f"Удалён аватар бота ({channel})",
    )
    return profile


@router.get("/telegram/avatar", dependencies=[Depends(VIEW)])
async def telegram_avatar(request: Request) -> Response:
    try:
        content = await get_telegram_client(request).download_my_profile_photo()
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to download telegram bot avatar: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    if content is None:
        raise HTTPException(status_code=404, detail="Аватар не задан")
    return Response(
        content=content,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=300"},
    )
