"""Переписка с ботом: список тредов, лента, ответ от лица бота и поток событий."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from src.api.authorization import (
    SCOPE_GLOBAL,
    SCOPE_NONE,
    SCOPE_UNIT,
    SenderContext,
    dialog_forbidden,
)
from src.api.dependencies import (
    get_actor_id,
    get_actor_name,
    get_dialog_service,
    get_sender_context,
    require_dialogs_access,
    require_profile_link_access,
)
from src.db.models import Dialog
from src.services.channels import CHANNEL_MAX
from src.services.dialog_service import DialogAttachment, DialogService, DialogSendError, SendResult
from src.services.files_client import FilesServiceError
from src.services.template_engine import TemplateEngine

logger = logging.getLogger(__name__)

def no_store(response: Response) -> None:
    """Запрещает кэширование ответов раздела переписки.

    api-gateway кэширует GET на 15 секунд, а входящие сообщения приходят мимо него
    (через `/internal/*`) и намеченного кэшем окна не сбрасывают. С кэшем лента
    отставала бы от мессенджера ровно на это окно.
    """
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/dialogs",
    tags=["dialogs"],
    dependencies=[Depends(require_dialogs_access), Depends(no_store)],
)

# Ссылка на профиль в MAX лежит по соседству с перепиской, но раздела «Диалоги»
# не требует: её берёт и куратор-преподаватель, которому коды `dialogs.*` не
# выдаются. Поэтому у неё свой роутер со своей проверкой доступа.
profile_link_router = APIRouter(
    prefix="/dialogs",
    tags=["dialogs"],
    dependencies=[Depends(require_profile_link_access), Depends(no_store)],
)

# Поток закрывается раньше таймаута gateway (180 с), чтобы обрыв инициировала
# сама страница: EventSource переподключается сам, а вместе с переподключением
# заново снимаются права.
SSE_MAX_SECONDS = 150
SSE_HEARTBEAT_SECONDS = 20


class SendMessageIn(BaseModel):
    text: str = ""
    all_linked: bool = False
    channel: str | None = None
    channels: list[Literal["max", "telegram"]] | None = Field(default=None, min_length=1, max_length=2)


class OpenDialogIn(BaseModel):
    profile_id: int = Field(gt=0)
    channel: str | None = Field(default=None, pattern="^(max|telegram)$")


class SendProfileLinkIn(BaseModel):
    profile_id: int = Field(gt=0)


def _scope_args(context: SenderContext) -> dict[str, Any]:
    """Переводит область доступа в аргументы SQL-фильтра репозитория."""
    scope = context.dialog_view_scope
    if scope == SCOPE_NONE:
        raise dialog_forbidden("Раздел переписки вам недоступен")
    if context.dialog_student_only:
        return {'everything':False,'subdivision_ids':set(context.dialog_subdivision_ids),'study_group_ids':set(),'student_only':True}
    return {
        "everything": scope == SCOPE_GLOBAL,
        "subdivision_ids": set(context.subdivision_ids) if scope == SCOPE_UNIT else None,
        "study_group_ids": set(context.curated_group_ids),
    }


def _dialog_scope_view(dialog: Dialog) -> dict[str, Any]:
    """Минимум данных для проверки прав на конкретный диалог."""
    current=getattr(dialog,'_request_scope_view',None)
    if current is not None:return current
    return {
        'counterpart_kind':dialog.counterpart_kind,
        "study_group_id": dialog.study_group_id,
        "subdivision_ids": dialog.subdivision_ids,
    }


def _directory_view(info):
    unit=info.get('study_group_subdivision_id')
    return {'counterpart_kind':info.get('kind'),'study_group_id':info.get('study_group_id'),'subdivision_ids':[unit]if type(unit)is int and unit>0 else[],'full_name':info.get('full_name')or'','study_group_title':info.get('study_group_title')or''}


def _messenger_ids(info,channel):
    # Optional arrays come only from users-service's verified alias registry.
    # Older deployments expose the primary id alone; never infer aliases.
    values=info.get(channel+'_user_ids')
    values=values if isinstance(values,list)else[]
    return {v for v in [info.get(channel+'_user_id'),*values]if type(v)is int and v>0}


async def _fresh_student_info(service,context,ids):
    if service.users_client is None:return {}
    from src.services.users_client import current_dialog_scope_info
    info=await current_dialog_scope_info(service.users_client,ids)
    return {pid:item for pid,item in info.items()if context.can_view_dialog(_directory_view(item))}


async def _verify_live_dialog(service,context,dialog):
    info=await _fresh_student_info(service,context,[dialog.profile_id])if type(dialog.profile_id)is int else{}
    item=info.get(dialog.profile_id)
    channel=service.dialog_channel(dialog)
    bindings=_messenger_ids(item or{},channel)
    if not item or service.dialog_user_id(dialog)not in bindings:
        raise dialog_forbidden()
    dialog._request_scope_view=_directory_view(item)
    return item


async def _load_viewable(
    service: DialogService, context: SenderContext, dialog_id: int
) -> Dialog:
    dialog = await service.repo.get(dialog_id)
    if dialog is None:
        raise HTTPException(status_code=404, detail="Диалог не найден")
    if context.dialog_student_only:await _verify_live_dialog(service,context,dialog)
    if not context.can_view_dialog(_dialog_scope_view(dialog)):
        raise dialog_forbidden()
    return dialog


def _serialize(service: DialogService, context: SenderContext, dialog: Dialog) -> dict:
    payload = service.serialize_dialog(dialog)
    payload["subdivision_ids"] = dialog.subdivision_ids
    current=getattr(dialog,'_request_scope_view',None)
    if current is not None:
        payload['subdivision_ids']=current['subdivision_ids']
        payload['counterpart'].update(kind=current['counterpart_kind'],study_group_id=current['study_group_id'],study_group_title=current['study_group_title'])
        if current.get('full_name'):payload['counterpart']['name']=current['full_name']
    payload.update(context.dialog_capabilities(_dialog_scope_view(dialog)))
    return payload


def _with_unread_summary(payload: dict, summary: dict | None) -> dict:
    payload["unread_count"] = summary["count"] if summary else 0
    payload["unread_message"] = summary["message"] if summary else None
    return payload


@router.get("")
async def list_dialogs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    search: str | None = None,
    only_unread: bool = False,
    # Хедер спрашивает только счётчик вызовов администратора: ему нужен `total`, а
    # не сами переписки, поэтому отдельной ручки под метку заводить незачем.
    only_admin_help: bool = False,
    channel: str | None = Query(None, pattern="^(max|telegram)$"),
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
) -> dict[str, Any]:
    scope = _scope_args(context)
    filters = {
        "search": search,
        "only_unread": only_unread,
        "only_admin_help": only_admin_help,
        "channel": channel,
    }
    live={}
    if context.dialog_student_only:
        ids=await service.repo.profile_ids_for_scope()
        live=await _fresh_student_info(service,context,ids)
        scope['live_max_pairs']=[(pid,uid)for pid,row in live.items()for uid in sorted(_messenger_ids(row,'max'))]
        scope['live_telegram_pairs']=[(pid,uid)for pid,row in live.items()for uid in sorted(_messenger_ids(row,'telegram'))]
    dialogs = await service.repo.list(limit=limit, offset=offset, **filters, **scope)
    total = await service.repo.count(**filters, **scope)
    # Снимок принадлежности догоняется на просмотренной странице: так он остаётся
    # свежим без отдельного фонового обхода всей базы.
    if context.dialog_student_only:
        for dialog in dialogs:dialog._request_scope_view=_directory_view(live[dialog.profile_id])
    stale = [dialog for dialog in dialogs if not context.dialog_student_only and service.scope_is_stale(dialog)]
    if stale:
        await service.refresh_scope(stale)
        await service.session.commit()
    unread = await service.repo.unread_summaries(dialog.id for dialog in dialogs)
    return {
        "items": [_with_unread_summary(_serialize(service, context, dialog), unread.get(dialog.id)) for dialog in dialogs],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/by-profile")
async def open_dialog_by_profile(
    body: OpenDialogIn,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
) -> dict[str, Any]:
    """Открывает переписку с человеком из карточки профиля.

    Права проверяются по снимку принадлежности **до** создания треда: иначе
    запросом с чужим `profile_id` можно было бы насорить пустыми переписками.
    """
    _scope_args(context)
    info = {}
    if service.users_client is not None:
        if context.dialog_student_only:
            from src.services.users_client import current_dialog_scope_info
            info=(await current_dialog_scope_info(service.users_client,[body.profile_id])).get(body.profile_id,{})
        else:
            info = (await service.users_client.get_profiles_scope_info([body.profile_id])).get(body.profile_id,{})
    if not info:
        raise HTTPException(status_code=404, detail="Профиль не найден")
    profile_scope=_directory_view(info)if context.dialog_student_only else {
        'study_group_id':info.get('study_group_id'),'subdivision_ids':info.get('subdivision_ids')or[]}
    if not context.can_view_dialog(profile_scope):
        raise dialog_forbidden('Переписка с этим человеком вам недоступна')

    channel = body.channel
    if channel is None:
        channel = next((name for name in ("max", "telegram")
                        if type(info.get(f"{name}_user_id")) is int and info[f"{name}_user_id"] > 0), None)
        if channel is None:
            raise HTTPException(status_code=409, detail="У профиля не привязан мессенджер")
    user_id = info.get(f"{channel}_user_id")
    if not isinstance(user_id, int) or user_id <= 0:
        messenger = "MAX" if channel == CHANNEL_MAX else "Telegram"
        raise HTTPException(
            status_code=409,
            detail=f"У профиля не привязан {messenger}",
        )
    dialog = await service.ensure_messenger_dialog(
        channel,
        user_id,
        profile_id=body.profile_id,
        full_name=str(info.get("full_name") or ""),
    )
    await service.refresh_scope([dialog])
    await service.session.commit()
    return _serialize(service, context, dialog)


@profile_link_router.post("/profile-link")
async def send_max_profile_link(
    body: SendProfileLinkIn,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
    actor_id: int | None = Depends(get_actor_id),
) -> dict[str, Any]:
    """Отправляет вошедшему пользователю ссылку на доступный профиль в MAX."""
    if actor_id is None or service.users_client is None or service.channels is None:
        raise HTTPException(
            status_code=400,
            detail="Не удалось определить ваш профиль для отправки в MAX",
        )

    profiles = await service.users_client.get_profiles_scope_info(
        [actor_id, body.profile_id]
    )
    actor = profiles.get(actor_id)
    target = profiles.get(body.profile_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Профиль не найден")
    if not context.can_link_profile(
        {
            "study_group_id": target.get("study_group_id"),
            "subdivision_ids": target.get("subdivision_ids") or [],
        }
    ):
        raise dialog_forbidden("Этот профиль недоступен для личной связи")

    actor_max_user_id = (actor or {}).get("max_user_id")
    if not isinstance(actor_max_user_id, int) or actor_max_user_id <= 0:
        raise HTTPException(
            status_code=400,
            detail="У вашего профиля не привязан MAX — получить ссылку некуда",
        )
    target_max_user_id = target.get("max_user_id")
    target_display_name = str(target.get("max_display_name") or "").strip()
    link = TemplateEngine.max_profile_anchor(
        target_max_user_id, target_display_name
    )
    if not link:
        raise HTTPException(
            status_code=409,
            detail="У человека нет доступного профиля MAX",
        )
    if not service.channels.has(CHANNEL_MAX):
        raise HTTPException(status_code=503, detail="Канал MAX временно недоступен")

    try:
        await service.channels.get(CHANNEL_MAX).send(actor_max_user_id, link)
    except Exception as exc:
        logger.exception(
            "MAX profile link delivery failed actor=%s target_profile=%s",
            actor_id,
            body.profile_id,
        )
        raise HTTPException(
            status_code=502,
            detail="Не удалось отправить ссылку в MAX. Попробуйте ещё раз",
        ) from exc

    logger.info(
        "MAX profile link delivered actor=%s target_profile=%s",
        actor_id,
        body.profile_id,
    )
    return {"status": "sent"}


@router.get("/events")
async def dialog_events(
    request: Request,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
) -> StreamingResponse:
    """Поток событий переписки для живого обновления списка и ленты.

    Права снимаются один раз при открытии потока и действуют до его закрытия;
    именно поэтому поток короткий -- отзыв прав применяется на переподключении.
    """
    _scope_args(context)
    events = service.events
    if events is None:
        raise HTTPException(status_code=503, detail="Поток событий недоступен")

    async def stream():
        yield "retry: 5000\n\n"
        deadline = asyncio.get_running_loop().time() + SSE_MAX_SECONDS
        async with events.subscribe() as queue:
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0 or await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(
                        queue.get(), timeout=min(SSE_HEARTBEAT_SECONDS, remaining)
                    )
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if context.dialog_student_only:
                    try:
                        dialog=await _load_viewable(service,context,event.get('dialog_id'))
                    except HTTPException:
                        continue
                    event={**event,**_dialog_scope_view(dialog)}
                if not context.can_view_dialog(event):
                    continue
                yield f"event: message\ndata: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "Connection": "keep-alive",
            # Отключает буферизацию на обратном прокси, иначе поток копится и
            # приходит пачкой уже после того, как он никому не нужен.
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{dialog_id}")
async def get_dialog(
    dialog_id: int,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
) -> dict[str, Any]:
    _scope_args(context)
    dialog = await _load_viewable(service, context, dialog_id)
    payload = _serialize(service, context, dialog)
    unread = await service.repo.unread_summaries([dialog.id])
    _with_unread_summary(payload, unread.get(dialog.id))
    payload["send_channels"] = await service.send_options(dialog)
    return payload


@router.get("/{dialog_id}/messages")
async def list_messages(
    dialog_id: int,
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = Query(None, ge=1),
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
) -> dict[str, Any]:
    _scope_args(context)
    await _load_viewable(service, context, dialog_id)
    messages = await service.repo.messages(
        dialog_id, limit=limit, before_id=before_id
    )
    # Репозиторий отдаёт от новых к старым (так работает курсор), лента читается
    # сверху вниз -- разворачиваем здесь, чтобы этого не делал каждый клиент.
    ordered = list(reversed(messages))
    authors = await service.author_names(ordered)
    return {
        "items": [service.serialize_message(message, authors) for message in ordered],
        "has_more": len(messages) == limit,
        # Курсор следующей страницы -- самое старое из отданных сообщений.
        "next_before_id": messages[-1].id if messages else None,
    }


@router.post("/{dialog_id}/messages")
async def send_message(
    dialog_id: int,
    request: Request,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
    actor_id: int | None = Depends(get_actor_id),
    actor_name: str = Depends(get_actor_name),
) -> dict[str, Any]:
    _scope_args(context)
    dialog = await _load_viewable(service, context, dialog_id)
    if not context.can_write_dialog(_dialog_scope_view(dialog)):
        raise dialog_forbidden("Отвечать в этой переписке вам недоступно")

    payload, upload = await _parse_message_request(request)
    try:
        body = SendMessageIn.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Некорректные каналы или текст сообщения")
    if body.channel is not None and body.channels is not None:
        raise HTTPException(status_code=422, detail="Укажите channel или channels, не оба поля")
    if body.all_linked and (body.channel is not None or body.channels is not None):
        raise HTTPException(status_code=422, detail="Автоматическая отправка не требует выбора мессенджера")
    if not body.text.strip() and upload is None:
        raise HTTPException(status_code=400, detail="Пустое сообщение не отправляется")

    targets = [dialog]
    if body.all_linked or body.channels is not None:
        try:
            targets = await service.prepare_send_targets(dialog, body.channels, can_write=context.can_write_dialog,**({'student_only':True}if context.dialog_student_only else{}))
        except DialogSendError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    attachment = await _store_attachment(service, dialog_id, upload)
    result = SendResult()
    for target in targets:
        delivered = await service.send_message(
            target, text=body.text, author_profile_id=actor_id, author_name=actor_name,
            channel=service.dialog_channel(target) if body.all_linked or body.channels is not None else body.channel,
            attachment=attachment,
        )
        result.messages.extend(delivered.messages)
        result.errors.extend(delivered.errors)
    if not result.messages:
        raise HTTPException(
            status_code=502,
            detail="; ".join(result.errors) or "Сообщение не отправлено",
        )
    authors = await service.author_names(result.messages)
    return {
        "items": [
            service.serialize_message(message, authors) for message in result.messages
        ],
        "errors": result.errors,
        "dialog": _serialize(service, context, dialog),
    }


@router.post("/{dialog_id}/read")
async def mark_dialog_read(
    dialog_id: int,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
    actor_id: int | None = Depends(get_actor_id),
) -> dict[str, Any]:
    _scope_args(context)
    dialog = await _load_viewable(service, context, dialog_id)
    await service.mark_read(dialog, actor_id=actor_id)
    return _serialize(service, context, dialog)


@router.get("/{dialog_id}/messages/{message_id}/attachment")
async def download_message_attachment(
    dialog_id: int,
    message_id: int,
    service: DialogService = Depends(get_dialog_service),
    context: SenderContext = Depends(get_sender_context),
):
    """Отдаёт вложение сообщения через сервис, а не ссылкой на приватный бакет."""
    _scope_args(context)
    await _load_viewable(service, context, dialog_id)
    message = await service.repo.get_message(dialog_id, message_id)
    if message is None:
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    file_id = next(
        (
            item.get("file_id")
            for item in (message.attachments or [])
            if isinstance(item, dict) and item.get("file_id")
        ),
        None,
    )
    if not file_id:
        raise HTTPException(status_code=404, detail="У сообщения нет вложения")
    files_client = getattr(service.attachments, "files_client", None)
    if files_client is None or not files_client.configured:
        raise HTTPException(status_code=503, detail="Хранилище вложений не настроено")
    try:
        return await files_client.proxy_content(int(file_id))
    except FilesServiceError as exc:
        raise HTTPException(
            status_code=502, detail=f"Не удалось получить вложение: {exc}"
        )


async def _parse_message_request(
    request: Request,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Разбирает JSON или multipart с вложением."""
    content_type = request.headers.get("content-type", "")
    if not content_type.startswith("multipart/form-data"):
        return await request.json(), None

    form = await request.form()
    payload: dict[str, Any] = {
        "text": form.get("text", ""),
        "channel": form.get("channel") or None,
        "all_linked": form.get("all_linked", False),
    }
    if "channels" in form:
        payload["channels"] = form.getlist("channels")
    uploaded = form.get("attachment_file") or form.get("attachment")
    if not getattr(uploaded, "filename", None):
        return payload, None

    attachment_type = form.get("attachment_type")
    if not isinstance(attachment_type, str) or not attachment_type.strip():
        guessed = (
            uploaded.content_type or mimetypes.guess_type(uploaded.filename)[0] or ""
        )
        if str(guessed).startswith("image/"):
            attachment_type = "image"
        elif str(guessed).startswith("video/"):
            attachment_type = "video"
        else:
            attachment_type = "file"
    return payload, {
        "attachment_type": attachment_type,
        "filename": uploaded.filename,
        "content": await uploaded.read(),
        "content_type": uploaded.content_type,
    }


async def _store_attachment(
    service: DialogService, dialog_id: int, upload: dict[str, Any] | None
) -> DialogAttachment | None:
    if upload is None:
        return None
    if service.attachments is None:
        raise HTTPException(status_code=503, detail="Хранилище вложений не настроено")
    try:
        stored = await service.attachments.store(
            dialog_id,
            attachment_type=str(upload["attachment_type"]),
            filename=str(upload["filename"]),
            content=upload["content"],
            content_type=upload.get("content_type"),
            prefix=f"dialogs/{dialog_id}",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FilesServiceError as exc:
        raise HTTPException(
            status_code=502, detail=f"Не удалось сохранить вложение: {exc}"
        )
    return DialogAttachment(id=dialog_id, **stored)
