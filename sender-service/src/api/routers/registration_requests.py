"""Разбор заявок на регистрацию в админ-панели.

Заявку подаёт бот, когда поиск по ФИО промахнулся: студента (чаще всего магистра) не
успели завести в users-service. Здесь администратор её читает и закрывает — заводит
профиль, привязывает человека к уже существующему или отклоняет.

Право на решение глобальное, а не областное: одобрение создаёт профиль и выдаёт роль
«Студент», то есть заводит человека в системе, а у самой заявки нет ни подразделения,
ни группы, по которым её можно было бы отнести к чьей-то зоне ответственности.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.api.authorization import (
    REGISTRATION_REQUEST_DECIDE_CODES,
    REGISTRATION_REQUEST_VIEW_CODES,
)
from src.api.dependencies import (
    get_actor_id,
    get_actor_name,
    get_registration_request_service,
    require_permissions,
)
from src.db.models import (
    REGISTRATION_REQUEST_STATUSES,
    RegistrationRequest,
    dialog_key_for_messenger,
)
from src.services.registration_request_service import (
    RegistrationRequestService,
    RequestAlreadyDecided,
    RequestRefused,
)
from src.services.users_client import UsersServiceError

router = APIRouter(prefix="/registration-requests", tags=["registration-requests"])

require_view = require_permissions(*sorted(REGISTRATION_REQUEST_VIEW_CODES))
require_decide = require_permissions(*sorted(REGISTRATION_REQUEST_DECIDE_CODES))


class ApproveIn(BaseModel):
    """Правки администратора. Пустое поле означает «взять из заявки»."""

    # Заполнено -- привязать к уже существующему профилю вместо создания нового.
    profile_id: int | None = Field(default=None, gt=0)
    surname: str = Field(default="", max_length=255)
    first_name: str = Field(default="", max_length=255)
    patronymic: str = Field(default="", max_length=255)
    study_group_id: int | None = Field(default=None, gt=0)
    funding_type: str = Field(default="", max_length=16)
    personal_number: str = Field(default="", max_length=32)


class RejectIn(BaseModel):
    # Причина уходит человеку в мессенджер, поэтому длину ограничиваем: это
    # сообщение, а не служебная заметка.
    reason: str = Field(default="", max_length=500)


def _serialize(request: RegistrationRequest) -> dict:
    return {
        "id": request.id,
        "channel": request.channel,
        # Строкой: BIGINT больше 2^53 округляется в JS Number, и идентификатор
        # мессенджера в интерфейсе превратился бы в чужой.
        "messenger_user_id": str(request.messenger_user_id),
        "messenger_name": request.messenger_name,
        "claimed_full_name": request.claimed_full_name,
        "surname": request.surname,
        "first_name": request.first_name,
        "patronymic": request.patronymic,
        "group_query": request.group_query,
        "study_group_id": request.study_group_id,
        "study_group_title": request.study_group_title,
        "status": request.status,
        "resolution": request.resolution,
        "profile_id": request.profile_id,
        "approved_full_name": request.approved_full_name,
        "approved_study_group_id": request.approved_study_group_id,
        "approved_study_group_title": request.approved_study_group_title,
        "reject_reason": request.reject_reason,
        "decided_by_id": request.decided_by_id,
        "decided_by_name": request.decided_by_name,
        "decided_at": request.decided_at.isoformat() if request.decided_at else None,
        "notified_at": (
            request.notified_at.isoformat() if request.notified_at else None
        ),
        "notify_error": request.notify_error,
        "created_at": request.created_at.isoformat() if request.created_at else None,
    }


@router.get("", dependencies=[Depends(require_view)])
async def list_requests(
    request_status: str | None = Query(default=None, alias="status"),
    search: str | None = None,
    channel: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict:
    if request_status is not None and request_status not in REGISTRATION_REQUEST_STATUSES:
        raise HTTPException(status_code=400, detail="Неизвестный статус заявки")
    items = await service.repo.list(
        status=request_status,
        search=search,
        channel=channel,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [_serialize(item) for item in items],
        "total": await service.repo.count(
            status=request_status, search=search, channel=channel
        ),
        # Счётчик всегда по всем заявкам, а не по текущему фильтру: он отвечает на
        # вопрос «сколько ещё разбирать», а не «сколько видно на экране».
        "pending_count": await service.repo.pending_count(),
    }


@router.get("/{request_id}", dependencies=[Depends(require_view)])
async def get_request(
    request_id: int,
    service: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict:
    found = await service.repo.get(request_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    dialog = await service.dialogs.get_by_key(
        dialog_key_for_messenger(found.channel, found.messenger_user_id)
    )
    # Переписка -- главный контекст решения: по ней видно, что человек писал до
    # заявки и как он подписан в мессенджере.
    return {**_serialize(found), "dialog_id": getattr(dialog, "id", None)}


def _decision_errors(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail="Заявка не найдена")
    if isinstance(exc, RequestAlreadyDecided):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, RequestRefused):
        return HTTPException(status_code=409, detail=str(exc))
    # users-service недоступен: заявка осталась ожидающей, повтор безопасен.
    return HTTPException(
        status_code=502,
        detail="Сервис профилей недоступен — заявка осталась в ожидании",
    )


@router.post("/{request_id}/approve", dependencies=[Depends(require_decide)])
async def approve_request(
    request_id: int,
    body: ApproveIn,
    service: RegistrationRequestService = Depends(get_registration_request_service),
    actor_id: int | None = Depends(get_actor_id),
    actor_name: str = Depends(get_actor_name),
) -> dict:
    found = await service.repo.get(request_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    group_id = (
        body.study_group_id if body.study_group_id is not None else found.study_group_id
    )
    if body.profile_id is None and group_id is None:
        # Студент без группы не попадёт ни в рассылку по курсу, ни в область
        # куратора, а опрос не покажет ему ссылку на чат группы.
        raise HTTPException(
            status_code=400,
            detail="Укажите учебную группу — без неё профиль студента бесполезен",
        )
    try:
        request, notified = await service.approve(
            request_id,
            actor_id=actor_id,
            actor_name=actor_name,
            profile_id=body.profile_id,
            surname=body.surname,
            first_name=body.first_name,
            patronymic=body.patronymic,
            study_group_id=body.study_group_id,
            funding_type=body.funding_type,
            personal_number=body.personal_number,
        )
    except (LookupError, RequestAlreadyDecided, RequestRefused) as exc:
        raise _decision_errors(exc) from exc
    except UsersServiceError as exc:
        raise _decision_errors(exc) from exc
    return {**_serialize(request), "notified": notified}


@router.post("/{request_id}/reject", dependencies=[Depends(require_decide)])
async def reject_request(
    request_id: int,
    body: RejectIn,
    service: RegistrationRequestService = Depends(get_registration_request_service),
    actor_id: int | None = Depends(get_actor_id),
    actor_name: str = Depends(get_actor_name),
) -> dict:
    try:
        request, notified = await service.reject(
            request_id,
            actor_id=actor_id,
            actor_name=actor_name,
            reason=body.reason,
        )
    except (LookupError, RequestAlreadyDecided) as exc:
        raise _decision_errors(exc) from exc
    return {**_serialize(request), "notified": notified}


@router.post(
    "/{request_id}/notify",
    dependencies=[Depends(require_decide)],
    status_code=status.HTTP_200_OK,
)
async def notify_request(
    request_id: int,
    service: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict:
    """Повторяет уведомление о решении, которое не дошло до человека."""
    try:
        request, notified = await service.notify(request_id)
    except (LookupError, RequestAlreadyDecided) as exc:
        raise _decision_errors(exc) from exc
    return {**_serialize(request), "notified": notified}
