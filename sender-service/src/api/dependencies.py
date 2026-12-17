from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator, Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.authorization import (
    BROADCAST_SECTION_CODES,
    DIALOG_SECTION_CODES,
    PERM_BOTS_MANAGE_GLOBAL,
    PERM_SYSTEM_ADMIN,
    PROFILE_LINK_CODES,
    SCOPE_CURATED,
    SCOPE_GLOBAL,
    SCOPE_NONE,
    SCOPE_UNIT,
    SenderContext,
    actor_id_from_request,
    permissions_from_request,
)
from src.config import Settings, get_settings
from src.repositories.broadcast_recurrence_repository import (
    BroadcastRecurrenceRepository,
)
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.dialog_repository import DialogRepository
from src.repositories.employee_repository import EmployeeRepository
from src.repositories.entrant_repository import EntrantRepository
from src.repositories.storage import Storage
from src.services.admin_maintenance_service import AdminMaintenanceService
from src.services.broadcast_attachments import BroadcastAttachmentService
from src.services.broadcast_scheduler import BroadcastScheduler
from src.services.broadcast_service import BroadcastService
from src.services.callback_handler import CallbackHandler
from src.services.channels import CHANNEL_MAX, ChannelRegistry
from src.services.chat_service import ChatService
from src.services.dialog_service import DialogService
from src.services.entrant_service import EntrantService
from src.services.login_bot_service import LoginBotService
from src.services.proactive_client import ProactiveClient
from src.services.recurrence_service import RecurrenceService
from src.services.registration_request_service import RegistrationRequestService
from src.services.report_bot_service import ReportBotService


def get_storage(
    request: Request, settings: Settings = Depends(get_settings)
) -> Storage:
    storage = getattr(request.app.state, "storage", None)
    if storage is None or storage.database_url != settings.database_url:
        if storage is not None:
            request.app.state.storage = None
        storage = Storage(settings)
        request.app.state.storage = storage
    return storage


def get_actor_name(request: Request) -> str:
    return request.headers.get("x-user-name") or "unknown"


def get_actor_id(request: Request) -> int | None:
    raw = request.headers.get("x-user-id")
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if 0 < value <= 2**31 - 1 else None


def _permissions_from_request(request: Request) -> set[str]:
    return permissions_from_request(request)


async def get_sender_context(request: Request) -> SenderContext:
    actor_id=actor_id_from_request(request)
    context=SenderContext(actor_id=actor_id)
    users_client=getattr(request.app.state,'users_client',None)
    if actor_id is None or users_client is None:return context
    payload=await users_client.get_authorization_context(actor_id)
    if (not isinstance(payload,dict)or payload.get('profile_id')!=actor_id
            or payload.get('found')is not True or payload.get('is_active')is not True):return context
    granted=payload.get('permissions')
    if isinstance(granted,list):context.permissions={p for p in granted if isinstance(p,str)and p}
    def ids(value):return {v for v in value if type(v)is int and v>0}if isinstance(value,list)else set()
    context.subdivision_ids=ids(payload.get('subdivision_ids'))
    context.curated_group_ids=ids(payload.get('curated_group_ids'))
    context.dialog_student_only=(payload.get('dialog_student_only')is not False if context.dialog_view_scope==SCOPE_UNIT else payload.get('dialog_student_only')is True)
    context.dialog_subdivision_ids=ids(payload.get('dialog_subdivision_ids',payload.get('managed_subdivision_ids')))
    return context


async def require_admin(request: Request) -> None:
    if not (permissions_from_request(request) & BROADCAST_SECTION_CODES):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Требуется авторизация"
        )


async def require_dialogs_access(context: SenderContext = Depends(get_sender_context)) -> None:
    """Пускает в раздел переписки только с правами dialogs.*."""
    permissions = context.permissions
    if not permissions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Требуется авторизация"
        )
    if not (permissions & DIALOG_SECTION_CODES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел переписки вам недоступен",
        )


