from __future__ import annotations

import logging
from typing import Any, Literal
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from src.api.dependencies import (
    build_login_bot_service,
    get_callback_handler,
    get_channels,
    get_chat_service,
    get_dialog_service,
    get_entrant_service,
    get_registration_request_service,
    get_report_bot_service,
    require_internal_token,
)
from src.config import Settings, get_settings
from src.services.admin_help_service import AdminHelpService
from src.services.bot_replies import BotReplier
from src.services.callback_handler import CallbackHandler
from src.services.channels import CHANNEL_MAX
from src.services.chat_service import ChatService
from src.services.dialog_service import DialogService
from src.services.entrant_service import (
    EntrantBotService,
    EntrantService,
    is_entrant_callback,
    is_entrant_start,
)
from src.services.login_bot_service import LoginBotService, parse_login_payload
from src.services.personal_notifier import notify_profile
from src.services.registration_request_service import RegistrationRequestService
from src.services.report_bot_service import ReportBotService, parse_report_broadcast_id
from src.services.student_survey_service import parse_survey_payload
from src.services.personal_statistics import PersonalStatisticsService, COMMANDS as PERSONAL_COMMANDS, LABELS as PERSONAL_LABELS, parse_personal_payload, personal_menu
from src.services.proactive_client import ProactiveClient

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
    include_in_schema=False,
)


class CallbackEvent(BaseModel):
    actor_name: str = Field(default="", max_length=255)
    thread_id: int | None = None
    user_id: int
    payload: str
    callback_id: str | None = None
    channel: str = CHANNEL_MAX
    # Беседа, в которой нажали кнопку. Пусто — нажали в личной переписке. Поле
    # необязательное: bot-service прошлой версии его не присылает, и это ровно
    # прежнее поведение — ответ уходит сообщением.
    chat_id: str | None = None


class Target(BaseModel):
    user_id: int | None = None
    chat_id: str | None = None


class BotCommandEvent(BaseModel):
    command: str
    target: Target = Target()
    user_id: int | None = None
    channel: str = CHANNEL_MAX


class BotStartedEvent(BaseModel):
    user: dict[str, Any] = {}
    channel: str = CHANNEL_MAX
    # Start payload из ссылки `?start=<токен>`: одноразовое приглашение на
    # регистрацию. Пусто — обычный запуск бота. Поле необязательное: bot-service
    # старой версии его не присылает, и это ровно прежнее поведение.
    payload: str = ""


class InboundMessageEvent(BaseModel):
    target: dict[str, Any] = {}
    text: str = ""
    message: dict[str, Any] = {}
    channel: str = CHANNEL_MAX


class DialogBindingChange(BaseModel):
    channel: Literal["max", "telegram"]
    old_user_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    new_user_id: int | None = Field(default=None, gt=0, le=2**63 - 1)


class DialogBindingsChanged(BaseModel):
    profile_id: int = Field(gt=0)
    full_name: str = ""
    changes: list[DialogBindingChange]


def _login_bot(
    request: Request,
    channel: str,
    dialog_service: DialogService | None = None,
    requests: RegistrationRequestService | None = None,
) -> LoginBotService | None:
    channels = get_channels(request)
    if not channels.has(channel):
        logger.error(
            "registration update for channel=%s, which is not configured in sender-service "
            "(known: %s) -- dropping instead of replying through the wrong bot",
            channel,
            channels.names,
        )
        return None
    return build_login_bot_service(
        channels,
        request.app.state.users_client,
        request.app.state.login_state,
        channel=channel,
        dialog_service=dialog_service,
        registration_requests=requests,
    )


def _inbound_message_id(message: dict[str, Any]) -> str | None:
    """Идентификатор входящего сообщения: `mid` у MAX, `message_id` у Telegram."""
    body = message.get("body")
    if isinstance(body, dict) and body.get("mid"):
        return str(body["mid"])
    if message.get("message_id"):
        return str(message["message_id"])
    return None


# Имя файла мессенджеры кладут в разные поля и на разные уровни: MAX держит его
# рядом с `payload` самого вложения, а не внутри него.
_ATTACHMENT_NAME_KEYS = ("filename", "file_name", "name", "title")
_ATTACHMENT_SIZE_KEYS = ("size", "file_size")


