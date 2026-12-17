from __future__ import annotations

import logging
from datetime import date
from urllib.parse import quote, urlparse

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request as HttpRequest,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from src.api_serialization import detail_payload, summary_payload
from src.app_logger import get_app_logger
from src.request_types.appeal import RECIPIENTS
from src.authorization import RequestsContext, require_create, require_manage
from src.config import Settings, get_settings
from src.db.models import (
    AUTHOR_KIND_TITLES,
    AUTHOR_KINDS,
    CLOSED_STATUSES,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_IN_PROGRESS,
    STATUS_PENDING,
    STATUS_TITLES,
    STATUSES,
    Request,
    RequestAttachment,
    RequestStatusChange,
    now_utc,
)
from src.dependencies import (
    get_db_session,
    get_files_client,
    get_proactive_client,
    get_readonly_session,
    get_sender_client,
    require_section_access,
)
from src.repositories.request_repository import RequestQuery, RequestRepository
from src.request_types.base import RequestValidationError
from src.request_types.registry import REQUEST_TYPES, get_type
from src.services.files_client import FilesServiceError
from src.services.notifications import created_text, status_text
from src.services.proactive_client import (
    STATE_COMMITTED,
    STATE_HELD,
    STATE_RELEASED,
    ProactiveServiceError,
    ReservationRefused,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/requests", tags=["requests"])

SCOPE_MINE = "mine"
SCOPE_ALL = "all"

# Поля формы подачи, которые не относятся к полям вида заявки.
FILES_FIELD = "files"


class StatusIn(BaseModel):
    status: str
    # None — не трогать уже сохранённую ссылку, "" — стереть.
    result_url: str | None = Field(default=None, max_length=1000)
    comment: str = Field(default="", max_length=4000)


# --------------------------------------------------------------------------
# Вспомогательное
# --------------------------------------------------------------------------


def _journal(
    context: RequestsContext, request: Request, action: str, summary: str
) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action=action,
        entity_type="request",
        entity_id=request.id,
        summary=summary,
        details_json={
            "request_id": request.id,
            "type": request.type,
            "title": request.title,
            "status": request.status,
            "author_profile_id": request.author_profile_id,
        },
    )


async def _notify(sender_client, profile_id: int, text: str) -> None:
    if sender_client is None:
        return
    delivered = await sender_client.notify(profile_id, text)
    if not delivered:
        logger.info("request notification was not delivered: profile_id=%s", profile_id)


def _normalize_url(raw: str) -> str:
    value = raw.strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(
            status_code=422,
            detail="Ссылка должна начинаться с http:// или https://",
        )
    return value


# Состояние баллов, которое соответствует статусу заявки на приз.
RESERVATION_STATE_BY_STATUS: dict[str, str] = {
    STATUS_PENDING: STATE_HELD,
    STATUS_IN_PROGRESS: STATE_HELD,
    STATUS_DONE: STATE_COMMITTED,
    STATUS_CANCELLED: STATE_RELEASED,
}


async def _sync_points(
    proactive_client, request: Request, status_code: str
) -> dict | None:
    """Приводит резерв баллов к статусу заявки; отказ — понятная человеку ошибка."""
    if proactive_client is None:
        raise HTTPException(status_code=503, detail="Сервис баллов недоступен")
    try:
        return await proactive_client.reserve(
            request_id=request.id,
            profile_id=request.author_profile_id,
            prize_id=int(request.payload.get("prize_id") or 0),
            quantity=int(request.payload.get("quantity") or 1),
            state=RESERVATION_STATE_BY_STATUS[status_code],
        )
    except ReservationRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ProactiveServiceError as exc:
        raise HTTPException(status_code=503, detail=f"Сервис баллов недоступен: {exc}")


def _prize_title(reservation: dict) -> str:
    title = str(reservation.get("prize_title") or "Приз")
    quantity = int(reservation.get("quantity") or 1)
    return title if quantity == 1 else f"{title} × {quantity}"


