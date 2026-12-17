from __future__ import annotations

import base64
import json
import logging
import mimetypes
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.datastructures import FormData, UploadFile

from src.api.authorization import (
    SCOPE_GLOBAL,
    SCOPE_NONE,
    SCOPE_UNIT,
    SenderContext,
    forbidden,
)
from src.api.dependencies import (
    get_actor_id,
    get_actor_name,
    get_broadcast_service,
    get_chat_service,
    get_sender_context,
    require_admin,
    require_broadcast_scope,
)
from src.infrastructure.cache import (
    ACTION_LOGS_NAMESPACE,
    BROADCASTS_NAMESPACE,
    LOGS_NAMESPACE,
    invalidate_cache_namespaces,
)
from src.repositories.action_log_repository import ActionLogRepository
from src.services.action_log_service import ActionLogService
from src.services.broadcast_service import _UNSET as BROADCAST_UNSET
from src.services.broadcast_service import (
    KIND_BROADCAST,
    TARGET_CONVERSATION,
    BroadcastService,
)
from src.services.chat_audience_import import IMPORT_MAX_FILE_SIZE, import_chat_audience
from src.services.chat_service import ChatService
from src.services.files_client import FilesServiceError
from src.services.users_client import UsersServiceError
from src.config import get_settings
from src.services.email_outbox import has_email_actor, summary as email_summary, already_dispatched

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/broadcasts", tags=["broadcasts"], dependencies=[Depends(require_admin)]
)


class TargetItem(BaseModel):

    type: str
    ids: list[int] = Field(default_factory=list)
    recipient_variables: dict[str, str] | None = None
    source_row_number: int | None = Field(default=None, gt=0)


class RecipientVariablesItem(BaseModel):
    profile_id: int = Field(gt=0)
    values: dict[str, str] = Field(default_factory=dict)
    # Номер строки исходного Excel-файла — только у режима повторов личных
    # сообщений. Его отсутствие (None) — обычный путь: одна цель на профиль.
    source_row_number: int | None = Field(default=None, gt=0)


class BroadcastCreate(BaseModel):
    title: str = ""
    content: str
    scheduled_at: str | None = None
    target_type: str
    target_ids: list[int] = Field(default_factory=list)

    targets: list[TargetItem] | None = None
    recipient_variables: list[RecipientVariablesItem] = Field(default_factory=list)

    # Учебная группа с привязанным чатом получает одно сообщение в беседу вместо
    # личных сообщений каждому студенту.
    send_to_group_chats: bool = False
    group_chat_personal_messages: bool = False
    email_enabled: bool | None = None
    # Опрос за баллы «Инициативного студента»: столько баллов получит студент,
    # нажавший любую кнопку-ответ. None — обычная рассылка.
    survey_points: int | None = None

    buttons: list[dict[str, object]] = Field(default_factory=list)
    attachment_type: str | None = None


class BroadcastUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    scheduled_at: str | None = None
    target_type: str | None = None
    target_ids: list[int] | None = None
    targets: list[TargetItem] | None = None
    recipient_variables: list[RecipientVariablesItem] | None = None
    send_to_group_chats: bool | None = None
    group_chat_personal_messages: bool | None = None
    email_enabled: bool | None = None
    survey_points: int | None = None
    buttons: list[dict[str, object]] | None = None
    attachment_type: str | None = None


class SentBroadcastUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    buttons: list[dict[str, object]] | None = None
    attachment_type: str | None = None


_TARGET_SCOPE_RANK = {
    "all_employees": 3,
    "all_students": 3,
    "all": 3,
    "all_entrants": 2,
    "department": 2,
    "direction": 2,
    "role": 2,
    "conversation": 2,
    "course": 2,
    "study_group": 1,
    "person": 1,
    "user": 1,
}


def _require_survey_points_right(context: SenderContext, points: object) -> None:
    if points and not context.can_award_survey_points:
        raise forbidden(
            "Опрос за баллы может создать только тот, кто начисляет баллы "
            "«Инициативного студента»"
        )


def _broadest_target_type(target_types: set[str]) -> str:
    return max(target_types, key=lambda t: _TARGET_SCOPE_RANK.get(t, 0))


