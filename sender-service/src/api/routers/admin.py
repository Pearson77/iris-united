from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.api.authorization import (
    PERM_CHATS_MANAGE_GLOBAL,
    PERM_CHATS_MANAGE_UNIT,
    PERM_CHATS_VIEW_CURATED,
    PERM_CHATS_VIEW_GLOBAL,
    PERM_CHATS_VIEW_UNIT,
    PERM_PROFILES_UPDATE_GLOBAL,
    PERM_PROFILES_UPDATE_UNIT,
    SenderContext,
)
from src.api.dependencies import (
    get_actor_name,
    get_admin_maintenance_service,
    get_chat_service,
    get_sender_context,
    require_permissions,
)
from src.infrastructure.cache import cache
from src.services.admin_maintenance_service import AdminMaintenanceService
from src.services.chat_service import ChatError, ChatService
from src.services.max_client import MaxApiError

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[
        Depends(
            require_permissions(PERM_PROFILES_UPDATE_UNIT, PERM_PROFILES_UPDATE_GLOBAL)
        )
    ],
)

# Управление чатами отделено от управления рассылками и имеет собственные права.
chats_router = APIRouter(prefix="/admin", tags=["chats"])
require_chats_view = require_permissions(
    PERM_CHATS_VIEW_CURATED,
    PERM_CHATS_VIEW_UNIT,
    PERM_CHATS_VIEW_GLOBAL,
    PERM_CHATS_MANAGE_UNIT,
    PERM_CHATS_MANAGE_GLOBAL,
)
# Выгрузка списка чатов — от руководства кафедры и выше: куратор видит свои
# несколько бесед на экране, файл ему не нужен, а выгрузка кафедры целиком — да.
require_chats_export = require_permissions(
    PERM_CHATS_VIEW_UNIT,
    PERM_CHATS_VIEW_GLOBAL,
    PERM_CHATS_MANAGE_UNIT,
    PERM_CHATS_MANAGE_GLOBAL,
)
require_chats_manage = require_permissions(
    PERM_CHATS_MANAGE_UNIT, PERM_CHATS_MANAGE_GLOBAL
)


class EmployeeCreate(BaseModel):
    full_name: str = Field(min_length=1)
    max_user_id: int = Field(gt=0)
    surname: str = ""
    first_name: str = ""
    patronymic: str = ""
    role_ids: list[int] = Field(default_factory=list)


class EmployeeUpdate(BaseModel):
    full_name: str | None = None
    max_user_id: int | None = Field(default=None, gt=0)
    surname: str | None = None
    first_name: str | None = None
    patronymic: str | None = None
    role_ids: list[int] | None = None


class RoleUpdate(BaseModel):
    name: str | None = None


class ConversationCreate(BaseModel):
    name: str
    max_chat_id: str
    study_group_id: int | None = None


class ConversationUpdate(BaseModel):
    name: str | None = None
    max_chat_id: str | None = None


class StudyGroupBinding(BaseModel):
    # `None` -- снять привязку. Отсутствие поля запрещено: у привязки нет
    # «оставить как есть», иначе пустой запрос молча ничего бы не делал.
    study_group_id: int | None


@router.post("/employees")
async def create_employee(
    body: EmployeeCreate,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
    actor_name: str = Depends(get_actor_name),
):
    return await service.create_employee(
        actor_name=actor_name,
        full_name=body.full_name,
        max_user_id=body.max_user_id,
        surname=body.surname,
        first_name=body.first_name,
        patronymic=body.patronymic,
        role_ids=body.role_ids,
    )


@cache(namespace="employees", expire=60)
@router.get("/employees")
async def list_employees(
    role_id: int | None = Query(default=None, ge=1),
    search: str = Query("", max_length=200),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
):
    return await service.list_employees(
        role_id=role_id, search=search, limit=limit, offset=offset
    )


@cache(namespace="employees", expire=60)
@router.get("/employees/{employee_id}")
async def get_employee(
    employee_id: int,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
):
    employee = await service.get_employee(employee_id)
    if not employee:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    return employee


