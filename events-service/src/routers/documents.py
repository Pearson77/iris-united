from __future__ import annotations

import json
import hashlib
import logging
from datetime import date, datetime, timezone
from typing import Any, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from src.api_serialization import detail_payload
from src.app_logger import get_app_logger
from src.authorization import EventsContext
from src.config import Settings, get_settings
from src.db.models import (
    DOC_OTHER,
    DOC_KINDS,
    DOC_MEMO,
    DOC_ORDER,
    DOC_ORDER_DRAFT,
    DOC_TITLES,
    MATCH_AMBIGUOUS,
    MATCH_NOT_FOUND,
    MATCH_STATUSES,
    ORDER_DIRECTIVE,
    ORDER_TYPE_TITLES,
    ORDER_TYPES,
    RECOGNITION_DONE,
    RECOGNITION_FAILED,
    SOURCE_MEMO,
    STATUS_CANCELLED,
    EventDocument,
)
from src.dependencies import (
    get_ai_client,
    get_db_session,
    get_files_client,
    get_users_client,
    require_section_access,
)
from src.repositories.event_repository import EventRepository
from src.services import event_service
from src.services.integration_jobs import queue_integration
from src.services.cloud_folder import resolve_department
from src.services.document_titles import extract_order_title
from src.services.ai_client import AiRecognitionError
from src.services.cloud_folder import (
    ensure_event_folder,
    folder_for,
    official_document_target,
)
from src.services.document_recognition import (
    extension_of,
    is_recognizable,
    recognize_memo,
    recognize_requisites,
)
from src.services.files_client import (
    CATEGORY_EVENT,
    CATEGORY_EVENT_OFFICIAL,
    FilesServiceError,
)
from src.services.memo_participants import apply_memo_participants, metadata as memo_metadata
from src.services.participant_store import (
    ParticipantRow,
    build_participants,
    match_rows,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events/{event_id}/documents", tags=["documents"])


async def _load_manageable(
    session: AsyncSession, event_id: int, context: EventsContext
):
    repository = EventRepository(session)
    event = await repository.get(event_id, for_update=True)
    # 404 и на «нет доступа» тоже: перебор идентификаторов не должен выдавать,
    # какие мероприятия есть у соседней кафедры.
    if event is None or not context.can_view_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Мероприятие не найдено"
        )
    if not context.can_manage_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав для изменения этого мероприятия",
        )
    await repository.load_relations(event)
    return event, repository


WORD_EXTENSIONS: frozenset[str] = frozenset({"doc", "docx"})


def _validate_upload(kind: str, order_type: str, filename: str, content_type: str) -> str:
    """Проверяет вид, формат и тип распорядительного документа.

    Возвращает тип распорядительного документа, который ляжет в строку.
    """
    if kind not in DOC_KINDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Неизвестный вид документа: {kind}",
        )
    if kind == DOC_ORDER_DRAFT:
        if extension_of(filename) not in WORD_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Проект распоряжения загружается файлом Word (.docx или .doc)",
            )
        # Проект бывает только у распоряжения: приказ приходит подписанным.
        return ORDER_DIRECTIVE
    if kind in (DOC_ORDER, DOC_MEMO) and not is_recognizable(filename, content_type):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Нужен скан подписанного документа: PDF, JPG или PNG",
        )
    if kind == DOC_ORDER:
        if order_type not in ORDER_TYPES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Укажите, распоряжение это или приказ",
            )
        return order_type
    return ""


async def _match_recognized(users_client, rows: list[dict[str, Any]], *, event=None) -> dict[str, Any]:
    """Строки из записки вместе с предложением матчинга и кандидатами."""
    parsed = [
        ParticipantRow(
            row_number=int(row["row_number"]),
            full_name=str(row["full_name"]),
            group_title=str(row.get("group_title") or ""),
        )
        for row in rows
    ]
    from src.services.excel_selection import match_event_time_rows
    historical=await match_event_time_rows(event,users_client,parsed)if event is not None else None
    matches,available=historical if historical is not None else await match_rows(users_client,parsed)
    by_row = {int(item.get("row_number", 0)): item for item in matches}
    source_by_row = {int(item.get("row_number", 0)): item for item in rows}
    participants = []
    for row in parsed:
        match = by_row.get(row.row_number, {})
        match_status = str(match.get("match_status") or MATCH_NOT_FOUND)
        if match_status not in MATCH_STATUSES:
            match_status = MATCH_NOT_FOUND
        participants.append(
            {
                "row_number": row.row_number,
                # Как в записке — чтобы человек сверял глазами со сканом.
                "source_name": row.full_name,
                "source_group": row.group_title,
                "memo_department": str(source_by_row.get(row.row_number, {}).get("memo_department") or ""),
                "full_name": str(match.get("full_name") or row.full_name),
                "group_title": str(match.get("study_group_title") or row.group_title),
                "match_status": match_status,
                "profile_id": match.get("profile_id"),
                "study_group_id": match.get("study_group_id"),
                "candidates": (
                    list(match.get("candidates") or [])
                    if match_status == MATCH_AMBIGUOUS
                    else []
                ),
            }
        )
    return {"participants": participants, "matching_available": available}