def _first_value(sources: tuple[dict[str, Any], ...], keys: tuple[str, ...]) -> Any:
    for source in sources:
        for key in keys:
            value = source.get(key)
            if value not in (None, "", 0):
                return value
    return None


def _name_from_url(url: Any) -> str:
    """Достаёт имя файла из ссылки мессенджера.

    Запасной путь для вложений, у которых имени в полях нет: в ссылке на файл оно
    обычно и есть настоящее. У картинок MAX ссылка безымянная -- тогда пусто, и
    подписью в ленте станет тип вложения.
    """
    if not isinstance(url, str) or not url:
        return ""
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    # «i», «file», хеш без расширения именем не считаем: показывать такое хуже,
    # чем честное «Изображение».
    return name if "." in name and len(name) > 1 else ""


def _inbound_attachments(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Вложения входящего сообщения в том виде, в каком их прислал мессенджер.

    Файл остаётся у мессенджера: перекладывать его в собственное хранилище ради
    показа в ленте пока незачем, а тип, имя и размер показать уже можно.
    """
    body = message.get("body")
    raw = body.get("attachments") if isinstance(body, dict) else None
    if not isinstance(raw, list):
        return []
    items: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        sources = (item, payload)
        url = _first_value(sources, ("url",))
        name = _first_value(sources, _ATTACHMENT_NAME_KEYS)
        size = _first_value(sources, _ATTACHMENT_SIZE_KEYS)
        items.append(
            {
                "type": item.get("type") or "file",
                "filename": str(name) if name else _name_from_url(url),
                "size": int(size) if isinstance(size, (int, float)) else None,
                "url": url,
                "external": True,
            }
        )
    return items


def _inbound_sender_name(message: dict[str, Any]) -> str:
    sender = message.get("sender")
    if isinstance(sender, dict):
        return str(sender.get("name") or "")
    return ""


@router.post("/callbacks")
async def handle_callback(
    request: Request,
    body: CallbackEvent,
    handler: CallbackHandler = Depends(get_callback_handler),
    report_bot: ReportBotService = Depends(get_report_bot_service),
    dialogs: DialogService = Depends(get_dialog_service),
    requests: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict[str, object]:
    if body.payload.startswith("personal:"):
        parsed = parse_personal_payload(body.payload)
        if parsed is None or body.chat_id:
            return {"status": "ignored"}
        service = _personal_bot(request, body.channel, dialogs)
        if service is None:
            return {"status": "ignored"}
        return await service.handle(body.user_id, parsed[0], before_id=parsed[1],
                                    chat_id=body.chat_id, callback_id=body.callback_id)
    if parse_login_payload(body.payload) is not None:
        login_bot = _login_bot(request, body.channel, dialogs, requests)
        if login_bot is None:
            return {"status": "ignored"}
        return await login_bot.handle_callback(
            body.user_id, body.payload, callback_id=body.callback_id
        )

    if parse_survey_payload(body.payload) is not None:
        login_bot = _login_bot(request, body.channel, dialogs)
        if login_bot is None:
            return {"status": "ignored"}
        profile_id = await _bound_profile_id(login_bot, body.user_id)
        if profile_id is None:
            logger.info(
                "survey callback from an unbound account: channel=%s user_id=%s",
                body.channel,
                body.user_id,
            )
            return {"status": "ignored"}
        return await login_bot.survey.handle_callback(
            body.user_id, profile_id, body.payload, callback_id=body.callback_id
        )

    if is_entrant_callback(body.payload):
        # Кнопки абитуриента (тест на профориентацию и ссылки) не требуют ни
        # профиля, ни записи в списке абитуриентов: ответы теста лежат в payload.
        channels = get_channels(request)
        if not channels.has(body.channel):
            return {"status": "ignored"}
        entrant_bot = EntrantBotService(
            channels.get(body.channel).client,
            channel=body.channel,
            dialog_service=dialogs,
        )
        return await entrant_bot.handle_callback(
            body.user_id, body.payload, callback_id=body.callback_id
        )

    broadcast_id = parse_report_broadcast_id(body.payload)
    if broadcast_id is not None:
        if body.channel != CHANNEL_MAX:
            logger.info("report callback ignored for channel=%s", body.channel)
            return {"status": "ignored"}
        return await report_bot.handle_callback(
            body.user_id, broadcast_id, callback_id=body.callback_id
        )

    result = await handler.handle_webhook(
        body.user_id,
        body.payload,
        callback_id=body.callback_id,
        channel=body.channel,
        chat_id=body.chat_id,
        actor_name=body.actor_name,
        thread_id=body.thread_id,
    )
    if result is None:
        logger.info(
            "callback not resolved: user_id=%s payload=%s", body.user_id, body.payload
        )
        return {"status": "ignored"}
    return result


# Команды бота, которые ведёт sender-service. `/start` повторяет запуск бота,
# `/help` отвечает памяткой, `/admin_help` зовёт администратора в переписку.
# Telegram в имени команды допускает только [a-z0-9_], поэтому меню там показывает
# `/admin_help` -- обрабатываем оба написания, человек набирает то, что видит.
COMMAND_START = "/start"
COMMAND_HELP = "/help"
COMMAND_ADMIN_HELP = ("/admin-help", "/admin_help")
COMMAND_REPORT = "/report"

BOT_COMMAND_CAPABILITIES = {
    "personal_student_statistics": True,
    "user_bot_commands": True,
    "student_registration": True,
    "student_survey": True,
    # Понимает ли эта версия start payload: bot-service по флагу видит, дойдёт ли
    # токен из ссылки до регистрации, или деплой ещё не докатился.
    "registration_invites": True,
    # Умеет ли эта версия заводить заявку, когда студент не нашёлся по ФИО. Флаг
    # нужен не bot-service (события те же), а как метка версии контракта: по ней
    # видно, докатился ли деплой, не читая логов.
    "student_registration_requests": True,
    # Принимает ли эта версия события беседы. bot-service подписывается на
    # `bot_added`/`bot_removed` только там, где их есть кому записать.
    "chat_events": True,
}


HELP_MESSAGE = (
    "ИРИС — Информационный ресурс института для студентов — система, которая "
    "обеспечивает удобную коммуникацию сотрудников и студентов всего Института "
    "перспективных технологий и индустриального программирования!\n"
    "\n"
    "В данный момент пользователям доступны следующие команды:\n"
    "/start — регистрация в системе\n"
    "/help — памятка по работе с ботом (это сообщение)\n"
    "/statistics — личная успеваемость и бонусы\n"
    "/initiative — история бонусов за инициативность\n"
    "/admin_help — вызов администратора для помощи"
)


def _command_word(command: str) -> str:
    """Первое слово команды без упоминания бота (`/help@iris_bot` в Telegram)."""
    word = command.split(maxsplit=1)[0] if command else ""
    return word.split("@", 1)[0].lower()


def _command_payload(command: str) -> str:
    """Аргумент команды: у `/start <токен>` — сам токен, у остальных пусто."""
    parts = (command or "").split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


@router.get("/capabilities")
async def capabilities() -> dict[str, bool]:
    """Версия внутреннего bot-контракта для безопасного порядка деплоя."""
    return dict(BOT_COMMAND_CAPABILITIES)


async def handle_bot_command(
    request: Request,
    body: BotCommandEvent,
    report_bot: ReportBotService = Depends(get_report_bot_service),
    dialogs: DialogService = Depends(get_dialog_service),
    settings: Settings = Depends(get_settings),
    requests: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict[str, object]:
    target = body.target.model_dump(exclude_none=True)
    command = _command_word(body.command)
    user_id = body.user_id if isinstance(body.user_id, int) else target.get("user_id")

    if command in PERSONAL_COMMANDS:
        # Both the trusted actor and private destination must agree. Group
        # commands carry an actor too, so checking only actor_id is insufficient.
        if target.get("chat_id") or target.get("user_id") != user_id:
            return {"status": "ignored"}
        service = _personal_bot(request, body.channel, dialogs)
        if service is None:
            return {"status": "ignored"}
        return await service.handle(user_id, PERSONAL_COMMANDS[command])

    if command == COMMAND_REPORT:
        # Отчёты по рассылкам остались командой MAX для админов из ADMIN_IDS.
        if body.channel != CHANNEL_MAX:
            logger.info("command %s ignored for channel=%s", command, body.channel)
            return {"status": "ignored"}
        return await report_bot.handle_command(body.user_id, target)

    if not isinstance(user_id, int) or isinstance(user_id, bool):
        # Команда из беседы: у неё нет личного адресата, а весь этот разговор -- личный.
        logger.info("command %s outside a private chat: target=%s", command, target)
        return {"status": "ignored"}

    if command == COMMAND_START:
        login_bot = _login_bot(request, body.channel, dialogs, requests)
        if login_bot is None:
            return {"status": "ignored"}
        return await login_bot.handle_start(
            user_id, {"user_id": user_id}, payload=_command_payload(body.command)
        )

    if command == COMMAND_HELP:
        return await _reply(request, body.channel, dialogs, user_id, HELP_MESSAGE)

    if command in COMMAND_ADMIN_HELP:
        channels = get_channels(request)
        if not channels.has(body.channel):
            return {"status": "ignored"}
        service = AdminHelpService(
            channels.get(body.channel).client,
            request.app.state.users_client,
            channels,
            channel=body.channel,
            dialog_service=dialogs,
            site_url=settings.public_site_url,
        )
        return await service.handle_command(user_id)

    logger.info("command %s is not handled by sender-service", command)
    return {"status": "ignored"}


@router.post("/bot-commands")
async def handle_report_bot_command(
    request: Request,
    body: BotCommandEvent,
    report_bot: ReportBotService = Depends(get_report_bot_service),
    dialogs: DialogService = Depends(get_dialog_service),
    settings: Settings = Depends(get_settings),
    requests: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict[str, object]:
    """Оставляет на историческом маршруте только административный `/report`."""
    command = _command_word(body.command)
    if command != COMMAND_REPORT:
        logger.warning("non-report command rejected on report command endpoint")
        return {"status": "ignored"}
    return await handle_bot_command(
        request,
        body,
        report_bot=report_bot,
        dialogs=dialogs,
        settings=settings,
        requests=requests,
    )


@router.post("/user-bot-commands")
async def handle_user_bot_command(
    request: Request,
    body: BotCommandEvent,
    report_bot: ReportBotService = Depends(get_report_bot_service),
    dialogs: DialogService = Depends(get_dialog_service),
    settings: Settings = Depends(get_settings),
    requests: RegistrationRequestService = Depends(get_registration_request_service),
) -> dict[str, object]:
    """Обрабатывает пользовательские команды без административного `/report`.

    Отдельный маршрут нужен для безопасного независимого деплоя: прежний
    `/bot-commands` в старых версиях sender-service считал любой запрос отчётом.
    """
    command = _command_word(body.command)
    if command == COMMAND_REPORT:
        logger.warning("report command rejected on user command endpoint")
        return {"status": "ignored"}
    return await handle_bot_command(
        request,
        body,
        report_bot=report_bot,
        dialogs=dialogs,
        settings=settings,
        requests=requests,
    )


async def _reply(
    request: Request,
    channel: str,
    dialogs: DialogService,
    user_id: int,
    text: str,
) -> dict[str, object]:
    """Отвечает готовым текстом и кладёт ответ в ленту диалога."""
    channels = get_channels(request)
    if not channels.has(channel):
        return {"status": "ignored"}
    replier = BotReplier(
        channels.get(channel).client, channel=channel, dialog_service=dialogs
    )
    sent = await replier.send({"user_id": user_id}, text, keyboard=personal_menu(channel=channel) if text == HELP_MESSAGE else None)
    return {"status": "ok" if sent else "error"}


def _personal_bot(request: Request, channel: str, dialogs) -> PersonalStatisticsService | None:
    channels = get_channels(request)
    if channel not in {"max", "telegram"} or not channels.has(channel):
        return None
    settings = get_settings()
    return PersonalStatisticsService(
        channels.get(channel).client, request.app.state.users_client,
        ProactiveClient(settings.proactive_service_internal_url, settings.internal_service_token, timeout=3.0),
        channel=channel, dialog_service=dialogs,
    )


def _entrants(value: object) -> EntrantService | None:
    """Служба абитуриентов или `None`, если её не подставили.

    У обработчиков, вызванных напрямую (в тестах), значение зависимости не
    подставляется, и вместо службы приходит сам маркер `Depends`.
    """
    return value if isinstance(value, EntrantService) else None


async def _start_entrant(
    request: Request,
    body: BotStartedEvent,
    user_id: int,
    dialogs: DialogService,
    entrants: EntrantService,
) -> dict[str, object]:
    """Запуск по QR-коду со стенда приёмной комиссии: регистрации здесь нет."""
    channels = get_channels(request)
    if not channels.has(body.channel):
        return {"status": "ignored"}
    replier = BotReplier(
        channels.get(body.channel).client,
        channel=body.channel,
        dialog_service=dialogs,
    )
    return await entrants.handle_start(
        channel=body.channel, user_id=user_id, user=body.user, replier=replier
    )


@router.post("/bot-started")
async def handle_bot_started(
    request: Request,
    body: BotStartedEvent,
    dialogs: DialogService = Depends(get_dialog_service),
    requests: RegistrationRequestService = Depends(get_registration_request_service),
    entrants: EntrantService = Depends(get_entrant_service),
) -> dict[str, object]:
    logger.info("bot started (%s) by user: %s", body.channel, body.user)
    user_id = body.user.get("user_id")
    entrant_service = _entrants(entrants)
    if (
        entrant_service is not None
        and is_entrant_start(body.payload)
        and isinstance(user_id, int)
        and not isinstance(user_id, bool)
    ):
        # Токен стенда важнее привязанного профиля: студент или сотрудник,
        # отсканировавший QR-код, просто окажется и в списке абитуриентов, а
        # приветствие поступающему -- то, чего он ждёт от этого кода.
        return await _start_entrant(request, body, user_id, dialogs, entrant_service)
    login_bot = _login_bot(request, body.channel, dialogs, requests)
    if login_bot is None or not isinstance(user_id, int) or isinstance(user_id, bool):
        return {"status": "ignored"}
    return await login_bot.handle_start(
        user_id, {"user_id": user_id}, payload=body.payload
    )


class ChatEvent(BaseModel):
    event: str
    chat_id: str = ""
    chat: dict[str, Any] | None = None
    user: dict[str, Any] | None = None
    title: str = ""


@router.post("/chat-events")
async def handle_chat_event(
    body: ChatEvent, chats: ChatService = Depends(get_chat_service)
) -> dict[str, object]:
    """События беседы от bot-service: бота добавили, удалили, чат переименовали.

    Неизвестное событие — `ignored`, а не ошибка: мессенджер шлёт всё, на что
    подписан вебхук, и незнакомый тип не повод возвращать 4xx тому, кто просто
    передал апдейт дальше.
    """
    status = await chats.apply_event(
        event=body.event,
        max_chat_id=body.chat_id,
        chat=body.chat,
        title=body.title,
    )
    return {"status": status}


@router.post("/inbound-messages")
async def handle_inbound_message(
    request: Request,
    body: InboundMessageEvent,
    dialogs: DialogService = Depends(get_dialog_service),
    requests: RegistrationRequestService = Depends(get_registration_request_service),
    entrants: EntrantService = Depends(get_entrant_service),
) -> dict[str, object]:
    user_id = body.target.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        # Сообщение из беседы: у неё свой адресат (`chat_id`) и своя сущность.
        # Личной переписки с ботом здесь нет, писать в тред нечего.
        logger.info("inbound message outside a private chat: target=%s", body.target)
        return {"status": "ignored"}

    # Сообщение сохраняется всегда -- и во время регистрации тоже: иначе половина
    # разговора пропадёт ровно там, где человек впервые пишет боту.
    await dialogs.record_inbound(
        channel=body.channel,
        user_id=user_id,
        text=body.text,
        external_message_id=_inbound_message_id(body.message),
        attachments=_inbound_attachments(body.message),
        sender_name=_inbound_sender_name(body.message),
    )

    login_bot = _login_bot(request, body.channel, dialogs, requests)
    if login_bot is None:
        return {"status": "ok"}
    if await login_bot.is_awaiting(user_id):
        # Что именно бот ждёт -- ФИО или учебную группу -- знает сама регистрация:
        # стадия лежит рядом с остальным состоянием разговора, а не здесь.
        return await login_bot.handle_inbound_text(user_id, body.text)
    # Ожидание регистрации важнее: пока она идёт, опроса ещё нет, а после неё
    # ожидание снято. Свободный ответ на вопрос попадает сюда.
    if body.text.strip() in PERSONAL_LABELS:
        service = _personal_bot(request, body.channel, dialogs)
        if service is not None:
            return await service.handle(user_id, PERSONAL_LABELS[body.text.strip()])
    result = await _survey_text(request, login_bot, user_id, body.channel, body.text)
    if result.get("status") != "ignored":
        return result
    entrant_service = _entrants(entrants)
    if entrant_service is not None and await entrant_service.is_entrant(
        body.channel, user_id
    ):
        # Абитуриент пишет боту вопрос: его видит приёмная комиссия в переписке на
        # сайте, а напоминание о регистрации по ФИО поступающему ни к чему.
        return {"status": "ok"}
    # Ни регистрации, ни опроса: либо состояние истекло на полпути, либо человек
    # просто пишет боту. Молчать нельзя -- он остался в разговоре, который бот забыл.
    return await login_bot.handle_orphan_text(user_id)


@router.post("/dialog-bindings/changed")
async def handle_dialog_bindings_changed(
    body: DialogBindingsChanged,
    dialogs: DialogService = Depends(get_dialog_service),
) -> dict[str, object]:
    """Обновляет владельца канонических тредов после ручной правки профиля."""
    updated = 0
    for change in body.changes:
        updated += await dialogs.apply_binding_change(
            profile_id=body.profile_id,
            full_name=body.full_name,
            channel=change.channel,
            old_user_id=change.old_user_id,
            new_user_id=change.new_user_id,
        )
    await dialogs.session.commit()
    return {"status": "ok", "updated": updated}


class PersonalNotification(BaseModel):
    profile_id: int
    text: str = Field(min_length=1, max_length=4000)


@router.post("/notifications/personal")
async def send_personal_notification(
    body: PersonalNotification,
    request: Request,
    channels=Depends(get_channels),
) -> dict[str, object]:
    """Пишет человеку в тот мессенджер, где он зарегистрирован.

    Точка для других сервисов: например, requests-service сообщает автору о его
    заявке. Ответ 200 и при недоставке -- у человека может не быть привязанного
    мессенджера, и это не ошибка вызывающего; `delivered` говорит, дошло ли.
    """
    channel = await notify_profile(
        request.app.state.users_client, channels, body.profile_id, body.text
    )
    return {"delivered": channel is not None, "channel": channel}


async def _survey_text(
    request: Request,
    login_bot: LoginBotService,
    user_id: int,
    channel: str,
    text: str,
) -> dict[str, object]:
    """Отдаёт сообщение опросу, если бот ждёт ответа на его вопрос.

    `ignored` -- «это не к опросу»: по нему вызывающий решает, ответить ли человеку
    хоть что-то. Отличать это от успешного ответа на вопрос обязательно, иначе
    сообщение уйдёт в пустоту молча.
    """
    if not await login_bot.survey.pending_question(user_id):
        return {"status": "ignored"}
    profile_id = await _bound_profile_id(login_bot, user_id)
    if profile_id is None:
        return {"status": "ignored"}
    return await login_bot.survey.handle_text(user_id, profile_id, text)


async def _bound_profile_id(login_bot: LoginBotService, user_id: int) -> int | None:
    """Профиль, к которому привязан аккаунт мессенджера.

    Опрос идёт от имени профиля, а не аккаунта: состояние разговора живёт в кэше и
    может истечь, а вот кому принадлежат ответы — вопрос к users-service.
    """
    bound = await login_bot.bound_profile(user_id)
    profile_id = (bound or {}).get("profile_id")
    return profile_id if isinstance(profile_id, int) else None