def _target_type_from_broadcast(broadcast: dict[str, object]) -> str:
    targets = broadcast.get("targets")
    if not isinstance(targets, list) or not targets:
        raise HTTPException(status_code=400, detail="У рассылки не задана аудитория")
    target_types = {
        str(target.get("type")) for target in targets if isinstance(target, dict)
    }
    if not target_types:
        raise HTTPException(status_code=400, detail="У рассылки не задана аудитория")

    return max(target_types, key=lambda t: _TARGET_SCOPE_RANK.get(t, 0))


async def _author_level(service: BroadcastService, broadcast: dict) -> int:
    """Ранг автора рассылки. 0 — когда справочник недоступен или автора нет."""
    owner_id = broadcast.get("created_by_id")
    if not isinstance(owner_id, int) or service.users_client is None:
        return 0
    levels = await service.users_client.get_profile_role_levels([owner_id])
    return levels.get(owner_id, 0)


async def _load_viewable(
    service: BroadcastService, context: SenderContext, broadcast_id: int
) -> dict[str, object]:
    broadcast = await service.get(broadcast_id)
    if not broadcast:
        raise HTTPException(status_code=404, detail="Рассылка не найдена")
    # Ранг автора проверяется и здесь, а не только в списке: иначе скрытую от
    # руководства кафедры институтскую рассылку дирекции можно было бы открыть
    # прямой ссылкой, выгрузить и посмотреть её журнал доставки.
    if not context.can_view_broadcast(
        broadcast, await _author_level(service, broadcast)
    ):
        raise forbidden()
    return broadcast


async def _load_manageable(
    service: BroadcastService, context: SenderContext, broadcast_id: int
) -> dict[str, object]:
    broadcast = await service.get(broadcast_id)
    if not broadcast:
        raise HTTPException(status_code=404, detail="Рассылка не найдена")
    if not context.can_manage_broadcast(broadcast):
        raise forbidden("Изменять эту рассылку вам недоступно")
    return broadcast


def _parse_jsonish(value: object, default: object) -> object:
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _parse_target_ids(form: FormData) -> list[int]:
    raw_target_ids = form.getlist("target_ids")
    if not raw_target_ids:
        return []
    values: object = raw_target_ids
    if len(raw_target_ids) == 1:
        values = _parse_jsonish(raw_target_ids[0], raw_target_ids)
    if not isinstance(values, list):
        values = raw_target_ids
    return [int(value) for value in values if str(value).strip()]


def _parse_multipart_payload(form: FormData) -> dict[str, object]:
    payload_raw = form.get("payload")
    if isinstance(payload_raw, str) and payload_raw.strip():
        try:
            payload = json.loads(payload_raw)
        except json.JSONDecodeError:
            raise HTTPException(
                status_code=400, detail="Некорректный JSON в теле запроса"
            )
        if isinstance(payload, dict):
            return payload
        raise HTTPException(status_code=400, detail="Тело запроса должно быть объектом")
    return {
        "title": form.get("title", ""),
        "content": form.get("content", ""),
        "scheduled_at": form.get("scheduled_at"),
        "target_type": form.get("target_type", ""),
        "target_ids": _parse_target_ids(form),
        "buttons": _parse_jsonish(form.get("buttons"), []),
        "attachment_type": form.get("attachment_type"),
    }


def _attachment_type(form: FormData, attachment_file: UploadFile) -> str:
    selected = form.get("attachment_type")
    if isinstance(selected, str) and selected.strip():
        return selected
    content_type = (
        attachment_file.content_type
        or mimetypes.guess_type(attachment_file.filename or "")[0]
        or ""
    )
    if content_type.startswith("image/"):
        return "image"
    if content_type.startswith("video/"):
        return "video"
    return "file"


async def _parse_attachment(form: FormData) -> dict[str, object] | None:
    attachment_file = form.get("attachment_file") or form.get("attachment")
    if not isinstance(attachment_file, UploadFile) or not attachment_file.filename:
        logger.info("Broadcast multipart payload has no attachment file")
        return None
    selected_type = _attachment_type(form, attachment_file)
    file_bytes = await attachment_file.read()
    logger.info(
        "Broadcast attachment received: filename=%s content_type=%s selected_type=%s size=%s",
        attachment_file.filename,
        attachment_file.content_type,
        selected_type,
        len(file_bytes),
    )
    return {
        "attachment_type": selected_type,
        "attachment_filename": attachment_file.filename,
        "attachment_content": file_bytes,
        "attachment_content_type": attachment_file.content_type,
    }