async def _recognize(
    document: EventDocument,
    content: bytes,
    *,
    ai_client,
    users_client,
    settings: Settings,
) -> dict[str, Any]:
    """Спрашивает нейросеть о документе и запоминает ответ в строке.

    Ошибка распознавания не валит загрузку: файл уже в хранилище, а реквизиты
    и участников человек может ввести руками в том же окне.
    """
    recognition: dict[str, Any] = {key: value for key, value in memo_metadata(document).items() if key.startswith("_memo_") or key == "_confirmation_method"}
    recognition["error"] = ""
    if document.kind == DOC_ORDER:
        recognition.update({"number": "", "date": None, "date_text": "", "document_type": ""})
    else:
        recognition.update(
            {"participants": [], "matching_available": False, "held_on": None}
        )

    if ai_client is None:
        recognition["error"] = "Распознавание нейросетью не настроено — заполните вручную"
    else:
        try:
            if document.kind == DOC_ORDER:
                recognition.update(
                    await recognize_requisites(
                        ai_client,
                        content,
                        filename=document.file_name,
                        content_type=document.content_type,
                        dpi=settings.ai_render_dpi,
                    )
                )
            else:
                memo = await recognize_memo(
                    ai_client,
                    content,
                    filename=document.file_name,
                    content_type=document.content_type,
                    dpi=settings.ai_render_dpi,
                    max_pages=settings.ai_max_pages,
                )
                recognition.update({key: value for key, value in memo.items() if key != "participants"})
                recognition.update(await _match_recognized(users_client, memo["participants"],event=event))
        except AiRecognitionError as exc:
            logger.warning("document %s recognition failed: %s", document.id, exc)
            recognition["error"] = f"Не удалось распознать документ: {exc}"

    if document.kind == DOC_MEMO and not recognition.get('error') and not recognition.get('validation_errors'):
        pages=1
        if content.startswith(b'%PDF-'):
            import pymupdf
            with pymupdf.open(stream=content,filetype='pdf')as pdf:pages=len(pdf)
        recognition['_server_memo_ai_v1']={'source_sha256':hashlib.sha256(content).hexdigest(),
            'source_pages':list(range(1,pages+1)),'complete_verified':True,'model':getattr(ai_client,'model','')}
    document.recognition_status = (
        RECOGNITION_FAILED if recognition["error"] else RECOGNITION_DONE
    )
    document.recognition_json = json.dumps(recognition, ensure_ascii=False)
    return recognition


