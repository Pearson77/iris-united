from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from src.channels.telegram.client import TelegramApiError, TelegramClient
from src.channels.telegram.commands import BOT_COMMANDS
from src.dependencies import get_telegram_client, require_internal_token


router = APIRouter(tags=["internal"], dependencies=[Depends(require_internal_token)])


class Target(BaseModel):
    message_thread_id: int | None = None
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
    body: SendMessageRequest, client: TelegramClient = Depends(get_telegram_client)
):
    target = body.target.model_dump(exclude_none=True)
    try:
        responses = await client.send_long_message(
            target, body.text, attachments=body.attachments, keyboard=body.keyboard
        )
        return {"responses": responses}
    except (TelegramApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/messages/with-file")
async def send_message_with_file(
    target: str = Form(...),
    text: str = Form(default=""),
    attachment_type: str = Form(default="file"),
    keyboard: str | None = Form(default=None),
    file: UploadFile = File(...),
    client: TelegramClient = Depends(get_telegram_client),
):
    try:
        parsed_target = json.loads(target)
        parsed_keyboard = json.loads(keyboard) if keyboard else None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"invalid JSON form field: {exc}")
    content = await file.read()
    try:
        return await client.send_with_file(
            parsed_target,
            text,
            attachment_type=attachment_type,
            filename=file.filename or "file",
            content=content,
            content_type=file.content_type,
            keyboard=parsed_keyboard,
        )
    except (TelegramApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc))


@router.put("/messages/{message_id}")
async def edit_message(
    message_id: int,
    body: EditMessageRequest,
    chat_id: str = Query(..., description="Telegram chat the message lives in"),
    client: TelegramClient = Depends(get_telegram_client),
):
    try:
        return await client.edit_message(
            _chat_id(chat_id),
            message_id,
            body.text,
            attachments=body.attachments,
            keyboard=body.keyboard,
        )
    except (TelegramApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc))


@router.delete("/messages/{message_id}")
async def delete_message(
    message_id: int,
    chat_id: str = Query(..., description="Telegram chat the message lives in"),
    client: TelegramClient = Depends(get_telegram_client),
):
    try:
        return await client.delete_message(_chat_id(chat_id), message_id)
    except (TelegramApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/callbacks/{callback_id}/answer")
async def answer_callback(
    callback_id: str,
    body: AnswerCallbackRequest,
    client: TelegramClient = Depends(get_telegram_client),
):
    try:
        await client.answer_callback(
            callback_id, notification=body.notification, message=body.message
        )
    except (TelegramApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc))
    return {"status": "ok"}


@router.post("/commands")
async def set_commands(client: TelegramClient = Depends(get_telegram_client)):
    """Ручная (пере)регистрация меню команд бота."""
    try:
        return await client.set_my_commands(BOT_COMMANDS)
    except (TelegramApiError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc))


def _chat_id(raw: str) -> int | str:
    return int(raw) if raw.lstrip("-").isdigit() else raw