async def require_profile_link_access(request: Request) -> None:
    """Пускает к ссылке на профиль в MAX куратора-преподавателя и выше."""
    permissions = permissions_from_request(request)
    if not permissions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Требуется авторизация"
        )
    if not (permissions & PROFILE_LINK_CODES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ссылка на профиль в MAX вам недоступна",
        )


def require_permissions(*required: str) -> Callable[[Request], None]:

    async def dependency(request: Request) -> None:
        permissions = permissions_from_request(request)
        if not permissions:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Требуется авторизация"
            )
        if PERM_SYSTEM_ADMIN not in permissions and not permissions.intersection(
            required
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
            )

    return dependency


_TARGET_MIN_CREATE_SCOPE: dict[str, str] = {
    "person": SCOPE_CURATED,
    "study_group": SCOPE_CURATED,
    "user": SCOPE_CURATED,
    # A whole кафедра / направление / курс / роль / чат: unit and above.
    "department": SCOPE_UNIT,
    "direction": SCOPE_UNIT,
    "course": SCOPE_UNIT,
    "role": SCOPE_UNIT,
    # Абитуриенты стенда приёмной комиссии -- не институт целиком, но и не
    # чья-то кафедра: их рассылает приёмная кампания с правом уровня подразделения.
    "all_entrants": SCOPE_UNIT,
    # Чат курируемой группы — законный адресат куратора: сообщение в беседу
    # заменяет ему личные сообщения студентам. Какие именно беседы ему доступны,
    # решает область `chats.*`, а не этот порог (см.
    # `_require_conversation_targets_in_scope`).
    "conversation": SCOPE_CURATED,
    "all_students": SCOPE_GLOBAL,
    "all_employees": SCOPE_GLOBAL,
    "all": SCOPE_GLOBAL,
}

_CREATE_SCOPE_RANK = {SCOPE_NONE: 0, SCOPE_CURATED: 1, SCOPE_UNIT: 2, SCOPE_GLOBAL: 3}


def require_broadcast_scope(request: Request, target_type: str) -> None:
    needed = _TARGET_MIN_CREATE_SCOPE.get(target_type)
    if needed is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Неизвестный тип аудитории рассылки",
        )
    context = SenderContext(
        actor_id=actor_id_from_request(request),
        permissions=permissions_from_request(request),
    )
    if context.is_system_admin:
        return
    if _CREATE_SCOPE_RANK[context.create_scope] < _CREATE_SCOPE_RANK[needed]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Такая аудитория рассылки вам недоступна",
        )


def has_all_broadcasts_scope(request: Request) -> bool:
    context = SenderContext(
        actor_id=actor_id_from_request(request),
        permissions=permissions_from_request(request),
    )
    return context.view_scope in (SCOPE_UNIT, SCOPE_GLOBAL)


def require_all_broadcasts_scope(request: Request) -> None:
    if not has_all_broadcasts_scope(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Просмотр чужих рассылок доступен только с правами по подразделению или институту",
        )


async def require_superuser(request: Request) -> None:
    permissions = permissions_from_request(request)
    if not (permissions & {PERM_BOTS_MANAGE_GLOBAL, PERM_SYSTEM_ADMIN}):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Действие доступно только администратору",
        )




def require_internal_token(
    request: Request, settings: Settings = Depends(get_settings)
) -> None:
    if not settings.internal_service_token.strip():
        if settings.app_env.strip().lower() in {"prod", "production"}:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Служебная аутентификация не настроена",
            )
        return
    if not secrets.compare_digest(
        request.headers.get("x-internal-token", ""), settings.internal_service_token
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Неверный служебный токен"
        )