def _upload_result(event, document: EventDocument, recognition, context) -> dict:
    return {
        "event": detail_payload(event, context),
        "document_id": document.id,
        "recognition": ({key: value for key, value in recognition.items() if not key.startswith("_memo_") and key not in {'_documentary_ai_v1','_server_memo_ai_v1'}}
                        if isinstance(recognition, dict) else recognition),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_document(
    event_id: int,
    file: UploadFile = File(...),
    kind: str = Form(...),
    order_type: str = Form(default=""),
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    users_client=Depends(get_users_client),
    ai_client=Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Загружает документ мероприятия в хранилище и распознаёт его.

    Подписанное распоряжение или приказ — нейросеть читает номер и дату в
    шапке; служебная записка — таблицу участников. Результат возвращается
    вместе с результатом автоматической проверки. Однозначные реквизиты и
    точно сопоставленные участники применяются сразу; сомнительные данные
    остаются для ручного подтверждения (`PUT .../requisites`, `POST .../participants`).

    Служебная записка и распоряжение уходят в общие папки дирекции на
    cloud.mirea.ru — ссылка оттуда попадает в отчётную выгрузку. Остальное
    ложится в папку мероприятия (S3).

    Загрузка синхронная и до конца: пока файл не лёг в хранилище, строки
    документа не появляется. Иначе в карточке остались бы записи, за которыми
    ничего нет, и отличить их от настоящих было бы нечем.
    """
    filename = file.filename or "document"
    stored_order_type = _validate_upload(
        kind, order_type.strip(), filename, file.content_type or ""
    )

    event, repository = await _load_manageable(session, event_id, context)

    upload_limit = max(0, min(settings.max_upload_bytes, 40 * 1024 * 1024))
    content = await file.read(upload_limit + 1)
    if not content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Файл пуст"
        )
    if len(content) > upload_limit:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=("Файл слишком большой. Максимальный размер — 40 МБ."
                    if upload_limit == 40 * 1024 * 1024 else
                    f"Файл слишком большой. Допустимый размер — {upload_limit / (1024 * 1024):g} МБ, не более 40 МБ."),
        )

    if files_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Хранилище файлов недоступно",
        )

    # The event row is locked above. Double clicks and retries must not store
    # another copy or spend another recognition request on identical memo bytes.
    source_hash = hashlib.sha256(content).hexdigest()
    if kind in {DOC_MEMO, DOC_OTHER}:
        for previous in event.documents:
            if previous.kind not in {DOC_MEMO, DOC_OTHER} or previous.size_bytes != len(content):continue
            previous_hash = memo_metadata(previous).get('_source_sha256')
            if not previous_hash and previous.file_id and callable(getattr(files_client, 'metadata', None)):
                try:previous_hash = (await files_client.metadata(previous.file_id)).get('checksum_sha256')
                except FilesServiceError as exc:
                    raise HTTPException(status_code=503, detail='Не удалось проверить повторную загрузку документа. Повторите позже.') from exc
                if not previous_hash:
                    try:
                        upstream = await files_client.open_content(previous.file_id)
                        try:
                            digest, size = hashlib.sha256(), 0
                            async for chunk in upstream.aiter_bytes():
                                size += len(chunk)
                                if size > len(content):
                                    raise ValueError('stored source size changed')
                                digest.update(chunk)
                            if size != len(content):
                                raise ValueError('stored source size changed')
                            previous_hash = digest.hexdigest()
                        finally:
                            await upstream.aclose()
                    except (FilesServiceError, ValueError) as exc:
                        raise HTTPException(status_code=503, detail='Не удалось проверить повторную загрузку документа. Повторите позже.') from exc
            if previous_hash == source_hash:
                # Re-upload is not an explicit recognition retry. Return the
                # existing source even after an earlier failed/ambiguous call.
                result = _upload_result(event, previous, memo_metadata(previous), context)
                result['duplicate'] = True
                result['document_kind'] = previous.kind
                return result

    # Папка мероприятия -- префикс ключа в S3 или папка в облаке, если оно
    # включено. Могла не создаться в момент «провести»: досоздаём здесь.
    folder = event.cloud_folder_path or folder_for(event)
    if settings.cloud_folders_enabled:
        if not event.subdivision_short_name:
            await resolve_department(event,users_client)
        if not await ensure_event_folder(event,files_client,enabled=True):
            raise HTTPException(status_code=502,detail='Не удалось подготовить папку мероприятия. Повторите загрузку.')
        folder = event.cloud_folder_path
    category = CATEGORY_EVENT
    official = official_document_target(event, kind, filename, settings)
    if official is not None:
        folder, filename = official
        category = CATEGORY_EVENT_OFFICIAL
    if kind == DOC_MEMO:
        stem, dot, extension = filename.rpartition(".")
        suffix = f" (СЗ {uuid4().hex[:12]})"
        filename = f"{stem[:200]}{suffix}.{extension[:10]}" if dot else f"{filename[:200]}{suffix}"
    try:
        uploaded = await files_client.upload(
            folder=folder,
            filename=filename,
            content=content,
            content_type=file.content_type or "application/octet-stream",
            owner_profile_id=context.actor_id,
            category=category,
        )
    except FilesServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось сохранить файл: {exc}. Попробуйте ещё раз.",
        ) from exc

    if not event.cloud_folder_path and official is None:
        await ensure_event_folder(
            event, files_client, enabled=settings.cloud_folders_enabled
        )

    document = EventDocument(
        event_id=event.id,
        kind=kind,
        order_type=stored_order_type,
        file_id=uploaded.get("id"),
        file_name=str(uploaded.get("original_filename") or file.filename or ""),
        content_type=str(uploaded.get("content_type") or file.content_type or ""),
        size_bytes=int(uploaded.get("size_bytes") or len(content)),
        cloud_url=str(uploaded.get("external_url") or ""),
        doc_title=extract_order_title(content,filename) if kind in (DOC_ORDER,DOC_ORDER_DRAFT) else '',
        uploaded_by_profile_id=context.actor_id,
        uploaded_by_name=context.display_name[:255],
    )
    if kind == DOC_MEMO:
        document.recognition_json = json.dumps({"_memo_confirmation_required": True})
    session.add(document)
    await session.flush()

    recognition = None
    async_evidence=kind in {DOC_OTHER,DOC_MEMO} and content.startswith(b'%PDF-')
    if async_evidence:
        from src.services.documentary_recognition_jobs import queue_documentary_recognition
        queue_documentary_recognition(session,event,document,actor=context.display_name,source_sha256=source_hash)
    if kind == DOC_ORDER or (kind == DOC_MEMO and not async_evidence):
        recognition = await _recognize(
            document,
            content,
            ai_client=ai_client,
            users_client=users_client,
            settings=settings,
        )
        await session.flush()

    await repository.load_relations(event)
    if kind == DOC_ORDER or (kind == DOC_MEMO and not async_evidence):
        from src.services.automatic_document_application import apply_recognized_document
        recognition = await apply_recognized_document(event, document, session=session, repository=repository,
            settings=settings, context=context, files_client=files_client, users_client=users_client, fresh_matching=True)
    event_service.recompute_status(event)
    if kind == DOC_MEMO:
        metadata = memo_metadata(document)
        metadata['_source_sha256'] = source_hash
        document.recognition_json = json.dumps(metadata, ensure_ascii=False)
    if settings.cloud_folders_enabled or settings.notify_profile_id:
        queue_integration(session,event,kind=kind,actor=context.display_name,filename=document.file_name,
            update_memo=kind == DOC_ORDER, cleanup_templates=kind in (DOC_ORDER, DOC_MEMO))
    await session.flush()

    title = DOC_TITLES.get(kind, kind)
    if kind == DOC_ORDER:
        title = ORDER_TYPE_TITLES.get(stored_order_type, title)
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="event_document_upload",
        entity_type="event",
        entity_id=event.id,
        # Коротко: запись читают в истории мероприятия, где название уже есть.
        summary=f"{title}: {document.file_name}",
        details_json={
            "event_id": event.id,
            "kind": kind,
            "order_type": stored_order_type,
            "file_id": document.file_id,
            "file_name": document.file_name,
            "recognition_status": document.recognition_status,
            "status": event.status,
        },
    )
    return _upload_result(event, document, recognition, context)


async def _load_document(
    repository: EventRepository, event, document_id: int, kind: str | None = None
) -> EventDocument:
    document = await repository.document(document_id)
    if document is None or document.event_id != event.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Документ не найден"
        )
    if kind is not None and document.kind != kind:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Номер и дата есть только у распоряжения или приказа"
                if kind == DOC_ORDER
                else "Список участников берётся только из служебной записки"
            ),
        )
    return document


@router.post("/{document_id}/recognize")
async def recognize_again(
    event_id: int,
    document_id: int,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    users_client=Depends(get_users_client),
    ai_client=Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Распознать загруженный документ ещё раз — без повторной загрузки файла."""
    event, repository = await _load_manageable(session, event_id, context)
    document = await _load_document(repository, event, document_id)
    if document.kind == DOC_OTHER or (document.kind==DOC_MEMO and document.confirmed_at is None
            and (document.content_type=='application/pdf' or document.file_name.lower().endswith('.pdf'))):
        if not document.file_id or files_client is None:
            raise HTTPException(status_code=404,detail='Файл документа недоступен')
        source_hash=memo_metadata(document).get('_source_sha256')
        if not source_hash:
            response=await files_client.open_content(document.file_id)
            try:source_content=await response.aread()
            finally:await response.aclose()
            if not source_content.startswith(b'%PDF-'):
                raise HTTPException(status_code=422,detail='Распознавание подтверждающих документов поддерживает PDF')
            source_hash=hashlib.sha256(source_content).hexdigest()
        from src.services.documentary_recognition_jobs import queue_documentary_recognition
        queue_documentary_recognition(session,event,document,actor=context.display_name,source_sha256=source_hash,explicit_retry=True)
        return _upload_result(event,document,memo_metadata(document),context)
    if document.kind not in (DOC_ORDER, DOC_MEMO):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Распознаются только распорядительный документ и служебная записка",
        )
    if document.confirmed_at is not None or (document.kind == DOC_ORDER and document.requisites_confirmed):
        from src.services.automatic_document_application import apply_recognized_document
        recognition = await apply_recognized_document(event, document, session=session, repository=repository,
            settings=settings, context=context, files_client=files_client, users_client=users_client)
        return _upload_result(event, document, recognition, context)
    if not document.file_id or files_client is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Файл документа недоступен"
        )
    try:
        upstream = await files_client.open_content(document.file_id)
        try:
            content = await upstream.aread()
        finally:
            await upstream.aclose()
    except FilesServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Не удалось получить файл из хранилища",
        ) from exc

    recognition = await _recognize(
        document, content, ai_client=ai_client, users_client=users_client, settings=settings
    )
    await session.flush()
    await repository.load_relations(event)
    from src.services.automatic_document_application import apply_recognized_document
    recognition = await apply_recognized_document(event, document, session=session, repository=repository,
        settings=settings, context=context, files_client=files_client, users_client=users_client, fresh_matching=True)
    return _upload_result(event, document, recognition, context)




