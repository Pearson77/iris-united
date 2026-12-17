"""Достижения: студент подаёт подтверждение, проверяющий начисляет или отклоняет."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from dataclasses import replace
from typing import Literal
from urllib.parse import quote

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
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from src.api_serialization import achievement_detail, achievement_summary
from src.authorization import ProactiveContext, require_participant, require_review
from src.config import Settings, get_settings
from src.db.models import (
    ACHIEVEMENT_APPROVED,
    ACHIEVEMENT_PENDING,
    ACHIEVEMENT_REJECTED,
    ACHIEVEMENT_STATUS_TITLES,
    ACHIEVEMENT_STATUSES,
    ACHIEVEMENT_WITHDRAWN,
    SEMESTER_ACTIVE,
    SOURCE_ACHIEVEMENT,
    Achievement,
    AchievementAttachment,
    AchievementCategory,
    Semester,
    now_utc,
)
from src.dependencies import (
    get_db_session,
    get_files_client,
    get_readonly_session,
    get_sender_client,
    get_users_client,
    require_section_access,
)
from src.routers.common import journal, notify
from src.services.awards import Person, put_award
from src.services.canonical_identities import canonical_id
from src.services.files_client import FilesServiceError
from src.services.ledger import active_semester
from src.services.achievement_scoring import prepare_score
from src.services.achievement_access import reviewable_profiles
from src.services.notifications import achievement_review_text

router = APIRouter(prefix="/achievements", tags=["achievements"])

FILES_FIELD = "files"
# Грамоты и сертификаты — сканы, фото или PDF.
ACCEPTED_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/webp", "application/pdf"}
)


class ReviewIn(BaseModel):
    decision: Literal["approve", "reject"]
    # Пусто при одобрении — стандартные баллы категории.
    points: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    comment: str = Field(default="", max_length=4000)


async def _load_visible(
    session: AsyncSession, achievement_id: int, context: ProactiveContext, users_client
) -> Achievement:
    row = await session.get(Achievement, achievement_id)
    # Чужое достижение для студента не существует: 404, а не 403.
    actor_id = await canonical_id(session, context.actor_id) if context.actor_id is not None else None
    allowed = row is not None and row.profile_id in await reviewable_profiles(context, [row.profile_id], users_client)
    if row is None or not (allowed or row.profile_id == actor_id):
        raise HTTPException(status_code=404, detail="Достижение не найдено")
    return row


async def _detail(session, row, context, users_client, *, suggested_points):
    # Only own-action identity changes; physical audit context and grants stay intact.
    actor_id = await canonical_id(session, context.actor_id) if context.actor_id is not None else None
    can_review = row.profile_id in await reviewable_profiles(
        context, [row.profile_id], users_client)
    payload = achievement_detail(row, replace(context, actor_id=actor_id),
        suggested_points=suggested_points, show_scoring=can_review)
    payload["can_review"] = can_review
    return payload


async def _suggested_points(session: AsyncSession, row: Achievement) -> Decimal | int | None:
    if row.scoring_mode == "manual":
        return None
    if row.calculated_points is not None:
        return row.calculated_points
    if row.category_id is None:
        return None
    category = await session.get(AchievementCategory, row.category_id)
    return category.default_points if category else None


@router.get("")
async def list_achievements(
    scope: Literal["mine", "all"] | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    semester_id: int | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    users_client=Depends(get_users_client),
):
    """Свои достижения, а проверяющему — все (по умолчанию очередь на проверке)."""
    effective = scope or ("all" if context.can_review else "mine")
    if not context.can_review:
        effective = "mine"
    if status_filter and status_filter not in ACHIEVEMENT_STATUSES:
        raise HTTPException(status_code=422, detail=f"Неизвестный статус: {status_filter}")
    query = select(Achievement)
    if effective == "all" and not context.can_review_global:
        profile_ids = (await session.scalars(select(Achievement.profile_id).distinct())).all()
        allowed = await reviewable_profiles(context, profile_ids, users_client)
        query = query.where(Achievement.profile_id.in_(allowed))
    if effective == "mine":
        if context.actor_id is None:
            return {"items": [], "total": 0, "scope": effective, "status_counts": {}}
        query = query.where(Achievement.profile_id == await canonical_id(session, context.actor_id))
    if semester_id is not None:
        query = query.where(Achievement.semester_id == semester_id)
    needle = search.strip()
    if needle:
        pattern = f"%{needle}%"
        query = query.where(
            or_(Achievement.title.ilike(pattern), Achievement.full_name.ilike(pattern))
        )
    filtered = query.subquery()
    counts_query = select(filtered.c.status, func.count()).group_by(filtered.c.status)
    status_counts = {
        code: int(total) for code, total in (await session.execute(counts_query)).all()
    }
    if status_filter:
        query = query.where(Achievement.status == status_filter)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (
        await session.scalars(
            query.order_by(Achievement.created_at.desc(), Achievement.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [achievement_summary(row, show_scoring=context.can_review_global or (effective == "all" and context.can_review)) for row in rows],
        "total": int(total or 0),
        "scope": effective,
        "status_counts": status_counts,
        "statuses": [
            {"code": code, "title": ACHIEVEMENT_STATUS_TITLES[code]}
            for code in ACHIEVEMENT_STATUSES
        ],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_achievement(
    http_request: HttpRequest,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    users_client=Depends(get_users_client),
    settings: Settings = Depends(get_settings),
):
    """Подаёт достижение: поля и файлы-подтверждения одной multipart-формой."""
    require_participant(context)
    semester = await active_semester(session)
    if semester is None:
        raise HTTPException(
            status_code=409, detail="Сейчас нет идущего семестра — достижения не принимаются"
        )
    form = await http_request.form()
    title = str(form.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="Укажите, в чём вы участвовали")
    if len(title) > 300:
        raise HTTPException(status_code=422, detail="Название — не длиннее 300 символов")
    description = str(form.get("description") or "").strip()
    if len(description) > 4000:
        raise HTTPException(status_code=422, detail="Описание — не длиннее 4000 символов")

    category: AchievementCategory | None = None
    raw_category = str(form.get("category_id") or "").strip()
    if raw_category:
        try:
            category = await session.get(AchievementCategory, int(raw_category))
        except ValueError:
            category = None
        if category is None or not category.is_active or category.code is None:
            raise HTTPException(status_code=422, detail="Неизвестный вид достижения")
    if category is None:
        raise HTTPException(status_code=422, detail="Выберите категорию достижения")
    level_code = str(form.get("level_code") or "").strip()
    involvement_code = str(form.get("involvement_code") or "").strip()
    try:
        scoring = prepare_score(category.code, category.default_points,
            str(form.get("subtype_code") or "").strip(), level_code, involvement_code)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    activity_date: date | None = None
    raw_date = str(form.get("activity_date") or "").strip()
    if raw_date:
        try:
            activity_date = date.fromisoformat(raw_date)
        except ValueError:
            raise HTTPException(status_code=422, detail="Дата — в формате ГГГГ-ММ-ДД")

    uploads = [
        item
        for item in form.getlist(FILES_FIELD)
        if (isinstance(item, UploadFile) or hasattr(item, "read")) and item.filename
    ]
    if not uploads:
        raise HTTPException(
            status_code=422, detail="Приложите подтверждение: грамоту, сертификат или фото"
        )
    if len(uploads) > settings.max_attachments:
        raise HTTPException(
            status_code=422, detail=f"Не больше {settings.max_attachments} файлов"
        )
    contents: list[tuple[str, str, bytes]] = []
    for item in uploads:
        content_type = (item.content_type or "").split(";")[0].strip().lower()
        if content_type not in ACCEPTED_TYPES:
            raise HTTPException(
                status_code=422,
                detail=f"«{item.filename}»: подходят только JPEG, PNG, WebP и PDF",
            )
        data = await item.read()
        if len(data) > settings.max_attachment_bytes:
            limit_mb = settings.max_attachment_bytes // (1024 * 1024)
            raise HTTPException(status_code=413, detail=f"«{item.filename}» больше {limit_mb} МБ")
        if not data:
            raise HTTPException(status_code=422, detail=f"«{item.filename}» пустой")
        contents.append((item.filename, content_type, data))
    if files_client is None:
        raise HTTPException(status_code=503, detail="Хранилище файлов недоступно")

    owner_id = await canonical_id(session, int(context.actor_id))
    info = await users_client.scope_info([owner_id]) if users_client else {}
    person = Person.from_scope_info(owner_id, info.get(owner_id))
    row = Achievement(
        semester_id=semester.id,
        profile_id=person.profile_id,
        full_name=(person.full_name or context.display_name)[:255],
        study_group_id=person.study_group_id,
        study_group_title=person.study_group_title[:255],
        category_id=category.id if category else None,
        category_title=category.title if category else "",
        **scoring,
        title=title,
        description=description,
        activity_date=activity_date,
        status=ACHIEVEMENT_PENDING,
        attachments=[],
    )
    session.add(row)
    await session.flush()

    stored_ids: list[int] = []
    try:
        for file_name, content_type, data in contents:
            stored = await files_client.upload(
                folder=f"achievement-{row.id}",
                filename=file_name,
                content=data,
                content_type=content_type,
                owner_profile_id=owner_id,
            )
            stored_ids.append(int(stored["id"]))
            row.attachments.append(
                AchievementAttachment(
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

    await session.commit()
    journal(
        context,
        action="proactive.achievement.create",
        entity_type="achievement",
        entity_id=row.id,
        summary=f"Подано достижение № {row.id}: {row.title}",
    )
    return await _detail(
        session, row, context, users_client, suggested_points=row.calculated_points
    )


@router.get("/{achievement_id}")
async def get_achievement(
    achievement_id: int,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    users_client=Depends(get_users_client),
):
    row = await _load_visible(session, achievement_id, context, users_client)
    return await _detail(
        session, row, context, users_client, suggested_points=await _suggested_points(session, row)
    )


@router.post("/{achievement_id}/withdraw")
async def withdraw_achievement(
    achievement_id: int,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
):
    row = await _load_visible(session, achievement_id, context, users_client)
    if row.profile_id != (await canonical_id(session, context.actor_id) if context.actor_id is not None else None):
        raise HTTPException(status_code=403, detail="Отозвать можно только своё достижение")
    if row.status != ACHIEVEMENT_PENDING:
        raise HTTPException(status_code=409, detail="Достижение уже проверено")
    row.status = ACHIEVEMENT_WITHDRAWN
    row.updated_at = now_utc()
    await session.commit()
    journal(
        context,
        action="proactive.achievement.withdraw",
        entity_type="achievement",
        entity_id=row.id,
        summary=f"Достижение № {row.id} отозвано",
    )
    return await _detail(session, row, context, users_client, suggested_points=None)


@router.post("/{achievement_id}/review")
async def review_achievement(
    achievement_id: int,
    body: ReviewIn,
    background: BackgroundTasks,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    sender_client=Depends(get_sender_client),
    settings: Settings = Depends(get_settings),
    users_client=Depends(get_users_client),
):
    """Решение по достижению. Его можно пересмотреть, пока семестр идёт."""
    require_review(context)
    row = await _load_visible(session, achievement_id, context, users_client)
    if row.profile_id not in await reviewable_profiles(context, [row.profile_id], users_client):
        raise HTTPException(status_code=403, detail="Рассматривать можно только достижения студентов своей кафедры")
    if row.status == ACHIEVEMENT_WITHDRAWN:
        raise HTTPException(status_code=409, detail="Студент отозвал это достижение")
    semester = await session.get(Semester, row.semester_id)
    if semester is None or semester.status != SEMESTER_ACTIVE:
        raise HTTPException(
            status_code=409, detail="Семестр закрыт — его итоги уже не меняются"
        )
    comment = body.comment.strip()
    person = Person(
        profile_id=row.profile_id,
        full_name=row.full_name,
        study_group_id=row.study_group_id,
        study_group_title=row.study_group_title,
    )
    if body.decision == "approve":
        points = body.points if body.points is not None else await _suggested_points(session, row)
        if points is None:
            raise HTTPException(
                status_code=422, detail="Укажите, сколько баллов начислить"
            )
        row.status = ACHIEVEMENT_APPROVED
        row.awarded_points = points
    else:
        if not comment:
            raise HTTPException(status_code=422, detail="Напишите, почему отклонено")
        row.status = ACHIEVEMENT_REJECTED
        row.awarded_points = None
    row.review_comment = comment
    row.reviewer_profile_id = context.actor_id
    row.reviewer_name = context.display_name[:255]
    row.reviewed_at = now_utc()
    row.updated_at = now_utc()
    await put_award(
        session,
        source=SOURCE_ACHIEVEMENT,
        source_ref=str(row.id),
        person=person,
        semester_id=row.semester_id,
        points=row.awarded_points or 0,
        title=f"Достижение: {row.title}",
        comment=comment,
        actor_profile_id=context.actor_id,
        actor_name=context.display_name,
    )
    await session.commit()
    journal(
        context,
        action="proactive.achievement.review",
        entity_type="achievement",
        entity_id=row.id,
        summary=(
            f"Достижение № {row.id}: {ACHIEVEMENT_STATUS_TITLES[row.status].lower()}"
            + (f", {row.awarded_points} б." if row.awarded_points else "")
        ),
        details={"profile_id": row.profile_id, "points": float(row.awarded_points) if row.awarded_points is not None else None},
    )
    background.add_task(
        notify, sender_client, row.profile_id,
        achievement_review_text(row, settings.public_base_url),
    )
    return await _detail(
        session, row, context, users_client, suggested_points=await _suggested_points(session, row)
    )


@router.get("/{achievement_id}/attachments/{attachment_id}/content")
async def attachment_content(
    achievement_id: int,
    attachment_id: int,
    download: bool = Query(default=False),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    files_client=Depends(get_files_client),
    users_client=Depends(get_users_client),
):
    row = await _load_visible(session, achievement_id, context, users_client)
    attachment = next((item for item in row.attachments if item.id == attachment_id), None)
    if attachment is None:
        raise HTTPException(status_code=404, detail="Файл не найден")
    return await stream_file(
        files_client,
        attachment.file_id,
        attachment.content_type,
        attachment.file_name,
        download=download,
    )


async def stream_file(
    files_client, file_id: int, content_type: str, file_name: str, *, download: bool
) -> StreamingResponse:
    if files_client is None:
        raise HTTPException(status_code=503, detail="Хранилище файлов недоступно")
    try:
        upstream = await files_client.open_content(file_id)
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail=f"Не удалось получить файл: {exc}")
    length = None
    if not upstream.headers.get("content-encoding"):
        length = upstream.headers.get("content-length")
    name = "".join(ch for ch in (file_name or "file") if ch >= " " and ch != "\x7f")
    name = name.replace("/", "_").replace("\\", "_") or "file"
    ascii_name = name.encode("ascii", "ignore").decode("ascii").replace('"', "") or "file"
    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": (
            f"{disposition}; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(name, safe='')}"
        ),
        "Cache-Control": "private, max-age=3600",
        # Типы закрыты списком при загрузке, а nosniff не даёт браузеру угадать
        # в файле что-то другое.
        "X-Content-Type-Options": "nosniff",
    }
    if length:
        headers["Content-Length"] = length
    return StreamingResponse(
        upstream.aiter_bytes(),
        media_type=content_type or "application/octet-stream",
        headers=headers,
        background=BackgroundTask(upstream.aclose),
    )