async def get_admin_maintenance_service(
    storage: Storage = Depends(get_storage),
) -> AsyncGenerator[AdminMaintenanceService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield AdminMaintenanceService(db)
    finally:
        await db.close()


async def get_chat_service(
    request: Request,
    storage: Storage = Depends(get_storage),
) -> AsyncGenerator[ChatService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield ChatService(
            db,
            max_client=request.app.state.max_client,
            users_client=request.app.state.users_client,
        )
    finally:
        await db.close()


async def get_broadcast_service(
    request: Request,
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> AsyncGenerator[BroadcastService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield BroadcastService(
            BroadcastRepository(db),
            EmployeeRepository(db),
            request.app.state.max_client,
            request.app.state.files_client,
            scheduler=BroadcastScheduler(settings),
            users_client=request.app.state.users_client,
            channels=get_channels(request),
        )
    finally:
        await db.close()


async def get_dialog_service(
    request: Request,
    storage: Storage = Depends(get_storage),
) -> AsyncGenerator[DialogService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield build_dialog_service(request, db)
    finally:
        await db.close()


def build_dialog_service(request: Request, db: AsyncSession) -> DialogService:
    """Собирает службу переписки на уже открытой сессии."""
    max_client = request.app.state.max_client
    return DialogService(
        DialogRepository(db),
        users_client=request.app.state.users_client,
        channels=get_channels(request),
        events=getattr(request.app.state, "dialog_events", None),
        attachments=BroadcastAttachmentService(
            max_client, getattr(request.app.state, "files_client", None)
        ),
    )


async def get_report_bot_service(
    request: Request,
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> AsyncGenerator[ReportBotService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        broadcast_service = BroadcastService(
            BroadcastRepository(db),
            EmployeeRepository(db),
            request.app.state.max_client,
            request.app.state.files_client,
            scheduler=BroadcastScheduler(settings),
            users_client=request.app.state.users_client,
            channels=get_channels(request),
        )
        yield ReportBotService(broadcast_service, settings)
    finally:
        await db.close()


async def get_recurrence_service(
    storage: Storage = Depends(get_storage),
) -> AsyncGenerator[RecurrenceService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield RecurrenceService(BroadcastRecurrenceRepository(db))
    finally:
        await db.close()


def get_channels(request: Request) -> ChannelRegistry:
    return ChannelRegistry.build(
        request.app.state.max_client,
        getattr(request.app.state, "telegram_client", None),
    )


def build_login_bot_service(
    channels: ChannelRegistry,
    users_client,
    login_state,
    channel: str = CHANNEL_MAX,
    dialog_service: DialogService | None = None,
    registration_requests: RegistrationRequestService | None = None,
) -> LoginBotService:
    return LoginBotService(
        channels.get(channel).client,
        users_client,
        login_state,
        channel=channel,
        dialog_service=dialog_service,
        registration_requests=registration_requests,
    )


def build_registration_request_service(
    request: Request, db: AsyncSession, settings: Settings
) -> RegistrationRequestService:
    """Собирает службу заявок на уже открытой сессии.

    Бота она получает фабрикой, а не готовым объектом: он нужен только при решении
    администратора, и связывать эти две сборки напрямую значило бы гонять их
    по кругу друг за другом.
    """
    channels = get_channels(request)
    service = RegistrationRequestService(
        db,
        request.app.state.users_client,
        channels,
        site_url=settings.public_site_url,
    )

    def bot_factory(channel: str) -> LoginBotService | None:
        if not channels.has(channel):
            return None
        return build_login_bot_service(
            channels,
            request.app.state.users_client,
            request.app.state.login_state,
            channel=channel,
            dialog_service=build_dialog_service(request, db),
            registration_requests=service,
        )

    service.bot_factory = bot_factory
    return service


async def get_registration_request_service(
    request: Request,
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> AsyncGenerator[RegistrationRequestService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield build_registration_request_service(request, db, settings)
    finally:
        await db.close()


async def get_entrant_service(
    storage: Storage = Depends(get_storage),
) -> AsyncGenerator[EntrantService, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield EntrantService(EntrantRepository(db))
    finally:
        await db.close()


async def get_callback_handler(
    request: Request,
    storage: Storage = Depends(get_storage),
) -> AsyncGenerator[CallbackHandler, None]:
    db: AsyncSession = storage.database.session_factory()
    try:
        yield CallbackHandler(
            BroadcastRepository(db),
            EmployeeRepository(db),
            request.app.state.max_client,
            channels=get_channels(request),
            users_client=request.app.state.users_client,
            dialog_service=build_dialog_service(request, db),
            proactive_client=ProactiveClient.from_settings(get_settings()),
        )
    finally:
        await db.close()