async def _parse_broadcast_request(
    request: Request,
) -> tuple[dict[str, object], dict[str, object] | None]:
    content_type = request.headers.get("content-type", "")
    logger.info(
        "Broadcast request parse: path=%s content_type=%s",
        request.url.path,
        content_type,
    )
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        payload = _parse_multipart_payload(form)
        logger.info(
            "Broadcast multipart payload parsed: keys=%s attachment_type=%s has_file=%s",
            sorted(payload.keys()),
            payload.get("attachment_type"),
            bool(
                getattr(
                    form.get("attachment_file") or form.get("attachment"),
                    "filename",
                    None,
                )
            ),
        )
        return payload, await _parse_attachment(form)

    payload = await request.json()
    logger.info(
        "Broadcast JSON payload parsed: keys=%s",
        sorted(payload.keys()) if isinstance(payload, dict) else type(payload).__name__,
    )
    return payload, None


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректный формат даты")


@router.get("")
async def list_broadcasts(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    scope: str = Query("mine", pattern="^(mine|all)$"),
    author_id: int | None = Query(None),
    subdivision_id: int | None = Query(None),
    status: str | None = Query(None),
    search: str | None = Query(None),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    cursor_created_at: datetime | None = Query(None),
    cursor_id: int | None = Query(None, ge=1),
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_id: int | None = Depends(get_actor_id),
):
    # Выбранная вкладка дополнительно ограничивается доступной пользователю областью.
    view_scope = context.view_scope
    if not view_scope:
        raise forbidden("Просмотр рассылок вам недоступен")
    if scope == "all":
        if view_scope not in (SCOPE_UNIT, SCOPE_GLOBAL):
            raise forbidden(
                "Просмотр чужих рассылок доступен только с правами по подразделению или институту"
            )
        effective_author = author_id
    else:
        effective_author = actor_id

    if view_scope == SCOPE_GLOBAL:
        scope_author_id, scope_subdivision_ids = None, None
    elif view_scope == SCOPE_UNIT:
        scope_author_id, scope_subdivision_ids = (
            context.actor_id,
            set(context.subdivision_ids),
        )
    else:
        scope_author_id, scope_subdivision_ids = context.actor_id, set()
    if view_scope != SCOPE_GLOBAL and context.actor_id is None:
        raise forbidden("Не удалось определить пользователя")

    payload = await service.list(
        limit=limit,
        offset=offset,
        author_id=effective_author,
        subdivision_id=subdivision_id,
        status=status,
        search=search,
        date_from=_parse_iso_datetime(date_from),
        date_to=_parse_iso_datetime(date_to),
        # Личные сообщения, отправленные до перехода на диалоги, остались в этой
        # же таблице с `kind='dialog'`. В списке рассылок им не место -- переписка
        # живёт в своём разделе.
        kind=KIND_BROADCAST,
        scope_author_id=scope_author_id,
        scope_subdivision_ids=scope_subdivision_ids,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
    )

    # Руководство кафедры не должно тонуть в институтских рассылках дирекции:
    # ранг автора приходит из users-service одним запросом на страницу, а решение
    # принимает `passes_author_rank`. Область `own` и `global` фильтр не трогает.
    author_levels: dict[int, int] = {}
    if view_scope == SCOPE_UNIT and service.users_client is not None:
        author_ids = [
            item["created_by_id"]
            for item in payload["items"]
            if isinstance(item.get("created_by_id"), int)
        ]
        author_levels = await service.users_client.get_profile_role_levels(author_ids)

    items = []
    for item in payload["items"]:
        level = author_levels.get(item.get("created_by_id"), 0)
        if not context.can_view_broadcast(item, level):
            continue
        item.update(context.broadcast_capabilities(item, level))
        items.append(item)
    # `total` считает БД по области доступа и о ранге автора не знает: скрытые
    # строки вычитаются здесь, иначе счётчик обещал бы больше, чем видно. При
    # курсорной выдаче счётчика нет вовсе (`None`) -- вычитать нечего.
    hidden = len(payload["items"]) - len(items)
    if hidden and isinstance(payload.get("total"), int):
        payload["total"] = max(0, payload["total"] - hidden)
    payload["items"] = items
    return payload