class ReportingEvidenceBody(BaseModel):
    expected_event_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_roster_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    coverage_subdivision_ids: list[StrictInt] = Field(min_length=1, max_length=100)
    evidence_role: Literal['program', 'theses', 'participant_appendix', 'report', 'signed_memo', 'other_report']
    confirm_document_supports_event: Literal[True]
    confirm_roster_is_actual: Literal[True]
    note: str = Field(default='', max_length=1000)


async def _load_reporting_confirmable(session, event_id, context, *, locked=False):
    repository = EventRepository(session)
    event = await repository.get(event_id, for_update=locked)
    if event is None or not context.can_view_event(event.subdivision_id, event.responsible_profile_id, event.unit_ids):
        raise HTTPException(status_code=404, detail='Мероприятие не найдено')
    if (not context.can_manage_event(event.subdivision_id, event.responsible_profile_id, event.unit_ids)
            and not context.can_review):
        raise HTTPException(status_code=403, detail='Недостаточно прав для подтверждения отчётного документа')
    if type(context.actor_id) is not int or context.actor_id <= 0:
        raise HTTPException(status_code=403, detail='Требуется авторизованный пользователь')
    await repository.load_relations(event)
    if event.review_status == 'accepted' or event.status == STATUS_CANCELLED:
        raise HTTPException(status_code=409, detail='Принятое или отменённое мероприятие не изменяется')
    return event, repository


def _require_reporting_document_scope(document, context):
    # Reusing a retained historical order as reporting evidence is an explicit
    # directorate exception; ordinary department management is insufficient.
    if document.kind == DOC_ORDER and not context.can_review:
        raise HTTPException(status_code=403, detail='Подтверждение исторического распорядительного документа доступно только дирекции')