@router.put("/employees/{employee_id}")
async def update_employee(
    employee_id: int,
    body: EmployeeUpdate,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
    actor_name: str = Depends(get_actor_name),
):
    updated = await service.update_employee(
        employee_id,
        actor_name=actor_name,
        full_name=body.full_name,
        surname=body.surname,
        first_name=body.first_name,
        patronymic=body.patronymic,
        max_user_id=body.max_user_id,
        role_ids=body.role_ids,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    return {"status": "updated"}


@router.delete("/employees/{employee_id}")
async def delete_employee(
    employee_id: int,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
    actor_name: str = Depends(get_actor_name),
):
    deleted = await service.delete_employee(employee_id, actor_name=actor_name)
    if not deleted:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    return {"status": "deleted"}


@cache(namespace="roles", expire=300)
@router.get("/roles")
async def list_roles(
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
):
    return await service.list_roles()


@router.post("/roles")
async def create_role(
    name: str,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
    actor_name: str = Depends(get_actor_name),
):
    result = await service.create_role(name, actor_name=actor_name)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.put("/roles/{role_id}")
async def update_role(
    role_id: int,
    body: RoleUpdate,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
    actor_name: str = Depends(get_actor_name),
):
    if body.name is None:
        raise HTTPException(status_code=400, detail="Укажите название")
    updated = await service.update_role(role_id, name=body.name, actor_name=actor_name)
    if not updated:
        raise HTTPException(status_code=404, detail="Роль не найдена")
    return {"status": "updated"}


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: int,
    service: AdminMaintenanceService = Depends(get_admin_maintenance_service),
    actor_name: str = Depends(get_actor_name),
):
    deleted = await service.delete_role(role_id, actor_name=actor_name)
    if not deleted:
        raise HTTPException(status_code=404, detail="Роль не найдена")
    return {"status": "deleted"}


# Кэш здесь снят намеренно: выдача больше не одинакова для всех — у куратора
# это его группы, у заведующего — его кафедра, и общий ключ отдавал бы одному
# пользователю область другого.
@chats_router.get("/conversations", dependencies=[Depends(require_chats_view)])
async def list_conversations(
    service: ChatService = Depends(get_chat_service),
    context: SenderContext = Depends(get_sender_context),
):
    return await service.list_chats(context)


@chats_router.post(
    "/conversations/export", dependencies=[Depends(require_chats_export)]
)
async def export_conversations(
    service: ChatService = Depends(get_chat_service),
    context: SenderContext = Depends(get_sender_context),
):
    """Видимые пользователю беседы одним файлом: название, группа, направление,
    подразделение, число участников."""
    return await service.export_chats(context)


@chats_router.post("/conversations", dependencies=[Depends(require_chats_manage)])
async def create_conversation(
    body: ConversationCreate,
    service: ChatService = Depends(get_chat_service),
    actor_name: str = Depends(get_actor_name),
):
    try:
        return await service.create_chat(
            body.name,
            body.max_chat_id,
            actor_name=actor_name,
            study_group_id=body.study_group_id,
        )
    except ChatError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@chats_router.put(
    "/conversations/{conversation_id}", dependencies=[Depends(require_chats_manage)]
)
async def update_conversation(
    conversation_id: int,
    body: ConversationUpdate,
    service: ChatService = Depends(get_chat_service),
    actor_name: str = Depends(get_actor_name),
):
    try:
        updated = await service.update_chat(
            conversation_id,
            actor_name=actor_name,
            name=body.name,
            max_chat_id=body.max_chat_id,
        )
    except ChatError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return {"status": "updated"}


@chats_router.delete(
    "/conversations/{conversation_id}", dependencies=[Depends(require_chats_manage)]
)
async def delete_conversation(
    conversation_id: int,
    service: ChatService = Depends(get_chat_service),
    actor_name: str = Depends(get_actor_name),
):
    deleted = await service.delete_chat(conversation_id, actor_name=actor_name)
    if not deleted:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return {"status": "deleted"}


@chats_router.post(
    "/conversations/{conversation_id}/refresh",
    dependencies=[Depends(require_chats_manage)],
)
async def refresh_conversation(
    conversation_id: int, service: ChatService = Depends(get_chat_service)
):
    """Сверяет одну беседу с MAX прямо сейчас.

    Недоступный мессенджер не отказ: запись вернётся с `sync_status=error` и
    текстом ошибки — человеку важнее увидеть, что не так, чем получить 502.
    """
    chat = await service.refresh(conversation_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return chat


@chats_router.post(
    "/conversations/sync", dependencies=[Depends(require_chats_manage)]
)
async def sync_conversations(service: ChatService = Depends(get_chat_service)):
    """Полная сверка со списком бесед бота, включая автообнаружение новых."""
    try:
        return await service.sync_all()
    except MaxApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@chats_router.put(
    "/conversations/{conversation_id}/study-group",
    dependencies=[Depends(require_chats_manage)],
)
async def bind_conversation_study_group(
    conversation_id: int,
    body: StudyGroupBinding,
    service: ChatService = Depends(get_chat_service),
    actor_name: str = Depends(get_actor_name),
):
    try:
        chat = await service.bind_study_group(
            conversation_id, body.study_group_id, actor_name=actor_name
        )
    except ChatError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if chat is None:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return chat