async def _require_conversation_targets_in_scope(
    target_items: list[dict] | None,
    target_type: str,
    target_ids: list[int],
    context: SenderContext,
    service: BroadcastService,
) -> None:
    """Проверяет, что адресованные беседы попадают в область доступа автора.

    Куратор рассылает по своим курируемым группам, и чат такой группы для него
    законный адресат. Но `conversation` — это идентификаторы, присланные
    клиентом: без этой проверки любой, кому вообще открыто создание рассылок по
    чатам, отправил бы сообщение в чужую беседу.
    """
    if context.is_system_admin or context.chat_view_scope == SCOPE_GLOBAL:
        return
    # Актор без прав на чаты вовсе (сотрудник УО: broadcasts.create.global и ни
    # одного chats.*) адресуется беседам по своей области рассылок -- так было и
    # до появления курируемых чатов. Сузить его этой проверкой значило бы отнять
    # работающую возможность ради правила, написанного не про него.
    if context.chat_view_scope == SCOPE_NONE and context.create_scope in (
        SCOPE_UNIT,
        SCOPE_GLOBAL,
    ):
        return
    ids: set[int] = set()
    if target_items is not None:
        for item in target_items:
            if item.get("type") == "conversation":
                ids.update(int(v) for v in (item.get("ids") or []))
    elif target_type == "conversation":
        ids.update(int(v) for v in target_ids)
    if not ids:
        return

    chats = await service.chats_by_ids(sorted(ids))
    found = {chat["id"]: chat for chat in chats}
    missing = sorted(ids - set(found))
    if missing:
        raise HTTPException(status_code=400, detail="Указан несуществующий чат")
    group_ids = [
        int(chat["study_group_id"])
        for chat in chats
        if chat.get("study_group_id") is not None
    ]
    groups = (
        await service.users_client.get_study_groups(group_ids)
        if service.users_client is not None and group_ids
        else {}
    )
    for chat in chats:
        group = groups.get(int(chat.get("study_group_id") or 0))
        subdivision_id = group.get("subdivision_id") if group else None
        if not context.can_view_chat(chat, subdivision_id):
            raise forbidden(f"Чат «{chat['display_name']}» вне вашей зоны доступа")


async def _require_audience_targets_in_scope(
    target_items: list[dict] | None,
    target_type: str,
    target_ids: list[int],
    context: SenderContext,
    service: BroadcastService,
) -> None:
    """Проверяет, что выбранная аудитория попадает в зону доступа автора.

    Порог типа аудитории (`require_broadcast_scope`) отвечает на вопрос «можно
    ли вам рассылать по учебным группам вообще», а этот — «по этим ли». Без него
    куратор выбирал любую группу института: справочник структуры открыт ему
    правом на просмотр, а разрешение аудитории лишнее молча отбрасывало, и он
    видел выбранную группу с нулём получателей вместо отказа.

    Беседы проверяются отдельно (`_require_conversation_targets_in_scope`): у
    них своя область — `chats.*`, а не область создания рассылок.
    """
    if context.is_system_admin or service.users_client is None:
        return
    items = (
        [item for item in target_items if item.get("type") != TARGET_CONVERSATION]
        if target_items is not None
        else [{"type": target_type, "ids": list(target_ids)}]
    )
    items = [
        item
        for item in items
        if item.get("ids") and item.get("type") != TARGET_CONVERSATION
    ]
    if not items:
        return
    try:
        rejected = await service.users_client.audience_scope_violations(
            [
                {"type": str(item.get("type", "")), "ids": item.get("ids") or []}
                for item in items
            ],
            actor_id=context.actor_id,
        )
    except UsersServiceError as exc:
        # Молчание сервиса пользователей не должно открывать чужую аудиторию:
        # без области доступа проверить выбор нечем.
        raise HTTPException(
            status_code=503,
            detail="Сервис пользователей недоступен — не удалось проверить аудиторию",
        ) from exc
    if rejected:
        shown = ", ".join(rejected[:3])
        if len(rejected) > 3:
            shown += f" и ещё {len(rejected) - 3}"
        raise forbidden(f"{shown} — вне вашей зоны доступа")


class AudiencePreviewRequest(BaseModel):
    target_type: str = ""
    target_ids: list[int] = Field(default_factory=list)
    targets: list[TargetItem] | None = None
    group_chat_personal_messages: bool = False