@router.get('/{document_id}/reporting-evidence')
async def reporting_evidence_preview(event_id: int, document_id: int,
        session: AsyncSession = Depends(get_db_session), context: EventsContext = Depends(require_section_access)) -> dict:
    """Current roster/file fingerprints for an explicit user confirmation."""
    event, repository = await _load_reporting_confirmable(session, event_id, context)
    document = await _load_document(repository, event, document_id)
    _require_reporting_document_scope(document, context)
    from src.services.reporting_evidence_confirmation import preview
    try:
        return preview(event, document)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post('/{document_id}/reporting-evidence')
async def confirm_reporting_evidence(event_id: int, document_id: int, body: ReportingEvidenceBody,
        session: AsyncSession = Depends(get_db_session), files_client=Depends(get_files_client),
        settings: Settings = Depends(get_settings), context: EventsContext = Depends(require_section_access)) -> dict:
    """Confirm a reporting PDF against an already checked actual roster.

    A program/abstract may confirm the reporting stage after manual roster entry.
    Raw AI results, participant rows and the PDF's original kind are preserved.
    """
    event, repository = await _load_reporting_confirmable(session, event_id, context, locked=True)
    document = await _load_document(repository, event, document_id)
    _require_reporting_document_scope(document, context)
    if files_client is None or not document.file_id:
        raise HTTPException(status_code=404, detail='Файл документа недоступен')
    from src.services.reporting_evidence_confirmation import confirm, preview
    try:
        current = preview(event, document)
        if any(current[key] != getattr(body,key) for key in ('expected_event_fingerprint','expected_roster_fingerprint','expected_document_sha256')):
            raise ValueError('Карточка, файл или участники изменились: обновите данные перед подтверждением')
        response = await files_client.open_content(document.file_id)
        try:
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > min(settings.max_upload_bytes, 40 * 1024 * 1024):
                    raise HTTPException(status_code=413, detail='Отчётный PDF превышает допустимый размер: не более 40 МБ')
                chunks.append(chunk)
            content = b''.join(chunks)
        finally:
            await response.aclose()
        from src.services.reporting_evidence_confirmation import auto_evidence_role
        body=body.model_copy(update={'evidence_role':auto_evidence_role(document)})
        was_complete = event.is_complete
        result = confirm(event, document, content=content, actor_id=context.actor_id,
                         actor_name=context.display_name, **body.model_dump())
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail='Не удалось проверить PDF в хранилище') from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.flush()
    event_service.recompute_status(event)
    if result['status'] != 'preserved':
        if settings.cloud_folders_enabled:
            queue_integration(session,event,kind='sync',cleanup_templates=True)
        if not was_complete and event.is_complete and (settings.cloud_folders_enabled or settings.notify_profile_id):
            queue_integration(session,event,kind='ready',actor=context.display_name)
        get_app_logger().action(actor_type='user',actor_id=context.actor_id,actor_name=context.actor_name,
            action='event_document_update',entity_type='event',entity_id=event.id,
            summary='Отчётный документ и фактический список участников подтверждены пользователем',
            details_json={'event_id':event.id,'document_id':document.id,'confirmation_method':'manual_reporting_evidence',
                          'document_sha256':body.expected_document_sha256,'roster_fingerprint':body.expected_roster_fingerprint,
                          'coverage_subdivision_ids':body.coverage_subdivision_ids,'evidence_role':body.evidence_role,
                          'participants':result['participants'],'ai_verified':False})
    await session.flush()
    return {'confirmation':result,'event':detail_payload(event,context)}


@router.get("/{document_id}/content")
async def download_document(
    event_id: int,
    document_id: int,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    context: EventsContext = Depends(require_section_access),
):
    """Отдаёт файл документа тому, кто видит мероприятие.

    Файл лежит в приватном S3, и прямой ссылки на него нет: права проверяются
    здесь, а содержимое пересылается потоком из files-service. Документ из
    облака (загруженный, пока оно было включено) открывается по его ссылке.
    """
    repository = EventRepository(session)
    event = await repository.get(event_id)
    if event is None or not context.can_view_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Мероприятие не найдено"
        )
    document = await repository.document(document_id)
    if document is None or document.event_id != event.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Документ не найден"
        )
    if document.cloud_url:
        return RedirectResponse(document.cloud_url, status_code=status.HTTP_302_FOUND)
    if not document.file_id or files_client is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Файл документа недоступен"
        )

    try:
        upstream = await files_client.open_content(document.file_id)
    except FilesServiceError as exc:
        logger.warning("document %s content is unavailable: %s", document.id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Не удалось получить файл из хранилища",
        ) from exc

    # Длину пересылаем, только если тело не сжато по дороге: aiter_bytes()
    # отдаёт уже распакованные байты, и сжатая длина была бы неправдой.
    length = None
    if not upstream.headers.get("content-encoding"):
        length = upstream.headers.get("content-length")
    return StreamingResponse(
        upstream.aiter_bytes(),
        media_type=document.content_type or "application/octet-stream",
        headers=_download_headers(document.file_name, length),
        background=BackgroundTask(upstream.aclose),
    )


