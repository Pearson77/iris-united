from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel

from src.channels.max.chats import CHAT_STATUS_ACTIVE, normalize_chat
from src.channels.max.client import MaxApiError, MaxClient
from src.channels.max.commands import BOT_COMMANDS
from src.dependencies import get_max_client, require_internal_token

router = APIRouter(tags=["internal"], dependencies=[Depends(require_internal_token)])


class Target(BaseModel):
    user_id: int | None = None
    chat_id: str | None = None


class SendMessageRequest(BaseModel):
    target: Target
    text: str
    attachments: list[dict[str, Any]] | None = None
    keyboard: list[Any] | None = None
    retry_on_attachment_not_ready: bool = False


class EditMessageRequest(BaseModel):
    text: str
    attachments: list[dict[str, Any]] | None = None
    keyboard: list[Any] | None = None


class AnswerCallbackRequest(BaseModel):
    notification: str | None = None
    message: dict[str, Any] | None = None


@router.post("/messages")
async def send_message(
    body: SendMessageRequest, client: MaxClient = Depends(get_max_client)
):
    target = body.target.model_dump(exclude_none=True)
    try:
        if body.retry_on_attachment_not_ready:
            result = await client.send_with_attachment_retry(
                target, body.text, attachments=body.attachments, keyboard=body.keyboard
            )
            return {"responses": result if isinstance(result, list) else [result]}
        responses = await client.send_long_message(
            target, body.text, attachments=body.attachments, keyboard=body.keyboard
        )
        return {"responses": responses}
    except (MaxApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.put("/messages/{message_id}")
async def edit_message(
    message_id: str,
    body: EditMessageRequest,
    client: MaxClient = Depends(get_max_client),
):
    try:
        return await client.edit_message(
            message_id, body.text, attachments=body.attachments, keyboard=body.keyboard
        )
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.delete("/messages/{message_id}")
async def delete_message(message_id: str, client: MaxClient = Depends(get_max_client)):
    try:
        return await client.delete_message(message_id)
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/callbacks/{callback_id}/answer")
async def answer_callback(
    callback_id: str,
    body: AnswerCallbackRequest,
    client: MaxClient = Depends(get_max_client),
):
    try:
        result = await client.answer_callback(
            callback_id, notification=body.notification, message=body.message
        )
    except MaxApiError as exc:
        # Отказ MAX — не сбой этого сервиса: вызывающий должен увидеть причину, по
        # которой ответ на нажатие не прошёл.
        raise HTTPException(status_code=502, detail=str(exc))
    return {"status": "ok", "result": result}


@router.get("/chats")
async def list_chats(client: MaxClient = Depends(get_max_client)):
    """Все беседы, в которых состоит бот, нормализованным списком."""
    try:
        chats = await client.iter_chats()
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"items": [normalize_chat(chat) for chat in chats]}


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: str, client: MaxClient = Depends(get_max_client)):
    """Одна беседа.

    404 от MAX не превращается в 502: «беседы нет или бота из неё удалили» — это
    состояние сущности, которое вызывающий обязан записать себе, а не сбой
    интеграции, который надо ретраить.
    """
    try:
        raw = await client.get_chat(chat_id)
        await client.get_chat_membership(chat_id)
    except MaxApiError as exc:
        if exc.status_code in (403, 404):
            return {"status": "not_found", "chat": None}
        raise HTTPException(status_code=502, detail=str(exc))
    chat = normalize_chat(raw)
    return {
        "status": "ok",
        "chat": chat,
        "bot_is_member": chat["status"] in ("", CHAT_STATUS_ACTIVE),
    }


@router.delete("/chats/{chat_id}/membership")
async def leave_chat(chat_id: str, client: MaxClient = Depends(get_max_client)):
    """Выход бота из беседы."""
    try:
        return await client.leave_chat(chat_id)
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/commands")
async def set_commands(client: MaxClient = Depends(get_max_client)):
    """Ручная (пере)регистрация меню команд бота в MAX."""
    try:
        return await client.set_my_commands(BOT_COMMANDS)
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/uploads")
async def upload_media(
    upload_type: str,
    file: UploadFile,
    client: MaxClient = Depends(get_max_client),
):
    content = await file.read()
    try:
        return await client.upload_media(
            upload_type,
            filename=file.filename or "file",
            content=content,
            content_type=file.content_type,
        )
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