@router.post("/import-chat-audience")
async def prepare_chat_audience_import(
    request: Request,
    chat_service: ChatService = Depends(get_chat_service),
    context: SenderContext = Depends(get_sender_context),
):
    """Проверяет Excel и беседы, не изменяя состояние рассылок или чатов."""
    require_broadcast_scope(request, "conversation")
    form = await request.form()
    file = form.get("file")
    if not isinstance(file, UploadFile) or not file.filename:
        raise HTTPException(status_code=400, detail="Загрузите Excel-файл")
    content = await file.read(IMPORT_MAX_FILE_SIZE + 1)
    try:
        visible = await chat_service.list_chats(context)
        return import_chat_audience(content, file.filename, visible["items"])
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/preview-audience")
async def preview_audience(
    body: AudiencePreviewRequest,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_id: int | None = Depends(get_actor_id),
):
    if body.targets is not None:
        items = [t.model_dump(exclude_none=True) for t in body.targets]
        types = {str(t.get("type")) for t in items} or {""}
        require_broadcast_scope(request, _broadest_target_type(types))
        await _require_conversation_targets_in_scope(
            items, "", [], context, service
        )
        await _require_audience_targets_in_scope(items, "", [], context, service)
        try:
            return await service.preview_audience(actor_id=actor_id, targets=items,
                group_chat_personal_messages=body.group_chat_personal_messages)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    require_broadcast_scope(request, body.target_type)
    await _require_conversation_targets_in_scope(
        None, body.target_type, body.target_ids, context, service
    )
    await _require_audience_targets_in_scope(
        None, body.target_type, body.target_ids, context, service
    )
    try:
        return await service.preview_audience(
            body.target_type, body.target_ids, actor_id,
            group_chat_personal_messages=body.group_chat_personal_messages,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/email-capability")
async def email_capability(context: SenderContext = Depends(get_sender_context)):
    return {"available": bool(get_settings().email_enabled and has_email_actor(context.actor_id) and bool(context.create_scope)),
            "sender": "iripnews@mirea.ru" if has_email_actor(context.actor_id) and bool(context.create_scope) else None}


@router.post("")
async def create_broadcast(
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
    actor_id: int | None = Depends(get_actor_id),
):
    payload, attachment = await _parse_broadcast_request(request)
    body = BroadcastCreate.model_validate(payload)
    _require_survey_points_right(context, body.survey_points)
    target_items = (
        [t.model_dump(exclude_none=True) for t in body.targets]
        if body.targets is not None
        else None
    )
    if target_items is not None:
        types = {str(t.get("type")) for t in target_items} or {""}
        require_broadcast_scope(request, _broadest_target_type(types))
    else:
        require_broadcast_scope(request, body.target_type)
    await _require_conversation_targets_in_scope(
        target_items, body.target_type, body.target_ids, context, service
    )
    await _require_audience_targets_in_scope(
        target_items, body.target_type, body.target_ids, context, service
    )
    scheduled = None
    if body.scheduled_at:
        try:
            scheduled = datetime.fromisoformat(body.scheduled_at)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Некорректный формат даты и времени отправки"
            )
    if actor_id is None:
        raise HTTPException(
            status_code=401, detail="Не удалось определить автора рассылки"
        )

    author_ctx: dict[str, object] = {}
    if service.users_client is not None:
        author_ctx = await service.users_client.get_author_context(actor_id)
    try:
        result = await service.create(
            author_subdivision_ids=sorted(context.subdivision_ids),
            title=body.title,
            content=body.content,
            scheduled_at=scheduled,
            target_type=body.target_type,
            target_ids=body.target_ids,
            targets=target_items,
            recipient_variables=[item.model_dump() for item in body.recipient_variables],
            send_to_group_chats=body.send_to_group_chats,
            group_chat_personal_messages=body.group_chat_personal_messages,
            email_enabled=bool(get_settings().email_enabled and has_email_actor(actor_id) and bool(context.create_scope) and body.email_enabled is True),
            survey_points=body.survey_points,
            buttons=body.buttons,
            created_by=actor_name,
            created_by_id=actor_id,
            author_subdivision_id=author_ctx.get("subdivision_id"),
            author_subdivision_name=author_ctx.get("subdivision_name") or "",
            attachment_type=attachment["attachment_type"] if attachment else None,
            attachment_filename=attachment["attachment_filename"]
            if attachment
            else None,
            attachment_content=attachment["attachment_content"] if attachment else None,
            attachment_content_type=attachment["attachment_content_type"]
            if attachment
            else None,
        )
    except (ValueError, RuntimeError) as exc:
        logger.warning(
            "Broadcast create failed: error=%s title=%s target_type=%s attachment_type=%s attachment_filename=%s attachment_content_type=%s attachment_size=%s",
            exc,
            body.title,
            body.target_type,
            attachment["attachment_type"] if attachment else None,
            attachment["attachment_filename"] if attachment else None,
            attachment["attachment_content_type"] if attachment else None,
            len(attachment["attachment_content"])
            if attachment and attachment.get("attachment_content") is not None
            else None,
        )
        raise HTTPException(status_code=400, detail=str(exc))
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="create",
        entity_type="broadcast",
        entity_id=result["id"],
        summary=f"Создана рассылка #{result['id']}",
        details_json={
            "status": result["status"],
            "title": body.title,
            "target_type": body.target_type,
        },
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.get("/{broadcast_id}")
async def get_broadcast(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    broadcast = await _load_viewable(service, context, broadcast_id)
    return {
        **broadcast,
        "email_available": bool(get_settings().email_enabled and has_email_actor(context.actor_id) and bool(context.create_scope)),
        "email_summary": await email_summary(service.broadcast_repo.session, broadcast_id,
                                             include_recipients=has_email_actor(context.actor_id) and bool(context.create_scope) and context.can_manage_broadcast(broadcast)),
        "email_already_dispatched": await already_dispatched(service.broadcast_repo.session, broadcast_id),
        **context.broadcast_capabilities(
            broadcast, await _author_level(service, broadcast)
        ),
    }


@router.get("/{broadcast_id}/attachment")
async def download_broadcast_attachment(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    broadcast = await _load_viewable(service, context, broadcast_id)
    attachment = broadcast.get("attachment") if isinstance(broadcast, dict) else None
    file_id = attachment.get("file_id") if isinstance(attachment, dict) else None
    if not file_id:
        raise HTTPException(status_code=404, detail="У рассылки нет вложения")
    if service.files_client is None:
        raise HTTPException(status_code=503, detail="Хранилище вложений не настроено")
    try:
        return await service.files_client.proxy_content(int(file_id))
    except FilesServiceError as exc:
        raise HTTPException(
            status_code=502, detail=f"Не удалось получить вложение: {exc}"
        )


@router.put("/{broadcast_id}")
async def update_broadcast(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
):
    payload, attachment = await _parse_broadcast_request(request)
    body = BroadcastUpdate.model_validate(payload)
    broadcast = await _load_manageable(service, context, broadcast_id)
    if broadcast["status"] not in (
        "draft",
        "scheduled",
        "queued",
        "failed",
    ):
        raise HTTPException(
            status_code=400,
            detail="Редактировать можно только черновики, запланированные, поставленные в очередь и завершившиеся с ошибкой рассылки",
        )

    update_data = body.model_dump(exclude_unset=True)
    if (update_data.get("survey_points") or None) != broadcast.get("survey_points"):
        # Снять опрос может любой, кто правит рассылку; назначить или поменять
        # баллы — только с правом начислять их.
        _require_survey_points_right(context, update_data.get("survey_points"))
    if isinstance(body.targets, list) and "targets" in update_data:
        update_data["targets"] = [
            target.model_dump(exclude_none=True) for target in body.targets
        ]
    current_target_type = _target_type_from_broadcast(broadcast)
    require_broadcast_scope(request, current_target_type)
    if "target_type" in update_data:
        require_broadcast_scope(request, update_data["target_type"])
    if update_data.get("targets"):
        new_types = {str(t.get("type")) for t in update_data["targets"]} or {""}
        require_broadcast_scope(request, _broadest_target_type(new_types))
    await _require_conversation_targets_in_scope(
        update_data.get("targets"),
        update_data.get("target_type", ""),
        update_data.get("target_ids") or [],
        context,
        service,
    )
    await _require_audience_targets_in_scope(
        update_data.get("targets"),
        # Правка одних только идентификаторов оставляет тип прежним — иначе
        # присланные без него получатели прошли бы мимо проверки области.
        update_data.get("target_type") or current_target_type,
        update_data.get("target_ids") or [],
        context,
        service,
    )

    scheduled = None
    has_scheduled = "scheduled_at" in update_data
    if has_scheduled:
        if update_data["scheduled_at"] is not None:
            try:
                scheduled = datetime.fromisoformat(update_data["scheduled_at"])
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail="Некорректный формат даты и времени отправки",
                )

    try:
        result = await service.update(
            broadcast_id=broadcast_id,
            title=update_data.get("title", BROADCAST_UNSET),
            content=update_data.get("content", BROADCAST_UNSET),
            scheduled_at=scheduled if has_scheduled else BROADCAST_UNSET,
            target_type=update_data.get("target_type", BROADCAST_UNSET),
            target_ids=update_data.get("target_ids", BROADCAST_UNSET),
            targets=update_data.get("targets", BROADCAST_UNSET),
            recipient_variables=update_data.get(
                "recipient_variables", BROADCAST_UNSET
            ),
            send_to_group_chats=update_data.get(
                "send_to_group_chats", BROADCAST_UNSET
            ),
            group_chat_personal_messages=update_data.get(
                "group_chat_personal_messages", BROADCAST_UNSET
            ),
            email_enabled=update_data.get("email_enabled", BROADCAST_UNSET) if get_settings().email_enabled else False,
            survey_points=update_data.get("survey_points", BROADCAST_UNSET),
            actor_id=context.actor_id,
            buttons=update_data.get("buttons", BROADCAST_UNSET),
            attachment_type=attachment["attachment_type"]
            if attachment
            else BROADCAST_UNSET,
            attachment_filename=attachment["attachment_filename"]
            if attachment
            else BROADCAST_UNSET,
            attachment_content=attachment["attachment_content"]
            if attachment
            else BROADCAST_UNSET,
            attachment_content_type=attachment["attachment_content_type"]
            if attachment
            else BROADCAST_UNSET,
        )
    except (ValueError, RuntimeError) as exc:
        logger.warning(
            "Broadcast update failed: error=%s broadcast_id=%s attachment_type=%s attachment_filename=%s attachment_content_type=%s attachment_size=%s",
            exc,
            broadcast_id,
            attachment["attachment_type"] if attachment else None,
            attachment["attachment_filename"] if attachment else None,
            attachment["attachment_content_type"] if attachment else None,
            len(attachment["attachment_content"])
            if attachment and attachment.get("attachment_content") is not None
            else None,
        )
        raise HTTPException(status_code=400, detail=str(exc))
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="update",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Обновлена рассылка #{broadcast_id}",
        details_json={
            "status": result.get("status"),
            "changes": list(update_data.keys()),
        },
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.delete("/{broadcast_id}")
async def delete_broadcast(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
):
    await _load_manageable(service, context, broadcast_id)
    result = await service.delete(broadcast_id)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="delete",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Удалена рассылка #{broadcast_id}",
        details_json={"status": result["status"]},
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.post("/{broadcast_id}/duplicate")
async def duplicate_broadcast(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
    actor_id: int | None = Depends(get_actor_id),
):
    await _load_manageable(service, context, broadcast_id)
    if actor_id is None:
        raise HTTPException(
            status_code=401, detail="Не удалось определить автора рассылки"
        )
    # Копия принадлежит тому, кто её сделал: под его областью доступа считается
    # план доставки и по нему же выдаются права на саму копию.
    author_ctx: dict[str, object] = {}
    if service.users_client is not None:
        author_ctx = await service.users_client.get_author_context(actor_id)
    try:
        result = await service.duplicate(
            broadcast_id,
            created_by=actor_name,
            created_by_id=actor_id,
            author_subdivision_id=author_ctx.get("subdivision_id"),
            author_subdivision_name=author_ctx.get("subdivision_name") or "",
            author_subdivision_ids=sorted(context.subdivision_ids),
            keep_survey_points=context.can_award_survey_points,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="duplicate",
        entity_type="broadcast",
        entity_id=result["id"],
        summary=f"Создана копия рассылки #{broadcast_id} → #{result['id']}",
        details_json={"source_id": broadcast_id, "status": result.get("status")},
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.post("/{broadcast_id}/send")
async def send_broadcast_endpoint(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _load_manageable(service, context, broadcast_id)
    try:
        result = await service.queue_send(broadcast_id, actor_id=context.actor_id)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.post("/{broadcast_id}/test-send")
async def test_send_broadcast(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
    actor_id: int | None = Depends(get_actor_id),
):
    await _load_manageable(service, context, broadcast_id)
    if actor_id is None or service.users_client is None:
        raise HTTPException(
            status_code=400,
            detail="Не удалось определить сотрудника для тестовой отправки",
        )
    try:
        messenger_ids = await service.users_client.get_profile_messenger_ids(actor_id)
    except UsersServiceError as exc:
        raise HTTPException(
            status_code=502, detail="Не удалось получить профиль сотрудника"
        ) from exc
    if not any(messenger_ids.values()) and not (get_settings().email_enabled and has_email_actor(actor_id) and bool(context.create_scope)):
        raise HTTPException(
            status_code=400,
            detail="У вашего профиля не привязан ни MAX ID, ни Telegram ID — тестовая отправка недоступна",
        )
    try:
        # Профиль автора нужен предпросмотру: подстановки в тестовом сообщении
        # считаются по нему, иначе кнопка-ссылка с `{chat_link}` до автора не доедет.
        result = await service.test_send(
            broadcast_id, messenger_ids=messenger_ids, profile_id=actor_id
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="test_send",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Тестовая отправка рассылки #{broadcast_id}",
        details_json={"deliveries": result.get("deliveries", [])},
    )
    await service.broadcast_repo.session.commit()
    return result


@router.get("/{broadcast_id}/delivery-plan")
async def get_broadcast_delivery_plan(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _load_viewable(service, context, broadcast_id)
    return await service.delivery_plan(broadcast_id)


@router.post("/{broadcast_id}/delivery-plan/recalculate")
async def recalculate_broadcast_delivery_plan(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
):
    broadcast = await _load_manageable(service, context, broadcast_id)
    if broadcast["status"] not in (
        "draft",
        "scheduled",
        "queued",
        "failed",
    ):
        raise HTTPException(
            status_code=400,
            detail="Пересчитать план доставки можно только у редактируемой рассылки",
        )
    await service.rebuild_delivery_plan(broadcast_id)
    await service.broadcast_repo.session.commit()
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="recalculate_delivery_plan",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Пересчитан план доставки рассылки #{broadcast_id}",
        details_json={},
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return await service.delivery_plan(broadcast_id)


@router.post("/{broadcast_id}/cancel")
async def cancel_broadcast_dispatch(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
):
    await _load_manageable(service, context, broadcast_id)
    try:
        result = await service.cancel_scheduled_send(broadcast_id)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="cancel_dispatch",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Отменена запланированная отправка рассылки #{broadcast_id}",
        details_json=result,
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.put("/{broadcast_id}/sent-message")
async def edit_sent_broadcast_message(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
):
    await _load_manageable(service, context, broadcast_id)
    payload, attachment = await _parse_broadcast_request(request)
    body = SentBroadcastUpdate.model_validate(payload)
    update_data = body.model_dump(exclude_unset=True)

    try:
        result = await service.edit_sent_message(
            broadcast_id=broadcast_id,
            actor_id=context.actor_id,
            title=update_data.get("title", BROADCAST_UNSET),
            content=update_data.get("content", BROADCAST_UNSET),
            buttons=update_data.get("buttons", BROADCAST_UNSET),
            attachment_type=attachment["attachment_type"]
            if attachment
            else BROADCAST_UNSET,
            attachment_filename=attachment["attachment_filename"]
            if attachment
            else BROADCAST_UNSET,
            attachment_content=attachment["attachment_content"]
            if attachment
            else BROADCAST_UNSET,
            attachment_content_type=attachment["attachment_content_type"]
            if attachment
            else BROADCAST_UNSET,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])

    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="edit_sent_message",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Отредактирована отправленная рассылка #{broadcast_id}",
        details_json=result,
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.delete("/{broadcast_id}/sent-message")
async def revoke_sent_broadcast_message(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
):
    await _load_manageable(service, context, broadcast_id)
    try:
        result = await service.revoke_sent_messages(broadcast_id=broadcast_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])

    action_logs = ActionLogService(ActionLogRepository(service.broadcast_repo.session))
    await action_logs.record(
        actor_type="admin",
        actor_id=None,
        actor_name=actor_name,
        action="revoke_sent_message",
        entity_type="broadcast",
        entity_id=broadcast_id,
        summary=f"Отозваны сообщения отправленной рассылки #{broadcast_id}",
        details_json=result,
    )
    await service.broadcast_repo.session.commit()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result


@router.get("/{broadcast_id}/logs")
async def get_broadcast_logs(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _load_viewable(service, context, broadcast_id)
    return {"items": await service.logs(broadcast_id)}


@router.get("/{broadcast_id}/responses")
async def get_broadcast_button_responses(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _load_viewable(service, context, broadcast_id)
    return {"items": await service.button_responses(broadcast_id)}


@router.get("/{broadcast_id}/export")
async def export_broadcast(
    broadcast_id: int,
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _load_viewable(service, context, broadcast_id)
    file_name, content = await service.build_export(broadcast_id, actor_id=context.actor_id)
    return {
        "file_name": file_name,
        "format": "xlsx",
        "content_base64": base64.b64encode(content).decode("ascii"),
    }