async def _load_visible(
    repository: RequestRepository, request_id: int, context: RequestsContext
) -> Request:
    request = await repository.get(request_id)
    # Чужая заявка для автора не существует: 404, а не 403, чтобы по номерам
    # нельзя было перебрать, сколько заявок подали другие.
    if request is None or not (context.is_author(request.author_profile_id) or context.can_review(request)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заявка не найдена")
    return request


def _add_history(
    request: Request, context: RequestsContext, from_status: str, comment: str
) -> None:
    request.history.append(
        RequestStatusChange(
            from_status=from_status,
            to_status=request.status,
            actor_profile_id=context.actor_id,
            actor_name=context.display_name,
            comment=comment,
            created_at=now_utc(),
        )
    )


# --------------------------------------------------------------------------
# Маршруты
# --------------------------------------------------------------------------


@router.get("/types")
async def list_types(
    context: RequestsContext = Depends(require_section_access),
    settings: Settings = Depends(get_settings),
):
    """Виды заявок, доступные для подачи, и ограничения на вложения."""
    return {
        "items": [
            item.describe() for item in REQUEST_TYPES.values() if context.can_create_type(item)
        ],
        "max_attachments": settings.max_attachments,
        "max_attachment_bytes": settings.max_attachment_bytes,
    }


@router.get("/meta")
async def meta(context: RequestsContext = Depends(require_section_access)):
    """Справочники для фильтров и что человеку можно в разделе."""
    return {
        "statuses": [{"code": code, "title": STATUS_TITLES[code]} for code in STATUSES],
        "author_kinds": [
            {"code": code, "title": AUTHOR_KIND_TITLES[code]} for code in AUTHOR_KINDS
        ],
        "types": [{"code": item.code, "title": item.title} for item in REQUEST_TYPES.values()],
        "can_create": context.can_create,
        "can_manage": context.can_manage,
        # Какие виды человек рассматривает; null — все.
        "manage_types": (
            None if context.managed_types() is None else list(context.managed_types())
        ),
    }


@router.get("")
async def list_requests(
    scope: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    type_filter: str | None = Query(default=None, alias="type"),
    author_kind: str | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    created_from: date | None = Query(default=None),
    created_to: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    context: RequestsContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
):
    """Список заявок. Без права рассмотрения — только свои, что бы ни просили."""
    effective_scope = scope or (SCOPE_ALL if context.can_manage else SCOPE_MINE)
    if effective_scope not in {SCOPE_MINE, SCOPE_ALL}:
        raise HTTPException(status_code=422, detail="Неизвестная область списка")
    if not context.can_manage:
        effective_scope = SCOPE_MINE
    if status_filter and status_filter not in STATUSES:
        raise HTTPException(status_code=422, detail=f"Неизвестный статус: {status_filter}")
    if author_kind and author_kind not in AUTHOR_KINDS:
        raise HTTPException(status_code=422, detail=f"Неизвестный автор: {author_kind}")

    query = RequestQuery(
        author_profile_id=context.actor_id if effective_scope == SCOPE_MINE else None,
        recipients=context.recipients if effective_scope == SCOPE_ALL and not context.is_system_admin else None,
        departments=tuple(context.departments),
        status=status_filter or None,
        type=type_filter or None,
        types=context.managed_types() if effective_scope == SCOPE_ALL else None,
        author_kind=author_kind or None,
        search=search,
        created_from=created_from,
        created_to=created_to,
        limit=limit,
        offset=offset,
    )
    if query.author_profile_id is None and effective_scope == SCOPE_MINE:
        return {"items": [], "total": 0, "limit": limit, "offset": offset,
                "scope": effective_scope, "status_counts": {}}
    repository = RequestRepository(session)
    rows, total = await repository.page(query)
    return {
        "items": [summary_payload(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "scope": effective_scope,
        "status_counts": await repository.status_counts(query),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_request(
    http_request: HttpRequest,
    background: BackgroundTasks,
    context: RequestsContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    sender_client=Depends(get_sender_client),
    proactive_client=Depends(get_proactive_client),
    settings: Settings = Depends(get_settings),
):
    """Подаёт заявку: поля вида и вложения приходят одной multipart-формой."""
    require_create(context)
    form = await http_request.form()
    request_type = get_type(str(form.get("type") or ""))
    if request_type is None:
        raise HTTPException(status_code=422, detail="Неизвестный вид заявки")
    if not context.can_create_type(request_type):
        raise HTTPException(status_code=403, detail="Эту заявку вам подать нельзя")

    values = {
        key: value for key, value in form.items() if isinstance(value, str)
    }
    try:
        title, payload = request_type.clean(str(form.get("title") or ""), values)
    except RequestValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    if request_type.code == "appeal":
        payload["recipient_title"] = RECIPIENTS[payload["recipient"]]
        if payload["recipient"] == "department":
            if not context.study_department:
                raise HTTPException(422, "Кафедра группы не определена. Обратитесь в учебный отдел.")
            payload["department_id"] = context.study_department

    uploads = [
        item
        for item in form.getlist(FILES_FIELD)
        if isinstance(item, UploadFile) or hasattr(item, "read")
    ]
    uploads = [item for item in uploads if item.filename]
    if request_type.auto_title:
        # Настоящий заголовок станет известен после резерва — по названию приза.
        title = title or request_type.title
    if uploads and not request_type.attachments.allowed:
        raise HTTPException(status_code=422, detail="К этой заявке файлы не прикладываются")
    if request_type.attachments.required and not uploads:
        raise HTTPException(
            status_code=422,
            detail=f"Приложите файлы: «{request_type.attachments.title}»",
        )
    if len(uploads) > settings.max_attachments:
        raise HTTPException(
            status_code=422,
            detail=f"Не больше {settings.max_attachments} файлов в одной заявке",
        )

    # Сначала читаем и проверяем всё, потом пишем: отказ из-за десятого фото не
    # должен оставлять в хранилище девять сирот.
    contents: list[tuple[str, str, bytes]] = []
    for item in uploads:
        content_type = (item.content_type or "").split(";")[0].strip().lower()
        if not request_type.accepts(content_type):
            raise HTTPException(
                status_code=422,
                detail=f"«{item.filename}»: подходят только JPEG, PNG и WebP",
            )
        data = await item.read()
        if len(data) > settings.max_attachment_bytes:
            limit_mb = settings.max_attachment_bytes // (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"«{item.filename}» больше {limit_mb} МБ",
            )
        if not data:
            raise HTTPException(status_code=422, detail=f"«{item.filename}» пустой")
        contents.append((item.filename, content_type, data))

    if contents and files_client is None:
        raise HTTPException(status_code=503, detail="Хранилище файлов недоступно")

    request = Request(
        type=request_type.code,
        status=STATUS_PENDING,
        title=title,
        payload=payload,
        author_profile_id=int(context.actor_id),
        author_name=context.display_name,
        author_kind=context.author_kind,
        # Пустые коллекции сразу: иначе первое обращение к ним после flush
        # полезет в базу ленивой загрузкой, а в async это ошибка.
        attachments=[],
        history=[],
    )
    session.add(request)
    await session.flush()
    _add_history(request, context, "", "")

    stored_ids: list[int] = []
    try:
        for file_name, content_type, data in contents:
            stored = await files_client.upload(
                folder=str(request.id),
                filename=file_name,
                content=data,
                content_type=content_type,
                owner_profile_id=context.actor_id,
            )
            stored_ids.append(int(stored["id"]))
            request.attachments.append(
                RequestAttachment(
                    file_id=int(stored["id"]),
                    file_name=file_name[:255],
                    content_type=content_type,
                    size_bytes=len(data),
                    created_at=now_utc(),
                )
            )
    except FilesServiceError as exc:
        await session.rollback()
        for file_id in stored_ids:
            await files_client.delete(file_id)
        raise HTTPException(status_code=502, detail=f"Не удалось сохранить файлы: {exc}")

    if request_type.reserves_points:
        reservation = await _sync_points(proactive_client, request, STATUS_PENDING)
        request.title = _prize_title(reservation)[:300]
        request.payload = {
            **request.payload,
            "prize_title": str(reservation.get("prize_title") or ""),
            "points": int(reservation.get("points") or 0),
        }
    try:
        await session.commit()
    except Exception:
        if request_type.reserves_points:
            # Заявка не сохранилась — баллы не должны остаться отложенными.
            try:
                await _sync_points(proactive_client, request, STATUS_CANCELLED)
            except HTTPException:
                logger.warning("could not release points of unsaved request %s", request.id)
        raise
    _journal(context, request, "request.create", f"Подана заявка № {request.id}")
    background.add_task(
        _notify, sender_client, request.author_profile_id,
        created_text(request, settings.public_base_url),
    )
    return detail_payload(request, context)


@router.get("/{request_id}")
async def get_request(
    request_id: int,
    context: RequestsContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
):
    request = await _load_visible(RequestRepository(session), request_id, context)
    return detail_payload(request, context)


@router.post("/{request_id}/status")
async def change_status(
    request_id: int,
    body: StatusIn,
    background: BackgroundTasks,
    context: RequestsContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    sender_client=Depends(get_sender_client),
    proactive_client=Depends(get_proactive_client),
    settings: Settings = Depends(get_settings),
):
    """Смена статуса рассматривающим; автор узнаёт о ней в мессенджере."""
    require_manage(context)
    request = await _load_visible(RequestRepository(session), request_id, context)
    if not context.can_review(request):
        raise HTTPException(403, "Нет доступа к рассмотрению заявки")
    if request.type == "appeal" and body.status in CLOSED_STATUSES and not body.comment.strip():
        raise HTTPException(422, "Введите ответ студенту")
    if body.status not in STATUSES:
        raise HTTPException(status_code=422, detail=f"Неизвестный статус: {body.status}")

    comment = body.comment.strip()
    result_url = None if body.result_url is None else _normalize_url(body.result_url)
    if body.status == request.status and result_url in (None, request.result_url) and not comment:
        raise HTTPException(
            status_code=409,
            detail=f"Заявка уже в статусе «{STATUS_TITLES[request.status]}»",
        )

    request_type = get_type(request.type)
    if request_type is not None and request_type.reserves_points and body.status != request.status:
        # Сначала баллы: не хватило — статус не меняется.
        await _sync_points(proactive_client, request, body.status)

    previous = request.status
    request.status = body.status
    if result_url is not None:
        request.result_url = result_url
    if body.status in CLOSED_STATUSES:
        request.resolution_comment = comment
        if previous not in CLOSED_STATUSES or request.resolved_at is None:
            request.resolved_at = now_utc()
    else:
        request.resolved_at = None
        request.resolution_comment = ""
    request.assignee_profile_id = context.actor_id
    request.assignee_name = context.display_name
    request.updated_at = now_utc()
    _add_history(request, context, previous, comment)
    await session.commit()

    _journal(
        context,
        request,
        "request.status",
        f"Заявка № {request.id}: «{STATUS_TITLES.get(previous, previous)}» → "
        f"«{STATUS_TITLES[request.status]}»",
    )
    background.add_task(
        _notify, sender_client, request.author_profile_id,
        status_text(request, comment, settings.public_base_url),
    )
    return detail_payload(request, context)


@router.post("/{request_id}/withdraw")
async def withdraw_request(
    request_id: int,
    context: RequestsContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    proactive_client=Depends(get_proactive_client),
):
    """Автор отзывает свою заявку, пока её не взяли в работу."""
    request = await _load_visible(RequestRepository(session), request_id, context)
    if not context.is_author(request.author_profile_id):
        raise HTTPException(status_code=403, detail="Отозвать можно только свою заявку")
    if request.status != STATUS_PENDING:
        raise HTTPException(
            status_code=409,
            detail="Заявку уже взяли в работу — отозвать её нельзя",
        )
    request_type = get_type(request.type)
    if request_type is not None and request_type.reserves_points:
        await _sync_points(proactive_client, request, STATUS_CANCELLED)
    request.status = STATUS_CANCELLED
    request.resolved_at = now_utc()
    request.updated_at = now_utc()
    _add_history(request, context, STATUS_PENDING, "Отозвана автором")
    await session.commit()
    _journal(context, request, "request.withdraw", f"Заявка № {request.id} отозвана")
    return detail_payload(request, context)


@router.get("/{request_id}/attachments/{attachment_id}/content")
async def attachment_content(
    request_id: int,
    attachment_id: int,
    download: bool = Query(default=False),
    context: RequestsContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    files_client=Depends(get_files_client),
):
    request = await _load_visible(RequestRepository(session), request_id, context)
    attachment = next((item for item in request.attachments if item.id == attachment_id), None)
    if attachment is None:
        raise HTTPException(status_code=404, detail="Файл не найден")
    if files_client is None:
        raise HTTPException(status_code=503, detail="Хранилище файлов недоступно")
    try:
        upstream = await files_client.open_content(attachment.file_id)
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail=f"Не удалось получить файл: {exc}")

    length = None
    if not upstream.headers.get("content-encoding"):
        length = upstream.headers.get("content-length")
    return StreamingResponse(
        upstream.aiter_bytes(),
        media_type=attachment.content_type or "application/octet-stream",
        headers=_content_headers(attachment, length, download=download),
        background=BackgroundTask(upstream.aclose),
    )


def _content_headers(
    attachment: RequestAttachment, length: str | None, *, download: bool
) -> dict[str, str]:
    name = "".join(
        ch for ch in (attachment.file_name or "file") if ch >= " " and ch != "\x7f"
    )
    name = name.replace("/", "_").replace("\\", "_") or "file"
    ascii_name = name.encode("ascii", "ignore").decode("ascii").replace('"', "") or "file"
    # Фото показываются прямо в карточке. Это безопасно, потому что типы
    # закрыты списком изображений при загрузке, а nosniff не даёт браузеру
    # угадать в них что-то другое.
    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": (
            f"{disposition}; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(name, safe='')}"
        ),
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    }
    if length:
        headers["Content-Length"] = length
    return headers