def _download_headers(file_name: str, length: str | None) -> dict[str, str]:
    name = "".join(ch for ch in (file_name or "document") if ch >= " " and ch != "\x7f")
    name = name.replace("/", "_").replace("\\", "_") or "document"
    ascii_name = name.encode("ascii", "ignore").decode("ascii").replace('"', "") or "document"
    headers = {
        # Всегда вложением: документ открывает приложение человека, а не
        # браузер внутри портала, -- так безопаснее для чужих PDF и DOCX.
        "Content-Disposition": (
            f"attachment; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(name, safe='')}"
        ),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if length:
        headers["Content-Length"] = length
    return headers


class RequisitesBody(BaseModel):
    doc_number: str = Field(min_length=1, max_length=64)
    doc_date: date
    doc_title: str | None = Field(default=None,max_length=4096)
    # Нейросеть могла увидеть приказ там, где человек выбрал распоряжение.
    order_type: str | None = None


def _mark_confirmed(document: EventDocument, context: EventsContext) -> None:
    document.confirmed_by_name = context.display_name[:255]
    document.confirmed_at = datetime.now(timezone.utc)


@router.put("/{document_id}/requisites")
async def confirm_requisites(
    event_id: int,
    document_id: int,
    body: RequisitesBody,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    users_client=Depends(get_users_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Номер и дата распоряжения или приказа, проверенные человеком.

    Ручное подтверждение дополняет автоматическую проверку при загрузке.
    Проверенные реквизиты попадают в карточку и отчёты; последующий OCR
    не перезаписывает ранее подтверждённые данные.
    """
    event, repository = await _load_manageable(session, event_id, context)
    document = await _load_document(repository, event, document_id, DOC_ORDER)
    return await _save_requisites(event, repository, document, body, session=session, settings=settings,
                                  context=context, files_client=files_client, users_client=users_client)


async def _save_requisites(event, repository, document, body, *, session, settings, context,
                           files_client, users_client, automatic=False):
    was_complete = event.is_complete

    number = " ".join(body.doc_number.split())
    if not number:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Укажите номер"
        )
    if body.order_type is not None:
        if body.order_type not in ORDER_TYPES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Неизвестный вид распорядительного документа",
            )
        document.order_type = body.order_type

    document.doc_number = number[:64]
    document.doc_date = body.doc_date
    if body.doc_title is not None:
        document.doc_title = body.doc_title.strip()
    document.requisites_confirmed = True
    _mark_confirmed(document, context)
    value = memo_metadata(document)
    value["_confirmation_method"] = "automatic" if automatic else "manual"
    if not automatic:
        value["auto_apply"] = {"status": "preserved", "reasons": ["Данные проверены и сохранены пользователем"]}
    document.recognition_json = json.dumps(value, ensure_ascii=False)
    await session.flush()
    await repository.load_relations(event)
    event_service.recompute_status(event)
    if settings.cloud_folders_enabled:
        queue_integration(session, event, kind='sync', update_memo=True, cleanup_templates=True)
    if not was_complete and event.is_complete and (settings.cloud_folders_enabled or settings.notify_profile_id):
        queue_integration(session,event,kind='ready',actor=context.display_name)
    await session.flush()

    title = ORDER_TYPE_TITLES.get(document.order_type, DOC_TITLES[DOC_ORDER])
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="event_document_update",
        entity_type="event",
        entity_id=event.id,
        summary=f"{title} № {document.doc_number} от {body.doc_date.strftime('%d.%m.%Y')}",
        details_json={
            "event_id": event.id,
            "document_id": document.id,
            "confirmation_method": "automatic" if automatic else "manual",
            "doc_number": document.doc_number,
            "doc_date": body.doc_date.isoformat(),
            "order_type": document.order_type,
        },
    )
    from src.services.automatic_document_application import apply_pending_memos
    await apply_pending_memos(event, session=session, repository=repository, settings=settings, context=context,
                              files_client=files_client, users_client=users_client)
    from src.services.documentary_recognition_jobs import queue_documentary_recognition,KEY as AI_KEY
    for pending in event.documents:
        state=memo_metadata(pending).get(AI_KEY)or{}
        if pending.confirmed_at is None and state.get('complete_verified')is True and state.get('status')=='needs_review':
            queue_documentary_recognition(session,event,pending,actor=context.display_name)
    return detail_payload(event, context)


class MemoParticipantRow(BaseModel):
    full_name: str = Field(min_length=1, max_length=512)
    group_title: str = Field(default="", max_length=255)
    profile_id: int | None = None
    study_group_id: int | None = None
    match_status: str = Field(default="", max_length=16)
    memo_subdivision_id: int | None = Field(default=None, gt=0)
    memo_department: str = Field(default="", max_length=512)


class MemoParticipantsBody(BaseModel):
    rows: list[MemoParticipantRow] = Field(max_length=2000)
    subdivision_ids: list[int] = Field(default_factory=list, max_length=100)
    # Дата проведения из записки, проверенная человеком. Применяется, только
    # если мероприятие ещё не отмечено проведённым: записка приходит по
    # факту, и ставить «провести» отдельно незачем.
    held_on: date | None = None


@router.post("/{document_id}/participants")
async def confirm_memo_participants(
    event_id: int,
    document_id: int,
    body: MemoParticipantsBody,
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Список участников из служебной записки, проверенный человеком.

    Обновляет только вклад этой записки, сохраняя остальные СЗ и ручные строки.
    Строки, для которых в окне выбран профиль, не пересопоставляются;
    остальные (в том числе поправленные руками) — заново через users-service.
    Дальше список правится в карточке по одному человеку.

    Если мероприятие ещё не проведено, а в записке есть дата проведения, оно
    отмечается проведённым этой датой — так же, как «провести» в карточке.
    Уже проставленную дату записка не переписывает.
    """
    event, repository = await _load_manageable(session, event_id, context)
    document = await _load_document(repository, event, document_id, DOC_MEMO)
    return await _save_memo_participants(event, repository, document, body, session=session, users_client=users_client,
                                         files_client=files_client, settings=settings, context=context)


async def _save_memo_participants(event, repository, document, body, *, session, users_client,
                                 files_client, settings, context, automatic=False,prepared_participants=None,prepared_source_rows=None,duplicate_source_proof=None):
    if automatic and event.review_status == 'accepted':
        raise HTTPException(status_code=409, detail='Принятый фактический состав не изменяется автоматически')
    was_complete = event.is_complete
    required_units = set(event.unit_ids)
    covered_units = set(body.subdivision_ids)
    if not covered_units and len(required_units) == 1:
        covered_units = required_units
    if (len(required_units) > 1 and not covered_units) or not covered_units <= required_units:
        raise HTTPException(status_code=422, detail="Выберите кафедры, чьи служебные записки находятся в этом PDF")

    held_now = (
        body.held_on is not None
        and event.held_on is None
        and event.status != STATUS_CANCELLED
    )
    if held_now:
        event_service.mark_held(event, body.held_on)
        await session.flush()
        await ensure_event_folder(
            event, files_client, enabled=settings.cloud_folders_enabled
        )

    rows = [
        ParticipantRow(
            row_number=index,
            full_name=" ".join(row.full_name.split()),
            group_title=" ".join(row.group_title.split()),
            profile_id=row.profile_id,
            study_group_id=row.study_group_id,
            match_status=row.match_status,
        )
        for index, row in enumerate(
            (row for row in body.rows if row.full_name.strip()), start=1
        )
    ]
    if prepared_participants is None:
        from src.services.excel_selection import match_event_time_rows
        historical=await match_event_time_rows(event,users_client,rows)
        if historical is None:
            matches, _ = await match_rows(users_client, [r for r in rows if r.profile_id is None])
        else:matches,_=historical
        participants, duplicates = build_participants(rows, matches, source=SOURCE_MEMO)
    else:
        # Internal full-document AI path already matched exact canonical rows;
        # unmatched snapshots must not undergo a second permissive fuzzy match.
        matches=[];participants=prepared_participants;duplicates=max(0,len(rows)-len(participants))

    # Preserve raw per-host occurrences BEFORE canonical attendance dedup.
    matched_by_row = {int(item.get("row_number") or 0): item for item in matches}
    original_by_row = {index: row for index, row in enumerate((row for row in body.rows if row.full_name.strip()), 1)}
    confirmed_rows = []
    source_rows = []
    for row in rows:
        original = original_by_row[row.row_number]
        host = original.memo_subdivision_id
        if host is None and original.memo_department:
            from src.services.automatic_document_application import _department_ids
            ids, error = _department_ids(event, [original.memo_department])
            if not error and len(ids) == 1 and ids[0] in covered_units:
                host = ids[0]
            else:
                raise HTTPException(status_code=422, detail="Кафедра автора строки не входит в кафедры этой СЗ")
        if host is None and len(covered_units) == 1:
            host = next(iter(covered_units))
        if host is not None and host not in covered_units:
            raise HTTPException(status_code=422, detail="Кафедра строки не входит в кафедры этой СЗ")
        match = matched_by_row.get(row.row_number, {}) if row.profile_id is None else {}
        pid = row.profile_id if row.profile_id is not None else match.get("profile_id")
        group_id = row.study_group_id if row.profile_id is not None else match.get("study_group_id")
        name = str(match.get("full_name") or row.full_name)
        group = str(match.get("study_group_title") or row.group_title)
        source_rows.append({"profile_id": pid, "full_name": name, "study_group_id": group_id,
                            "study_group_title": group, "memo_subdivision_id": host})
        confirmed_rows.append({"row_number": row.row_number, "full_name": name, "source_name": row.full_name,
            "group_title": group, "source_group": row.group_title, "profile_id": pid, "study_group_id": group_id,
            "memo_subdivision_id": host, "match_status": row.match_status or ("manual" if row.profile_id is not None else str(match.get("match_status") or "not_found")),
            "candidates": list(match.get("candidates") or [])})
    if prepared_source_rows is not None:source_rows=prepared_source_rows
    from src.services.duplicate_source_roster import memo_proof, DuplicateSourceIdentityConflict
    proof = duplicate_source_proof or memo_proof(event, document, participants, covered_units)
    try:
        await apply_memo_participants(session, event, document, participants, duplicate_source_proof=proof, allow_accepted_manual=not automatic)
    except DuplicateSourceIdentityConflict as exc:
        if automatic:
            raise
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    value = memo_metadata(document)
    value["participants"] = confirmed_rows
    if body.held_on is not None:
        value["held_on"] = body.held_on.isoformat()
    value["_memo_subdivision_ids"] = sorted(covered_units)
    document.recognition_json = json.dumps(value, ensure_ascii=False)
    from src.services.accompanying_staff import apply_recognized_companions
    await apply_recognized_companions(event, document, users_client)
    value = memo_metadata(document)
    value["_confirmation_method"] = "automatic" if automatic else "manual"
    # Bind this confirmation to the immutable uploaded scan without changing
    # any raw recognition fields; later reporting coverage rejects stale bytes.
    source_digest = value.get('_source_sha256')
    if isinstance(source_digest, str) and len(source_digest) == 64:
        value['_memo_confirmed_source_sha256'] = source_digest
    if not automatic:
        value["auto_apply"] = {"status": "preserved", "reasons": ["Данные проверены и сохранены пользователем"]}
    document.recognition_json = json.dumps(value, ensure_ascii=False)
    _mark_confirmed(document, context)
    from src.services.student_selection import compare_signed_selection
    selection_version = compare_signed_selection(event, document, source_rows, covered_units)
    await session.flush()
    await repository.load_relations(event)
    event_service.recompute_status(event)
    if selection_version is not None:
        queue_integration(session, event, kind="sync", cleanup_templates=True,
                          update_selection=True, selection_version=selection_version)
    elif settings.cloud_folders_enabled:
        queue_integration(session, event, kind="sync", cleanup_templates=True)
    if not was_complete and event.is_complete and (settings.cloud_folders_enabled or settings.notify_profile_id):
        queue_integration(session,event,kind='ready',actor=context.display_name)
    await session.flush()

    resolved = sum(1 for p in participants if p.is_resolved)
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="event_participants_import",
        entity_type="event",
        entity_id=event.id,
        summary=(
            f"Участники из служебной записки: {len(participants)} строк, "
            f"{resolved} сопоставлено"
        ),
        details_json={
            "event_id": event.id,
            "document_id": document.id,
            "confirmation_method": "automatic" if automatic else "manual",
            "rows": len(participants),
            "resolved": resolved,
            "duplicates_dropped": duplicates,
        },
    )
    if held_now:
        get_app_logger().action(
            actor_type="user",
            actor_id=context.actor_id,
            actor_name=context.actor_name,
            action="event_hold",
            entity_type="event",
            entity_id=event.id,
            summary=(
                f"Мероприятие «{event.title}» проведено "
                f"{body.held_on.isoformat()} (по служебной записке)"
            ),
            details_json={
                "event_id": event.id,
                "title": event.title,
                "subdivision_id": event.subdivision_id,
                "status": event.status,
                "review_status": event.review_status,
                "source": "memo",
            },
        )
    if prepared_participants is not None:
        return {"participants": len(participants), "resolved": resolved}
    return detail_payload(event, context)


@router.delete("/{document_id}")
async def delete_document(
    event_id: int,
    document_id: int,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Снимает ошибочно загруженный документ.

    Запись убирается всегда, даже если хранилище не ответило: иначе в карточке
    остался бы документ, который невозможно снять.
    """
    event, repository = await _load_manageable(session, event_id, context)
    document = await _load_document(repository, event, document_id)

    file_id = document.file_id
    kind = document.kind
    file_name = document.file_name
    if kind == DOC_MEMO:
        from src.services.accompanying_staff import remove_companion_contribution
        remove_companion_contribution(event, document)
    from src.services.documentary_evidence_application import documentary_ownership
    if kind == DOC_MEMO or documentary_ownership(document) is not None:
        await apply_memo_participants(session, event, document, [], removing=True)
    await session.delete(document)
    await session.flush()

    if file_id and files_client is not None:
        await files_client.delete(file_id)

    await repository.load_relations(event)
    event_service.recompute_status(event)
    if kind == DOC_MEMO:
        from src.services.student_selection import refresh_signed_selection
        selection_version = refresh_signed_selection(event, event.unit_ids)
        if selection_version is not None:
            queue_integration(session, event, kind="sync", update_selection=True, selection_version=selection_version)
    if kind == DOC_ORDER and settings.cloud_folders_enabled:
        queue_integration(session, event, kind='sync', update_memo=True)
    if kind == DOC_ORDER_DRAFT:
        metadata = json.loads(event.templates_json or '{}')
        draft = metadata.get('directive') or {}
        if draft.get('submitted_document_id') == document_id:
            for key in ('submitted_document_id', 'submitted_at', 'submitted_by', 'submitted_sha256'):
                draft.pop(key, None)
            event.templates_json = json.dumps(metadata, ensure_ascii=False)
    await session.flush()

    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="event_document_delete",
        entity_type="event",
        entity_id=event.id,
        summary=f"{DOC_TITLES.get(kind, kind)}: {file_name}",
        details_json={"event_id": event.id, "kind": kind, "file_id": file_id},
    )
    return detail_payload(event, context)
