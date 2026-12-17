from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.bot.keyboards import build_keyboard
from src.core.utils import extract_message_id
from src.db.models import (
    CHAT_BOT_ACTIVE,
    Broadcast,
    BroadcastDeliveryPlan,
    BroadcastTarget,
    Employee,
    Entrant,
    EmailDispatch,
)
from src.infrastructure.cache import (
    ACTION_LOGS_NAMESPACE,
    BROADCASTS_NAMESPACE,
    LOGS_NAMESPACE,
    invalidate_cache_namespaces,
)
from src.repositories.action_log_repository import ActionLogRepository
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.chat_repository import ChatRepository
from src.repositories.employee_repository import EmployeeRepository
from src.repositories.entrant_repository import EntrantRepository
from src.services.action_log_service import ActionLogService
from src.services.broadcast_attachments import BroadcastAttachmentService
from src.services.broadcast_scheduler import BroadcastScheduler
from src.services.channels import (
    CHANNEL_MAX,
    CHANNEL_TELEGRAM,
    ChannelRegistry,
    channel_label,
)
from src.services.chat_service import serialize_chat
from src.services.contact_email import email_kind
from src.services.files_client import FilesClient
from src.services.max_client import MaxClient
from src.services.template_engine import TemplateEngine
from src.services.users_client import UsersClient
from src.services.xlsx_export import build_xlsx, profile_hyperlinks
from src.services.email_outbox import capture_dispatch, has_email_actor, cancel_pending, already_dispatched

logger = logging.getLogger(__name__)

_UNSET = object()
# Потолок баллов за опрос; proactive-students больше не примет.
SURVEY_MAX_POINTS = 100
_PLAN_EDITABLE_STATUSES = {"planned", "queued", "sending", "failed", "cancelled"}
_BROADCAST_EDITABLE_STATUSES = {
    "draft",
    "scheduled",
    "queued",
    "failed",
    "cancelled",
}
_BROADCAST_SENT_MESSAGE_STATUSES = {"sent", "partial_failed"}
_BROADCAST_QUEUEABLE_STATUSES = {
    "draft",
    "scheduled",
    "queued",
    "failed",
}
_BROADCAST_REVOKED_STATUS = "revoked"
_SYSTEM_PLACEHOLDERS = {
    "full_name",
    "name",
    "short_name",
    "surname",
    "first_name",
    "patronymic",
    "max_user_id",
    "max_profile_link",
    "my_max_profile",
    "roles",
    "chat_link",
    "curator_chat_links",
    "cloud_folder",
    "teacher_curators",
    "student_curators",
    "group_students",
}


def _delivery_error_detail(error: BaseException | str | None) -> str:
    """Оставляет в пользовательской ошибке только `detail` HTTP-ответа."""
    message = str(error or "").strip()
    payload_start = message.find("{")
    if payload_start < 0:
        return message
    try:
        payload, _ = json.JSONDecoder().raw_decode(message[payload_start:])
    except json.JSONDecodeError:
        return message
    if not isinstance(payload, dict) or "detail" not in payload:
        return message
    detail = payload["detail"]
    if isinstance(detail, str):
        return detail.strip()
    if detail is None:
        return message
    return json.dumps(detail, ensure_ascii=False)


# Тип получателя в плане доставки. Человек называется `employee` по историческим
# причинам -- так строка заводилась ещё до того, как аудиторией стали студенты, --
# а беседа остаётся `conversation`. Личной переписки у беседы нет, зеркалить в
# ленту нечего.
PLAN_RECIPIENT_CONVERSATION = "conversation"


TARGET_ALL_EMPLOYEES = "all_employees"
TARGET_ROLE = "role"
TARGET_PERSON = "person"
TARGET_ALL_STUDENTS = "all_students"
TARGET_DIRECTION = "direction"
TARGET_DEPARTMENT = "department"
TARGET_STUDY_GROUP = "study_group"
TARGET_COURSE = "course"

_BULK_TARGET_TYPES = {TARGET_ALL_EMPLOYEES, TARGET_ALL_STUDENTS}


_ID_TARGET_TYPES = {
    TARGET_ROLE,
    TARGET_PERSON,
    TARGET_DIRECTION,
    TARGET_DEPARTMENT,
    TARGET_STUDY_GROUP,
    TARGET_COURSE,
}
_PERSONAL_MESSAGE_TARGET_TYPES = _BULK_TARGET_TYPES | _ID_TARGET_TYPES

# Чат адресуется сам, а не через людей: в users-service его резолвить нечего,
# поэтому он намеренно не входит ни в `_ID_TARGET_TYPES`, ни в `_BULK_TARGET_TYPES` --
# оба множества питают запрос аудитории.
TARGET_CONVERSATION = "conversation"
_CHAT_TARGET_TYPES = {TARGET_CONVERSATION}

# Абитуриенты со стенда приёмной комиссии. Профилей у них нет, и users-service их
# не знает: аудитория разворачивается здесь же, из `sender.entrants`, поэтому тип
# тоже не входит в множества, питающие запрос аудитории.
TARGET_ALL_ENTRANTS = "all_entrants"
_ENTRANT_TARGET_TYPES = {TARGET_ALL_ENTRANTS}
# Типы, которым не нужны идентификаторы: «все такие-то».
_IDLESS_TARGET_TYPES = _BULK_TARGET_TYPES | _ENTRANT_TARGET_TYPES
_ALLOWED_TARGET_TYPES = (
    _PERSONAL_MESSAGE_TARGET_TYPES | _CHAT_TARGET_TYPES | _ENTRANT_TARGET_TYPES
)

# Строка плана доставки для абитуриента. Тип строки остаётся «человек»
# (`employee`), а вид адресата -- в `recipient_meta.kind`.
PLAN_RECIPIENT_KIND_ENTRANT = "entrant"


KIND_BROADCAST = "broadcast"
# `dialog` больше не создаётся: переписка живёт в своих таблицах. Значение
# осталось у отправленных до перехода записей -- они по-прежнему связаны с
# сообщениями в ленте и не должны попадать в список рассылок.
KIND_LEGACY_DIALOG = "dialog"


_MOSCOW_TZ = timezone(timedelta(hours=3))

_BROADCAST_STATUS_LABELS = {
    "draft": "Черновик",
    "scheduled": "Запланирована",
    "queued": "В очереди",
    "sending": "Отправляется",
    "sent": "Отправлено",
    "partial_failed": "Частично с ошибками",
    "failed": "Ошибка",
    "cancelled": "Отменена",
    "revoked": "Отозвана",
}

_DELIVERY_STATUS_LABELS = {
    "planned": "Запланирован",
    "queued": "В очереди",
    "sending": "Отправляется",
    "sent": "Отправлено",
    "failed": "Ошибка",
    "cancelled": "Отменён",
}


def _format_moscow(value: str | None) -> str:
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(_MOSCOW_TZ).strftime("%d.%m.%Y %H:%M")


_TARGET_TYPE_LABELS = {
    "all_employees": "Все сотрудники",
    "role": "По роли",
    "person": "Конкретные люди",
    "all_students": "Все студенты",
    "direction": "По направлению",
    "department": "По кафедре",
    "study_group": "По учебной группе",
    "course": "По курсу",
    "all": "Все сотрудники",
    "user": "Конкретные люди",
    "conversation": "Чат",
    "all_entrants": "Все абитуриенты",
}

# Вид строки плана доставки в выгрузке. Отдельно от целей рассылки: там
# «conversation» — способ выбрать аудиторию, здесь — кто именно адресат.
_PLAN_RECIPIENT_TYPE_LABELS: dict[str, str] = {
    "employee": "Сотрудник",
    PLAN_RECIPIENT_CONVERSATION: "Чат",
}


def _describe_targets(targets: list[dict[str, Any]]) -> str:
    types: list[str] = []
    counts: dict[str, int] = {}
    for target in targets:
        ttype = str(target.get("type") or "")
        counts[ttype] = counts.get(ttype, 0) + 1
        if ttype not in types:
            types.append(ttype)
    parts = []
    for ttype in types:
        label = _TARGET_TYPE_LABELS.get(ttype, ttype)
        if ttype in _IDLESS_TARGET_TYPES or ttype in {"all"}:
            parts.append(label)
        else:
            parts.append(f"{label}: {counts[ttype]}")
    return ", ".join(parts) or "—"


def _describe_sources(sources: list[dict[str, Any]]) -> str:
    seen: list[str] = []
    for source in sources:
        label = _TARGET_TYPE_LABELS.get(
            source.get("type"), str(source.get("type") or "")
        )
        if label and label not in seen:
            seen.append(label)
    return ", ".join(seen) or "—"



def normalize_survey_points(value: Any) -> int | None:
    """Баллы опроса рассылки: None/0 — опроса нет, иначе 1..SURVEY_MAX_POINTS."""
    if value is None or value == "" or value is False:
        return None
    try:
        points = int(value)
    except (TypeError, ValueError):
        raise ValueError("Баллы за опрос должны быть целым числом")
    if points == 0:
        return None
    if not 1 <= points <= SURVEY_MAX_POINTS:
        raise ValueError(f"Баллы за опрос — от 1 до {SURVEY_MAX_POINTS}")
    return points


def require_survey_buttons(buttons: Iterable[dict[str, Any]] | None) -> None:
    """Опросу нужны варианты ответа — кнопки, нажатие которых приходит в бота."""
    if not any(
        str(button.get("kind") or "callback").strip().lower() != "link"
        for button in buttons or []
    ):
        raise ValueError(
            "Опросу за баллы нужен хотя бы один вариант ответа — кнопка-ответ, а не ссылка"
        )


class BroadcastRecipientSuppressed(Exception):
    """An explicit live policy decision, not a transport failure."""


class BroadcastService:
    def __init__(
        self,
        broadcast_repo: BroadcastRepository,
        employee_repo: EmployeeRepository,
        client: MaxClient,
        files_client: FilesClient | None = None,
        template_engine: type[TemplateEngine] = TemplateEngine,
        action_log_service: ActionLogService | None = None,
        scheduler: BroadcastScheduler | None = None,
        users_client: UsersClient | None = None,
        channels: ChannelRegistry | None = None,
        dialog_service: Any | None = None,
    ) -> None:
        self.broadcast_repo = broadcast_repo
        self.employee_repo = employee_repo
        self.client = client
        self.files_client = files_client
        self.template_engine = template_engine
        self.action_log_service = action_log_service or ActionLogService(
            ActionLogRepository(broadcast_repo.session)
        )
        self.scheduler = scheduler
        self.users_client = users_client

        self.channels = channels or ChannelRegistry.max_only(client)
        self.attachments = BroadcastAttachmentService(client, files_client)
        # Доставленная рассылка зеркалится в переписку получателя: человек видит
        # её в мессенджере вперемешку с личными сообщениями, и лента на сайте
        # должна показывать то же самое.
        self.dialog_service = dialog_service

    @staticmethod
    def _ensure_utc(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @staticmethod
    def _ensure_known_target(target_type: str | None) -> None:
        if target_type not in _ALLOWED_TARGET_TYPES:
            raise ValueError(
                "Недопустимый тип аудитории рассылки: "
                f"{target_type!r}. Допустимо: {', '.join(sorted(_ALLOWED_TARGET_TYPES))}"
            )

    @staticmethod
    def _ensure_target_ids_selected(
        target_type: str, target_ids: list[int] | None
    ) -> None:

        if (
            target_type in _ID_TARGET_TYPES or target_type in _CHAT_TARGET_TYPES
        ) and not target_ids:
            raise ValueError("Выберите хотя бы одного получателя для рассылки")

    @staticmethod
    def _recipient_kind(meta: dict[str, Any] | None) -> str:
        meta = meta or {}
        kind = str(meta.get("kind") or "")
        if kind:
            return kind
        roles = [str(role).strip().casefold() for role in (meta.get("roles") or [])]
        if not roles:
            return ""
        return "student" if set(roles) <= {"студент", "student"} else "staff"

    @classmethod
    def _serialize_delivery_plan_item(
        cls, plan: BroadcastDeliveryPlan
    ) -> dict[str, Any]:
        return {
            "id": plan.id,
            "recipient_key": plan.recipient_key,
            "recipient_type": plan.recipient_type,
            "recipient_kind": cls._recipient_kind(plan.recipient_meta),
            "employee_id": plan.employee_id,
            "recipient_profile_id": plan.recipient_profile_id,
            "recipient_max_user_id": plan.recipient_max_user_id,
            "recipient_telegram_user_id": plan.recipient_telegram_user_id,
            "conversation_id": plan.conversation_id,
            "recipient_chat_id": plan.recipient_chat_id,
            "channel": (plan.recipient_meta or {}).get("channel") if plan.recipient_type == PLAN_RECIPIENT_CONVERSATION else None,
            "recipient_name": plan.recipient_name,
            "recipient_address": plan.recipient_address,
            "source_row_number": plan.source_row_number,
            "sources": plan.sources,
            "status": plan.status,
            "error": plan.error,
            "max_message_id": plan.max_message_id,
            "telegram_message_id": plan.telegram_message_id,
            "planned_at": plan.planned_at.isoformat(),
            "queued_at": plan.queued_at.isoformat() if plan.queued_at else None,
            "sent_at": plan.sent_at.isoformat() if plan.sent_at else None,
            "failed_at": plan.failed_at.isoformat() if plan.failed_at else None,
        }

    @staticmethod
    def _empty_delivery_plan_summary() -> dict[str, Any]:
        return {
            "total": 0,
            "employee_total": 0,
            "conversation_total": 0,
            "status_counts": {},
        }

    @classmethod
    def _build_delivery_plan_summary(
        cls, plans: Iterable[BroadcastDeliveryPlan]
    ) -> dict[str, Any]:
        total = 0
        employee_total = 0
        conversation_total = 0
        status_counts: dict[str, int] = {}
        for plan in plans:
            total += 1
            if plan.recipient_type == "employee":
                employee_total += 1
            elif plan.recipient_type == "conversation":
                conversation_total += 1
            status_counts[plan.status] = status_counts.get(plan.status, 0) + 1
        return {
            "total": total,
            "employee_total": employee_total,
            "conversation_total": conversation_total,
            "status_counts": status_counts,
        }

    @staticmethod
    def _extract_message_id(payload: Any) -> str | None:
        return extract_message_id(payload)

    def _employee_variables(self, employee: Employee, /) -> Any:
        role_names = [role.name for role in employee.roles]
        return self.template_engine.variables(
            full_name=employee.full_name,
            surname=employee.surname,
            first_name=employee.first_name,
            patronymic=employee.patronymic,
            max_user_id=employee.max_user_id,
            roles=self.template_engine.resolve_roles(role_names),
        )

    def _recipient_variables(
        self,
        *,
        full_name: str,
        max_user_id: int | None,
        meta: dict[str, Any] | None,
        channel_name: str = "",
    ) -> Any:
        """Значения подстановок одного адресата.

        Собираются один раз на получателя и идут разом в текст, подписи кнопок и
        адреса кнопок-ссылок: увидеть разные значения в одном сообщении нельзя.
        """
        meta = meta or {}
        role_names = meta.get("roles") or []
        return self.template_engine.variables(
            full_name=full_name,
            surname=meta.get("surname", ""),
            first_name=meta.get("first_name", ""),
            patronymic=meta.get("patronymic", ""),
            max_user_id=max_user_id,
            max_display_name=str(meta.get("max_display_name") or ""),
            enable_max_profile_link=channel_name == CHANNEL_MAX,
            roles=self.template_engine.resolve_roles(role_names),
            chat_link=str(meta.get("chat_link") or ""),
            curator_chat_links=self.template_engine.resolve_curator_chat_links(
                meta.get("curator_chat_links")
            ),
            cloud_folder=str(meta.get("cloud_folder") or ""),
            group_curator_context=meta.get("group_curator_context") or [],
            custom_variables=meta.get("custom_variables") or {},
            author_max_user_id=meta.get("author_max_user_id") or "",
            author_max_display_name=str(meta.get("author_max_display_name") or ""),
        )

    def _conversation_variables(self, meta: dict[str, Any] | None = None) -> Any:
        """В беседе нет личного ФИО, но есть кураторы привязанной группы."""
        meta = meta or {}
        return self.template_engine.variables(
            enable_max_profile_link=True,
            chat_link=str(meta.get("chat_link") or ""),
            group_curator_context=meta.get("group_curator_context") or [],
            custom_variables=meta.get("custom_variables") or {},
            author_max_user_id=meta.get("author_max_user_id") or "",
            author_max_display_name=str(meta.get("author_max_display_name") or ""),
        )

    def _keyboard_for(self, broadcast: Any, variables: Any) -> list[Any] | None:
        """Клавиатура рассылки с подстановками этого адресата."""
        if not broadcast.buttons:
            return None
        return (
            build_keyboard(
                broadcast.id,
                broadcast.buttons,
                render=lambda value: self.template_engine.apply(value, variables),
            )
            or None
        )

    def _render_broadcast_text(self, broadcast: Any, employee: Employee) -> str:
        return self.template_engine.apply_html(
            broadcast.content, self._employee_variables(employee)
        )

    def _render_recipient_text(
        self,
        broadcast: Any,
        *,
        full_name: str,
        max_user_id: int | None,
        meta: dict[str, Any] | None,
    ) -> str:
        return self.template_engine.apply_html(
            broadcast.content,
            self._recipient_variables(
                full_name=full_name, max_user_id=max_user_id, meta=meta
            ),
        )

    def _render_conversation_text(self, broadcast: Any) -> str:
        return self.template_engine.apply_html(
            broadcast.content, self._conversation_variables()
        )

    async def _channel_attachments(
        self,
        channel: Any,
        broadcast: Any,
        cache: dict[str, list[dict[str, Any]] | None],
    ) -> list[dict[str, Any]] | None:
        if channel.name in cache:
            return cache[channel.name]
        if channel.name == CHANNEL_TELEGRAM:
            payloads = self.attachments.build_telegram_payloads(broadcast)
        else:
            payloads = await self.attachments.build_max_payloads(broadcast)
        cache[channel.name] = payloads
        return payloads

    @staticmethod
    def _empty_message_error(broadcast: Any) -> str:
        """Объясняет, почему после подстановки от сообщения ничего не осталось."""
        placeholders = TemplateEngine.placeholders(broadcast.content)
        if not placeholders:
            return "Сообщение пустое: у рассылки нет ни текста, ни вложения"
        listed = ", ".join(f"{{{name}}}" for name in placeholders)
        message = (
            "Сообщение получилось пустым: у этого адресата нет данных ни для "
            f"одного плейсхолдера текста ({listed}), а вложения у рассылки нет"
        )
        if "group_students" in placeholders:
            message += (
                ". Для {group_students} беседа должна быть привязана к учебной "
                "группе, а у автора рассылки — право видеть её состав"
            )
        return message

    async def _send_via_channel(
        self,
        channel: Any,
        *,
        broadcast: Any,
        target: dict[str, Any],
        text: str,
        keyboard: list[Any] | None,
        attachment_cache: dict[str, list[dict[str, Any]] | None],
    ) -> str | None:
        attachments = await self._channel_attachments(
            channel, broadcast, attachment_cache
        )

        needs_upload = (
            channel.name == CHANNEL_TELEGRAM
            and attachments is None
            and bool(broadcast.attachment_file_id)
        )
        if not (text or "").strip() and not attachments and not needs_upload:
            # Мессенджер на пустое сообщение отвечает кодом протокола
            # (`errors.send-message.empty`), по которому не понять ни адресата,
            # ни причину. Останавливаемся раньше и называем плейсхолдеры,
            # которые не дали текста.
            raise ValueError(self._empty_message_error(broadcast))
        if needs_upload:
            source = await self.attachments.telegram_source(broadcast)
            if source is not None:
                upload_type, filename, content, content_type = source
                result = await channel.client.send_with_file(
                    target,
                    text,
                    attachment_type=upload_type,
                    filename=filename,
                    content=content,
                    content_type=content_type,
                    keyboard=keyboard,
                )
                file_id = result.get("file_id")
                if file_id:
                    broadcast.telegram_file_id = str(file_id)
                    attachment_cache[channel.name] = (
                        self.attachments.build_telegram_payloads(broadcast)
                    )
                return self._extract_message_id(result.get("responses"))

        response = await channel.send(
            target, text, attachments=attachments, keyboard=keyboard
        )
        return self._extract_message_id(response)

    async def _mirror_into_dialog(
        self,
        *,
        broadcast: Any,
        plan: Any,
        channel: str,
        recipient_id: int | None,
        text: str,
        message_id: str | None,
    ) -> None:
        """Записывает доставленную рассылку в ленту диалога получателя.

        Сбой зеркалирования не отменяет доставку: сообщение человек уже получил,
        и статус рассылки от записи в ленту не зависит.
        """
        if (
            self.dialog_service is None
            or plan.recipient_type == PLAN_RECIPIENT_CONVERSATION
        ):
            return
        try:
            await self.dialog_service.record_broadcast_delivery(
                channel=channel,
                profile_id=plan.recipient_profile_id,
                user_id=recipient_id,
                text=text,
                broadcast_id=broadcast.id,
                plan_id=plan.id,
                author_profile_id=broadcast.created_by_id,
                author_name=broadcast.created_by,
                external_message_id=message_id,
                recipient_name=plan.recipient_name,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "broadcast %s not mirrored into the dialog of %s",
                broadcast.id,
                plan.recipient_key,
                exc_info=True,
            )

    async def _sync_sent_message_content(
        self,
        *,
        broadcast: Any,
        logs: Iterable[Any],
    ) -> dict[str, int]:
        attachment_cache: dict[str, list[dict[str, Any]] | None] = {}
        updated = 0
        failed = 0

        plans = await self.broadcast_repo.list_delivery_plans(broadcast.id)
        plan_by_channel_id, plan_by_chat_id = self._delivery_plan_index(plans)
        for log in logs:
            if await self._sync_sent_log(
                broadcast=broadcast,
                log=log,
                plan_by_channel_id=plan_by_channel_id,
                plan_by_chat_id=plan_by_chat_id,
                attachment_cache=attachment_cache,
            ):
                updated += 1
            else:
                failed += 1

        return {"updated": updated, "failed": failed}

    def _delivery_plan_index(
        self, plans: Iterable[Any]
    ) -> tuple[dict[tuple[Any, ...], Any], dict[tuple[Any, ...], Any]]:
        """Строки плана по адресу: люди -- по каналам, беседы -- по chat_id.

        Строка-беседа в первый индекс не попадает вовсе: `recipient_id` у неё
        пуст, и ключа `(канал, id)` для неё не существует.
        """
        by_channel: dict[tuple[Any, ...], Any] = {}
        by_chat: dict[tuple[Any, ...], Any] = {}
        for plan in plans:
            row_number = getattr(plan, "source_row_number", None)
            if plan.recipient_chat_id:
                key = (str((plan.recipient_meta or {}).get("channel") or CHANNEL_MAX),
                       str(plan.recipient_chat_id))
                by_chat[key] = plan
                by_chat[(*key, row_number)] = plan
            for channel in self.channels:
                recipient_id = channel.recipient_id(plan)
                if recipient_id is not None:
                    by_channel[(channel.name, recipient_id)] = plan
                    by_channel[(channel.name, recipient_id, row_number)] = plan
        return by_channel, by_chat

    async def _sync_sent_log(
        self,
        *,
        broadcast: Any,
        log: Any,
        plan_by_channel_id: dict[tuple[Any, ...], Any],
        plan_by_chat_id: dict[tuple[Any, ...], Any],
        attachment_cache: dict[str, list[dict[str, Any]] | None],
    ) -> bool:
        if not log.max_message_id:
            return False
        log_channel = getattr(log, "channel", None) or CHANNEL_MAX
        if not self.channels.has(log_channel):
            logger.warning(
                "Cannot edit broadcast=%s message_id=%s: channel %s is not configured",
                broadcast.id,
                log.max_message_id,
                log_channel,
            )
            return False

        channel = self.channels.get(log_channel)
        # Адрес выбирает канал: у беседы он в `recipient_chat_id`, у человека --
        # в поле мессенджера. Строковый адрес означает беседу.
        address = channel.log_address(log)
        legacy_employee = None
        if address is None and channel.name == CHANNEL_MAX and log.employee_id:
            legacy_employee = await self.employee_repo.get_by_id(log.employee_id)
            address = legacy_employee.max_user_id if legacy_employee else None
        if address is None:
            return False

        if isinstance(address, str):
            # В беседе нет личного ФИО, и подстановки там свои. Взять здесь
            # личные значило бы отправить в чат не тот текст, что уехал при
            # отправке: отредактированное сообщение разошлось бы с исходным.
            plan = plan_by_chat_id.get((channel.name, address, getattr(log, "source_row_number", None))) or plan_by_chat_id.get((channel.name, address))
            variables = self._conversation_variables(
                plan.recipient_meta if plan is not None else None
            )
        else:
            plan = plan_by_channel_id.get((channel.name, address, getattr(log, "source_row_number", None))) or plan_by_channel_id.get((channel.name, address))
            if plan is not None:
                variables = self._recipient_variables(
                    full_name=plan.recipient_name,
                    max_user_id=plan.recipient_max_user_id,
                    meta=plan.recipient_meta,
                    channel_name=channel.name,
                )
            elif legacy_employee is not None:
                variables = self._employee_variables(legacy_employee)
            else:
                variables = self._recipient_variables(
                    full_name="",
                    max_user_id=address if channel.name == CHANNEL_MAX else None,
                    meta=None,
                    channel_name=channel.name,
                )
        text = self.template_engine.apply_html(broadcast.content, variables)
        # Клавиатура пересобирается вместе с текстом: правка кнопок должна доехать
        # до каждого получателя с его же подстановками.
        keyboard = self._keyboard_for(broadcast, variables)

        try:
            attachments = await self._channel_attachments(
                channel, broadcast, attachment_cache
            )
            await channel.edit(
                log.max_message_id,
                text,
                chat_id=address,
                attachments=attachments,
                keyboard=keyboard,
            )
            log.message_edited_at = datetime.now(UTC)
            return True
        except Exception as exc:
            logger.error(
                "Failed to edit sent message for broadcast=%s channel=%s message_id=%s: %s",
                broadcast.id,
                channel.name,
                log.max_message_id,
                exc,
            )
            return False

    @staticmethod
    def _merge_plan_source(
        existing_sources: list[dict[str, object]], source: dict[str, object]
    ) -> None:
        if source not in existing_sources:
            existing_sources.append(source)

    @staticmethod
    def _normalize_target_items(
        target_type: str | None,
        target_ids: list[int] | None,
        targets: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        if targets:
            # One Excel row may address several chats. Limit source rows rather
            # than discarding the additional messengers of those rows.
            imported_chat_rows = {
                target.get("source_row_number")
                for target in targets
                if target.get("type") == TARGET_CONVERSATION
                and target.get("source_row_number") is not None
            }
            ordinary_targets = sum(
                target.get("type") != TARGET_CONVERSATION
                or target.get("source_row_number") is None
                for target in targets
            )
            if len(imported_chat_rows) + ordinary_targets > 1000:
                raise ValueError("В импорте должно быть не более 1000 получателей")
            items: list[dict[str, Any]] = []
            for target in targets:
                ttype = str(target.get("type", ""))
                ids = [int(v) for v in (target.get("ids") or [])]
                if ttype in _IDLESS_TARGET_TYPES:
                    items.append({"type": ttype, "ids": []})
                elif ids:
                    item: dict[str, Any] = {"type": ttype, "ids": ids}
                    if target.get("recipient_variables") is not None:
                        item["recipient_variables"] = target.get("recipient_variables")
                    if target.get("source_row_number") is not None:
                        item["source_row_number"] = target["source_row_number"]
                    items.append(item)
            return items
        return [{"type": str(target_type or ""), "ids": list(target_ids or [])}]

    def _validate_target_items(self, items: list[dict[str, Any]]) -> None:
        if not items:
            raise ValueError("Не выбраны получатели рассылки")
        conversation_rows: set[tuple[int, int | None]] = set()
        for item in items:
            self._ensure_known_target(item["type"])
            if item["type"] not in _IDLESS_TARGET_TYPES:
                self._ensure_target_ids_selected(item["type"], item["ids"])
            row_number = item.get("source_row_number")
            if row_number is not None:
                if (
                    item["type"] != TARGET_CONVERSATION
                    or len(item["ids"]) != 1
                    or not isinstance(row_number, int)
                    or isinstance(row_number, bool)
                    or row_number <= 0
                ):
                    raise ValueError("Номер строки Excel допустим только для одного чата")
            if item["type"] == TARGET_CONVERSATION:
                for target_id in item["ids"]:
                    key = (target_id, row_number)
                    if key in conversation_rows:
                        raise ValueError("Один чат нельзя указывать в рассылке несколько раз")
                    conversation_rows.add(key)
            if "recipient_variables" in item:
                if item["type"] in _IDLESS_TARGET_TYPES or len(item["ids"]) != 1:
                    raise ValueError(
                        "Один объект с переменными должен содержать ровно одного получателя"
                    )
                self._normalize_custom_variables(item["recipient_variables"])

    @staticmethod
    def _items_for_resolve(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Оставляет только то, что users-service умеет разворачивать в людей."""
        resolve_items: list[dict[str, Any]] = []
        for item in items:
            if item["type"] in _CHAT_TARGET_TYPES | _ENTRANT_TARGET_TYPES:
                continue
            if item["type"] in _BULK_TARGET_TYPES:
                resolve_items.append({"type": item["type"]})
            else:
                resolve_items.append({"type": item["type"], "ids": item.get("ids", [])})
        return resolve_items

    async def _write_target_rows(
        self,
        broadcast_id: int,
        items: list[dict[str, Any]],
        recipient_variables: list[dict[str, Any]] | None = None,
        existing_variables: dict[tuple[str, int, int | None], dict[str, str]]
        | None = None,
    ) -> None:
        # Обычно у профиля одна запись значений. Режим повторов Excel-импорта
        # даёт несколько строк с одним и тем же `profile_id` — их держим по
        # порядку и раздаём тем же по счёту вхождениям `target_id` в
        # `item["ids"]`: так вторая строка про Иванова становится второй целью
        # Иванова, а не перезаписывает первую.
        new_pool: dict[int, list[dict[str, Any]]] = {}
        for entry in recipient_variables or []:
            new_pool.setdefault(int(entry["profile_id"]), []).append(entry)

        existing_pool: dict[tuple[str, int], list[tuple[int | None, dict[str, str]]]] = {}
        for (ttype, tid, row_number), values in (existing_variables or {}).items():
            existing_pool.setdefault((ttype, tid), []).append((row_number, values))

        for item in items:
            if item["type"] in _IDLESS_TARGET_TYPES:
                await self.broadcast_repo.add_target(broadcast_id, item["type"], 0)
                continue
            consumed: dict[int, int] = {}
            for target_id in item["ids"]:
                if "recipient_variables" in item or item.get("source_row_number") is not None:
                    # Ручной выбор одной цели: значения зафиксированы на самом
                    # target-объекте, а не в общем списке recipient_variables.
                    nested = self._normalize_custom_variables(
                        item.get("recipient_variables", {})
                    )
                    await self.broadcast_repo.add_target(
                        broadcast_id, item["type"], target_id, nested,
                        source_row_number=item.get("source_row_number"),
                    )
                    continue
                index = consumed.get(target_id, 0)
                consumed[target_id] = index + 1
                pool = (
                    new_pool.get(target_id) if item["type"] == TARGET_PERSON else None
                )
                if pool is not None and index < len(pool):
                    entry = pool[index]
                    await self.broadcast_repo.add_target(
                        broadcast_id,
                        item["type"],
                        target_id,
                        entry["values"],
                        source_row_number=entry.get("source_row_number"),
                    )
                    continue
                fallback = existing_pool.get((item["type"], target_id))
                if fallback is not None and index < len(fallback):
                    row_number, values = fallback[index]
                    await self.broadcast_repo.add_target(
                        broadcast_id,
                        item["type"],
                        target_id,
                        values,
                        source_row_number=row_number,
                    )
                    continue
                await self.broadcast_repo.add_target(
                    broadcast_id, item["type"], target_id, None
                )

    @staticmethod
    def _normalize_custom_variables(values: Any) -> dict[str, str]:
        if not isinstance(values, dict) or len(values) > 50:
            raise ValueError("Для получателя допустимо не более 50 переменных")
        clean: dict[str, str] = {}
        for raw_key, raw_value in values.items():
            key = str(raw_key)
            if not key.isidentifier() or len(key) > 64:
                raise ValueError(f"Некорректное имя плейсхолдера: {key!r}")
            if key in _SYSTEM_PLACEHOLDERS:
                raise ValueError(
                    f"Системный плейсхолдер {key!r} нельзя передавать как пользовательский"
                )
            value = "" if raw_value is None else str(raw_value)
            if len(value) > 2000:
                raise ValueError(f"Значение плейсхолдера {key!r} слишком длинное")
            clean[key] = value
        return clean

    @staticmethod
    def _normalize_recipient_variables(
        raw_items: list[dict[str, Any]] | None,
        target_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Валидирует значения импорта и отдаёт их построчно.

        Раньше результатом был `dict[profile_id, values]`: вторая запись про
        того же `profile_id` тихо перезаписывала первую — ровно та коллапсация,
        из-за которой повторные строки Excel теряли собственные плейсхолдеры.
        Список сохраняет исходный порядок и количество записей: `_write_target_rows`
        сам решает, сколько целей завести на каждый `profile_id`.
        """
        person_ids = {
            int(profile_id)
            for item in target_items
            if item["type"] == TARGET_PERSON
            for profile_id in item.get("ids", [])
        }
        if len(raw_items or []) > 1000:
            raise ValueError("В импорте должно быть не более 1000 получателей")
        normalized: list[dict[str, Any]] = []
        for item in raw_items or []:
            profile_id = int(item.get("profile_id") or 0)
            if profile_id not in person_ids:
                raise ValueError("Переменные импорта относятся к невыбранному получателю")
            row_number = item.get("source_row_number")
            normalized.append(
                {
                    "profile_id": profile_id,
                    "values": BroadcastService._normalize_custom_variables(
                        item.get("values") or {}
                    ),
                    "source_row_number": (
                        int(row_number) if row_number is not None else None
                    ),
                }
            )
        return normalized

    async def _pin_subdivisions(
        self,
        broadcast_id: int,
        items: list[dict[str, Any]],
        author_subdivision_ids: list[int] | None,
    ) -> None:
        pinned = {int(value) for value in (author_subdivision_ids or [])}
        for item in items:
            if item["type"] == "department":
                pinned.update(int(value) for value in item["ids"])
        await self.broadcast_repo.set_subdivisions(broadcast_id, sorted(pinned))

    async def _repin_subdivisions(
        self, broadcast: Broadcast, items: list[dict[str, Any]]
    ) -> None:
        author_ids = [link.subdivision_id for link in broadcast.subdivision_links]
        if broadcast.author_subdivision_id is not None:
            author_ids.append(broadcast.author_subdivision_id)
        addressed = {
            int(value)
            for item in items
            if item["type"] == "department"
            for value in item["ids"]
        }
        await self.broadcast_repo.set_subdivisions(
            broadcast.id, sorted(set(author_ids) | addressed)
        )

    async def preview_audience(
        self,
        target_type: str = "",
        target_ids: list[int] | None = None,
        actor_id: int | None = None,
        sample_size: int = 25,
        *,
        targets: list[dict[str, Any]] | None = None,
        group_chat_personal_messages: bool = False,
    ) -> dict[str, Any]:
        items = self._normalize_target_items(target_type, target_ids, targets)
        self._validate_target_items(items)
        if group_chat_personal_messages and any(item["type"] == TARGET_CONVERSATION for item in items):
            # Preview uses exactly the same rows as the saved queue. Original
            # conversation targets stay unchanged, including Excel snapshots.
            preview_broadcast = Broadcast(
                id=0, created_by_id=actor_id, send_to_group_chats=False,
                group_chat_personal_messages=True,
                targets=[BroadcastTarget(target_type=item["type"], target_id=value,
                         recipient_variables=item.get("recipient_variables") or {},
                         source_row_number=item.get("source_row_number"))
                         for item in items for value in (item["ids"] or ([0] if item["type"] in _IDLESS_TARGET_TYPES else []))],
            )
            rows = await self._resolve_delivery_plan_rows(preview_broadcast)
            deliverable = sum(1 for row in rows if row["recipient_type"] != PLAN_RECIPIENT_CONVERSATION
                              or (row["recipient_chat_id"] and row["recipient_meta"].get("bot_status") == CHAT_BOT_ACTIVE))
            return {"summary": {"total": len(rows), "deliverable": deliverable,
                    "undeliverable": len(rows) - deliverable,
                    "conversation_total": sum(row["recipient_type"] == PLAN_RECIPIENT_CONVERSATION for row in rows),
                    "student_total": sum(row["recipient_type"] != PLAN_RECIPIENT_CONVERSATION for row in rows)},
                    "sample": [{"profile_id": row["recipient_profile_id"],
                                "max_user_id": row["recipient_max_user_id"],
                                "telegram_user_id": row["recipient_telegram_user_id"],
                                "full_name": row["recipient_name"],
                                "roles": row["recipient_meta"].get("roles", []),
                                "recipient_type": row["recipient_type"],
                                "channel": row["recipient_meta"].get("channel"),
                                "source_row_number": row.get("source_row_number")}
                               for row in rows]}
        entrants = (
            await self._entrants()
            if any(item["type"] in _ENTRANT_TARGET_TYPES for item in items)
            else []
        )
        resolve_items = self._items_for_resolve(items)
        if self.users_client is None or not resolve_items:
            resolved: dict[str, Any] = {
                "summary": {"total": 0, "deliverable": 0, "undeliverable": 0},
                "recipients": [],
            }
        else:
            resolved = await self.users_client.resolve_audience(
                resolve_items, actor_id=actor_id
            )
        recipients = resolved.get("recipients", [])
        summary = dict(resolved.get("summary") or {})
        if entrants:
            # Абитуриент -- это аккаунт мессенджера, поэтому доставим каждому.
            for key in ("total", "deliverable"):
                summary[key] = int(summary.get(key) or 0) + len(entrants)
            summary.setdefault("undeliverable", 0)
            summary["entrants"] = len(entrants)
        sample = [
            {
                "profile_id": r.get("profile_id"),
                "max_user_id": r.get("max_user_id"),
                "full_name": r.get("full_name"),
                "roles": r.get("roles", []),
            }
            for r in recipients[:sample_size]
        ]
        for entrant in entrants[: max(0, sample_size - len(sample))]:
            sample.append(
                {
                    "profile_id": None,
                    "max_user_id": (
                        entrant.messenger_user_id
                        if entrant.channel == CHANNEL_MAX
                        else None
                    ),
                    "full_name": entrant.messenger_name,
                    "roles": ["Абитуриент"],
                }
            )
        return {"summary": summary, "sample": sample}

    async def _entrants(self) -> list[Entrant]:
        return await EntrantRepository(self.broadcast_repo.session).list_all()

    async def _collect_entrants(
        self,
        broadcast: Broadcast,
        taken: set[tuple[str, int]],
        author_meta: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Строки плана для абитуриентов, если они выбраны аудиторией.

        `taken` -- аккаунты, до которых рассылка уже дошла через профиль: студент,
        отсканировавший QR-код стенда, не должен получить одно сообщение дважды.
        """
        if not any(
            target.target_type in _ENTRANT_TARGET_TYPES for target in broadcast.targets
        ):
            return []
        rows: list[dict[str, Any]] = []
        for entrant in await self._entrants():
            user_id = int(entrant.messenger_user_id)
            if (entrant.channel, user_id) in taken:
                continue
            if entrant.channel == CHANNEL_MAX:
                max_user_id, telegram_user_id = user_id, None
            elif entrant.channel == CHANNEL_TELEGRAM:
                max_user_id, telegram_user_id = None, user_id
            else:
                continue
            key = f"entrant:{entrant.id}"
            rows.append(
                {
                    "broadcast_id": broadcast.id,
                    "recipient_key": key,
                    "recipient_type": "employee",
                    "employee_id": None,
                    "recipient_profile_id": None,
                    "recipient_max_user_id": max_user_id,
                    "recipient_telegram_user_id": telegram_user_id,
                    "recipient_chat_id": None,
                    "conversation_id": None,
                    "recipient_name": entrant.messenger_name,
                    "recipient_address": str(user_id),
                    "source_row_number": None,
                    "recipient_meta": {
                        "kind": PLAN_RECIPIENT_KIND_ENTRANT,
                        "entrant_id": entrant.id,
                        "channel": entrant.channel,
                        "first_name": entrant.first_name,
                        "surname": entrant.last_name,
                        "patronymic": "",
                        "max_display_name": (
                            entrant.messenger_name
                            if entrant.channel == CHANNEL_MAX
                            else ""
                        ),
                        "roles": [],
                        "custom_variables": {},
                        **(author_meta or {}),
                    },
                    "sources": [{"type": TARGET_ALL_ENTRANTS}],
                    "status": "planned",
                    "error": "",
                    "max_message_id": None,
                    "telegram_message_id": None,
                }
            )
        return rows

    @staticmethod
    def _targets_to_audience_items(
        targets: Iterable[BroadcastTarget],
    ) -> list[dict[str, Any]]:
        """Группирует цели рассылки для запроса в users-service."""
        ids_by_type: dict[str, list[int]] = {}
        bulk_types: list[str] = []
        for target in targets:
            ttype = target.target_type
            if ttype in _BULK_TARGET_TYPES:
                if ttype not in bulk_types:
                    bulk_types.append(ttype)
            elif ttype in _ID_TARGET_TYPES:
                ids_by_type.setdefault(ttype, []).append(target.target_id)
        items: list[dict[str, Any]] = [{"type": ttype} for ttype in bulk_types]
        for ttype, ids in ids_by_type.items():
            items.append({"type": ttype, "ids": ids})
        return items

    @staticmethod
    def _explicit_chat_ids(targets: Iterable[BroadcastTarget]) -> list[int]:
        """Чаты, выбранные аудиторией явно."""
        return [
            target.target_id
            for target in targets
            if target.target_type in _CHAT_TARGET_TYPES
        ]

    def _chat_plan_row(
        self,
        broadcast: Broadcast,
        chat: Any,
        sources: list[dict[str, Any]],
        group_lookup: dict[int, dict[str, Any]],
        custom_variables: dict[str, str] | None = None,
        author_meta: dict[str, Any] | None = None,
        source_row_number: int | None = None,
    ) -> dict[str, Any]:
        key = f"chat:{chat.id}"
        if source_row_number is not None:
            key += f":row:{source_row_number}"
        group_id = int(chat.study_group_id) if chat.study_group_id is not None else None
        group = group_lookup.get(group_id) if group_id is not None else None
        curator_context = (group or {}).get("curator_context")
        return {
            "broadcast_id": broadcast.id,
            "recipient_key": key,
            "recipient_type": PLAN_RECIPIENT_CONVERSATION,
            "employee_id": None,
            "recipient_profile_id": None,
            "recipient_max_user_id": None,
            "recipient_telegram_user_id": None,
            "recipient_chat_id": chat.max_chat_id,
            "conversation_id": chat.id,
            "source_row_number": source_row_number,
            "recipient_name": chat.display_name,
            "recipient_address": chat.max_chat_id,
            "recipient_meta": {
                "kind": "chat",
                "channel": str(getattr(chat, "channel", None) or CHANNEL_MAX),
                "bot_status": chat.bot_status,
                "study_group_id": group_id,
                "chat_link": str((group or {}).get("max_chat_link") or ""),
                "group_curator_context": [curator_context]
                if curator_context
                else [],
                "custom_variables": dict(custom_variables or {}),
                # MAX-профиль автора для `{my_max_profile}` — см. `_author_max_meta`.
                **(author_meta or {}),
            },
            "sources": sources,
            "status": "planned",
            "error": "",
            "max_message_id": None,
            "telegram_message_id": None,
        }

    async def chats_by_ids(self, chat_ids: list[int]) -> list[dict[str, Any]]:
        """Снимки бесед по идентификаторам — для проверки области доступа."""
        chats = await ChatRepository(self.broadcast_repo.session).get_by_ids(chat_ids)
        return [serialize_chat(chat) for chat in chats]

    async def _collect_chats(
        self,
        broadcast: Broadcast,
        group_ids: set[int],
        author_meta: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], set[int]]:
        """Беседы рассылки и учебные группы, которые они закрывают.

        Явно выбранные чаты берутся любыми — человек указал их сам и должен
        увидеть внятную ошибку, если бота там нет. Чаты учебных групп
        подставляются только активные: подмена личных сообщений беседой, в
        которую нельзя написать, потеряла бы аудиторию молча.
        """
        chats: dict[int, Any] = {}
        sources: dict[int, list[dict[str, Any]]] = {}
        repo = ChatRepository(self.broadcast_repo.session)

        explicit = self._explicit_chat_ids(broadcast.targets)
        explicit_targets: dict[int, list[BroadcastTarget]] = {}
        for target in broadcast.targets:
            if target.target_type == TARGET_CONVERSATION:
                explicit_targets.setdefault(int(target.target_id), []).append(target)
        for chat in await repo.get_by_ids(explicit):
            chats[chat.id] = chat
            sources.setdefault(chat.id, []).append({"type": TARGET_CONVERSATION})

        covered_groups: set[int] = set()
        if broadcast.send_to_group_chats and group_ids:
            for chat in await repo.get_by_study_group_ids(group_ids):
                chats[chat.id] = chat
                sources.setdefault(chat.id, []).append({"type": TARGET_STUDY_GROUP})
                if chat.study_group_id is not None:
                    covered_groups.add(int(chat.study_group_id))

        linked_group_ids = sorted(
            {
                int(chat.study_group_id)
                for chat in chats.values()
                if chat.study_group_id is not None
            }
        )
        group_lookup = (
            # Автор передаётся ради `{group_students}`: состав группы в контексте
            # приходит только тому, кому этот плейсхолдер положен.
            await self.users_client.get_study_groups(
                linked_group_ids, actor_id=broadcast.created_by_id
            )
            if self.users_client is not None and linked_group_ids
            else {}
        )
        rows = [
            self._chat_plan_row(
                broadcast,
                chat,
                sources.get(chat.id, []),
                group_lookup,
                dict(target.recipient_variables or {}) if target is not None else None,
                author_meta,
                source_row_number=target.source_row_number if target is not None else None,
            )
            for chat in chats.values()
            for target in explicit_targets.get(int(chat.id), [None])
        ]
        return rows, covered_groups

    async def _resolve_delivery_plan_rows(
        self, broadcast: Broadcast, *, resolved_override: list[dict[str, Any]] | None = None,
        actor_id: int | None = None,
        author_meta_override: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        items = self._targets_to_audience_items(broadcast.targets)
        author_meta = (await self._author_max_meta(broadcast)
                       if author_meta_override is None else author_meta_override)
        # Обычно один `BroadcastTarget` на профиль. Режим повторов Excel-импорта
        # в личные сообщения хранит несколько — по одному на строку файла — и
        # ниже на каждый из них заводится своя строка плана, а не одна на
        # профиль.
        person_targets_by_profile: dict[int, list[BroadcastTarget]] = {}
        for target in broadcast.targets:
            if target.target_type == TARGET_PERSON:
                person_targets_by_profile.setdefault(
                    int(target.target_id), []
                ).append(target)
        rows_by_key: dict[str, dict[str, Any]] = {}
        group_ids: set[int] = set()
        group_by_key: dict[str, int | None] = {}

        if items:
            if self.users_client is None:
                raise ValueError(
                    "Сервис пользователей недоступен — "
                    "не удалось определить получателей"
                )

            resolved = ({"recipients": resolved_override} if resolved_override is not None
                        else await self.users_client.resolve_audience(
                            items, actor_id=broadcast.created_by_id))
            for recipient in resolved.get("recipients", []):
                study_group_id = recipient.get("study_group_id")
                if study_group_id is not None:
                    group_ids.add(int(study_group_id))
                group_ids.update(int(value) for value in recipient.get("study_group_ids", []) if value is not None)
                max_user_id = recipient.get("max_user_id")
                telegram_user_id = recipient.get("telegram_user_id")
                if max_user_id is None and telegram_user_id is None:
                    continue
                profile_id = recipient.get("profile_id")
                # `[None]` — обычный получатель без построчных целей: один план
                # на профиль, как и раньше. Несколько записей в
                # `person_targets_by_profile` — режим повторов, и тогда на
                # каждую заводится своя строка плана со своим номером строки
                # Excel и своим снимком плейсхолдеров.
                targets_for_profile = (
                    person_targets_by_profile.get(int(profile_id))
                    if profile_id is not None
                    else None
                ) or [None]
                for person_target in targets_for_profile:
                    row_number = (
                        person_target.source_row_number
                        if person_target is not None
                        else None
                    )
                    custom_variables = (
                        dict(person_target.recipient_variables or {})
                        if person_target is not None
                        else {}
                    )
                    key = (
                        f"profile:{profile_id}"
                        if row_number is None
                        else f"profile:{profile_id}:row:{row_number}"
                    )
                    group_by_key.setdefault(key, study_group_id)
                    rows_by_key.setdefault(
                        key,
                        {
                            "broadcast_id": broadcast.id,
                            "recipient_key": key,
                            "recipient_type": "employee",
                            "employee_id": None,
                            "recipient_profile_id": profile_id,
                            "recipient_max_user_id": max_user_id,
                            "recipient_telegram_user_id": telegram_user_id,
                            "recipient_chat_id": None,
                            "conversation_id": None,
                            "recipient_name": recipient.get("full_name") or "",
                            "recipient_address": str(
                                max_user_id
                                if max_user_id is not None
                                else telegram_user_id
                            ),
                            "source_row_number": row_number,
                            "recipient_meta": {
                                "surname": recipient.get("surname", ""),
                                "first_name": recipient.get("first_name", ""),
                                "patronymic": recipient.get("patronymic", ""),
                                "max_display_name": recipient.get(
                                    "max_display_name", ""
                                ),
                                "roles": recipient.get("roles", []),
                                "kind": recipient.get("kind", ""),
                                "broadcast_student_audience": bool(recipient.get("broadcast_student_audience")),
                                "study_group_id": recipient.get("study_group_id"),
                                # Ссылка на чат учебной группы получателя: она попадает
                                # в план вместе с остальными данными адресата, чтобы
                                # отложенная отправка подставила ту же ссылку, что была
                                # видна при построении плана.
                                "chat_link": recipient.get(
                                    "study_group_chat_link", ""
                                ),
                                # Курируемые группы со ссылками и личная папка
                                # получателя: `{curator_chat_links}` и
                                # `{cloud_folder}`. Как и остальные данные адресата,
                                # они фиксируются в плане, а не спрашиваются при
                                # отправке.
                                "curator_chat_links": recipient.get(
                                    "curator_chat_links", []
                                ),
                                "cloud_folder": recipient.get(
                                    "personal_folder_url", ""
                                ),
                                "group_curator_context": recipient.get(
                                    "group_curator_context", []
                                ),
                                "custom_variables": custom_variables,
                                # MAX-профиль автора для `{my_max_profile}`:
                                # одинаковый у всех строк плана и снятый на
                                # момент его построения.
                                **author_meta,
                            },
                            "sources": [{"type": item["type"]} for item in items],
                            "status": "planned",
                            "error": "",
                            "max_message_id": None,
                            "telegram_message_id": None,
                        },
                    )

        chat_rows, covered_groups = await self._collect_chats(
            broadcast, group_ids, author_meta
        )

        if covered_groups and not broadcast.group_chat_personal_messages:
            # Смысл опции — одно сообщение в беседу *вместо* N личных. Оставить и
            # то и другое значило бы прислать студенту одно и то же дважды.
            rows_by_key = {
                key: row
                for key, row in rows_by_key.items()
                if group_by_key.get(key) not in covered_groups
            }

        # The combined flags add chats to the original personal audience. Do
        # not expand a selected person/Excel row to every student in their group.
        personal_chat_rows = chat_rows if not broadcast.send_to_group_chats else [
            row for row in chat_rows if any(source.get("type") == TARGET_CONVERSATION for source in row.get("sources", []))
        ]
        if broadcast.group_chat_personal_messages and personal_chat_rows:
            for row in await self._group_chat_personal_rows(
                broadcast, personal_chat_rows, actor_id=actor_id, author_meta=author_meta,
            ):
                # A person selected explicitly and via a group is one ordinary
                # delivery. Intentional distinct Excel rows retain their keys.
                existing = rows_by_key.get(row["recipient_key"])
                if existing is not None and (existing.get("recipient_meta", {}).get("custom_variables") or {}) != (row.get("recipient_meta", {}).get("custom_variables") or {}):
                    raise ValueError("У одного получателя разные значения для одной строки рассылки")
                rows_by_key.setdefault(row["recipient_key"], row)

        taken = {
            (channel, int(user_id))
            for row in rows_by_key.values()
            for channel, user_id in (
                (CHANNEL_MAX, row.get("recipient_max_user_id")),
                (CHANNEL_TELEGRAM, row.get("recipient_telegram_user_id")),
            )
            if user_id is not None
        }
        entrant_rows = await self._collect_entrants(broadcast, taken, author_meta)

        rows = list(rows_by_key.values()) + chat_rows + entrant_rows
        if rows:
            if self.users_client is None:
                raise ValueError("Сервис проверки получателей недоступен")
            allowed_rows = []
            for offset in range(0, len(rows), 500):
                batch = rows[offset:offset + 500]
                checks = [{"kind": "conversation" if r["recipient_type"] == PLAN_RECIPIENT_CONVERSATION else
                           "entrant" if (r.get("recipient_meta") or {}).get("kind") == "entrant" else "person",
                           "profile_id": r.get("recipient_profile_id"),
                           "student_audience": bool((r.get("recipient_meta") or {}).get("broadcast_student_audience")),
                           "group_id": (r.get("recipient_meta") or {}).get("study_group_id"),
                           "max_user_id": r.get("recipient_max_user_id"),
                           "telegram_user_id": r.get("recipient_telegram_user_id")} for r in batch]
                decisions = await self.users_client.broadcast_delivery_eligibility(
                    checks, broadcast.created_by_id, system_context=broadcast.created_by_id is None)
                allowed_rows.extend(row for row, decision in zip(batch, decisions) if decision["allowed"])
            rows = allowed_rows
        return sorted(
            rows,
            key=lambda item: (str(item["recipient_type"]), str(item["recipient_name"])),
        )

    async def _group_chat_personal_rows(
        self, broadcast: Broadcast, chat_rows: list[dict[str, Any]], *, actor_id: int | None = None,
        author_meta: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        group_rows: dict[int, dict[int | None, dict[str, str]]] = {}
        for row in chat_rows:
            group_id = row["recipient_meta"].get("study_group_id")
            if group_id is None:
                continue
            variables = dict(row["recipient_meta"].get("custom_variables") or {})
            variants = group_rows.setdefault(int(group_id), {})
            row_number = row.get("source_row_number")
            if row_number in variants and variants[row_number] != variables:
                raise ValueError("У чатов одной группы разные значения для одной строки рассылки")
            variants[row_number] = variables
        if not group_rows:
            return []
        if self.users_client is None:
            raise ValueError("Сервис пользователей недоступен — не удалось определить студентов групп")
        effective_actor = actor_id if actor_id is not None else broadcast.created_by_id
        if effective_actor is None:
            raise ValueError("Не удалось определить автора рассылки студентам групп")
        items = [{"type": TARGET_STUDY_GROUP, "ids": sorted(group_rows)}]
        rejected = await self.users_client.audience_scope_violations(items, actor_id=effective_actor)
        if rejected:
            raise ValueError("Учебная группа вне области доступа для личных сообщений: " + ", ".join(rejected[:3]))
        resolved = await self.users_client.resolve_audience(
            items, actor_id=effective_actor, students_only=True,
        )
        recipients = [recipient for recipient in resolved.get("recipients", [])
                      if recipient.get("profile_id") is not None
                      and recipient.get("study_group_id") in group_rows]
        targets = [BroadcastTarget(target_type=TARGET_PERSON, target_id=int(recipient["profile_id"]),
                   source_row_number=row_number, recipient_variables=variables)
                   for recipient in recipients
                   for row_number, variables in group_rows[int(recipient["study_group_id"])].items()]
        personal_broadcast = Broadcast(
            id=broadcast.id, created_by_id=broadcast.created_by_id, targets=targets,
            send_to_group_chats=False, group_chat_personal_messages=False,
        )
        rows = await self._resolve_delivery_plan_rows(personal_broadcast, resolved_override=recipients,
                                                       author_meta_override=author_meta)
        for row in rows:
            row["sources"] = [{"type": "group_chat_personal_messages"}]
            row["recipient_meta"]["kind"] = "student"
        return rows

    async def rebuild_delivery_plan(
        self, broadcast_id: int, *, actor_id: int | None = None,
    ) -> list[BroadcastDeliveryPlan]:
        broadcast = await self.broadcast_repo.get_by_id(broadcast_id)
        if not broadcast:
            raise ValueError("Рассылка не найдена")
        rows = await self._resolve_delivery_plan_rows(broadcast, actor_id=actor_id)
        await self.broadcast_repo.clear_delivery_plans(broadcast_id)
        await self.broadcast_repo.add_delivery_plans(rows)
        return await self.broadcast_repo.list_delivery_plans(broadcast_id)

    async def _sync_dispatch_job(self, broadcast_id: int) -> None:
        if self.scheduler is None or not self.scheduler.configured:
            return
        broadcast = await self.broadcast_repo.get_by_id(broadcast_id)
        if not broadcast:
            return

        now = datetime.now(UTC)
        if not broadcast.scheduled_at:
            if broadcast.dispatch_task_id:
                await self.scheduler.revoke(broadcast.dispatch_task_id)
            await self.broadcast_repo.update(
                broadcast,
                dispatch_task_id=None,
                dispatch_error="",
                queued_at=None,
            )
            await self.broadcast_repo.session.commit()
            return

        if broadcast.dispatch_task_id:
            await self.scheduler.revoke(broadcast.dispatch_task_id)

        scheduled_at = self._ensure_utc(broadcast.scheduled_at)
        eta = scheduled_at if scheduled_at and scheduled_at > now else None
        task_id = await self.scheduler.enqueue(broadcast.id, eta=eta)
        kwargs: dict[str, Any] = {
            "dispatch_task_id": task_id,
            "dispatch_error": "",
            "cancelled_at": None,
            "failed_at": None,
        }
        if eta is None:
            kwargs["status"] = "queued"
            kwargs["queued_at"] = now
        else:
            kwargs["status"] = "scheduled"
            kwargs["queued_at"] = None
        await self.broadcast_repo.update(broadcast, **kwargs)
        await self.broadcast_repo.session.commit()

    async def reconcile_dispatch_jobs(self) -> dict[str, int]:
        if self.scheduler is None or not self.scheduler.configured:
            return {"requeued": 0}

        broadcasts = await self.broadcast_repo.list_by_statuses(["scheduled", "queued"])
        requeued = 0
        for broadcast in broadcasts:
            if broadcast.dispatch_task_id and self.scheduler.owns(
                broadcast.dispatch_task_id
            ):
                continue
            await self._sync_dispatch_job(broadcast.id)
            requeued += 1
        return {"requeued": requeued}

    @staticmethod
    def _primary_target_type(targets: Iterable[BroadcastTarget]) -> str:
        """Возвращает основной тип аудитории для журнала действий."""
        rank = {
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
        types = [t.target_type for t in targets]
        if not types:
            return ""
        return max(types, key=lambda t: rank.get(t, 0))

    @staticmethod
    def _single_recipient_name(b: Broadcast) -> str | None:
        """Возвращает имя единственного получателя, если он один."""
        if len(b.delivery_plans) != 1:
            return None
        return b.delivery_plans[0].recipient_name or None

    @staticmethod
    def _content_preview(content: str, limit: int = 140) -> str:
        """Начало текста для колонки списка.

        Целиком контент в список не отдаём: на странице их до 50, а превью хватает,
        чтобы узнать сообщение. Особенно нужно диалогам — у них заголовка обычно нет.
        """
        text = " ".join((content or "").split())
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def _serialize_list_item(
        self, b: Broadcast, summary: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        recipient_name = None
        if summary is None and "delivery_plans" in b.__dict__:
            recipient_name = self._single_recipient_name(b)
        summary = summary or self._empty_delivery_plan_summary()
        recipient_name = summary.get("recipient_name") or recipient_name
        return {
            "id": b.id,
            "title": b.title,
            "content_preview": self._content_preview(b.content),
            "kind": b.kind,
            "recipient_name": recipient_name,
            "status": b.status,
            "scheduled_at": b.scheduled_at.isoformat() if b.scheduled_at else None,
            "sent_at": b.sent_at.isoformat() if b.sent_at else None,
            "queued_at": b.queued_at.isoformat() if b.queued_at else None,
            "created_at": b.created_at.isoformat(),
            "created_by": b.created_by,
            "created_by_id": b.created_by_id,
            "author_subdivision_id": b.author_subdivision_id,
            "author_subdivision_name": b.author_subdivision_name,
            "subdivision_ids": sorted(
                link.subdivision_id for link in b.subdivision_links
            ),
            "target_type": self._primary_target_type(b.targets),
            "send_to_group_chats": b.send_to_group_chats,
            "group_chat_personal_messages": b.group_chat_personal_messages,
            "email_enabled": b.email_enabled,
            "survey_points": b.survey_points,
            "target_summary": _describe_targets(
                [{"type": t.target_type} for t in b.targets]
            ),
            "attachment_type": b.attachment_type,
            "attachment_filename": b.attachment_filename,
            "attachment_content_type": b.attachment_content_type,
            "attachment_size": b.attachment_size,
            "attachment": self.attachments.serialize(b),
            "target_count": int(summary.get("total") or len(b.targets)),
            "log_count": int(summary.get("log_count") or 0),
            "delivery_summary": {
                "total": int(summary.get("total") or 0),
                "employee_total": int(summary.get("employee_total") or 0),
                "conversation_total": int(summary.get("conversation_total") or 0),
                "status_counts": dict(summary.get("status_counts") or {}),
            },
            "recurrence_id": b.recurrence_id,
        }

    async def list(
        self,
        limit: int = 50,
        offset: int = 0,
        *,
        author_id: int | None = None,
        subdivision_id: int | None = None,
        status: str | None = None,
        search: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        kind: str | None = None,
        scope_author_id: int | None = None,
        scope_subdivision_ids: set[int] | None = None,
        cursor_created_at: datetime | None = None,
        cursor_id: int | None = None,
    ) -> dict[str, Any]:
        items = await self.broadcast_repo.list(
            limit=limit,
            offset=offset,
            author_id=author_id,
            subdivision_id=subdivision_id,
            status=status,
            search=search,
            date_from=date_from,
            date_to=date_to,
            kind=kind,
            scope_author_id=scope_author_id,
            scope_subdivision_ids=scope_subdivision_ids,
            cursor_created_at=cursor_created_at,
            cursor_id=cursor_id,
        )
        total = None
        if cursor_created_at is None or cursor_id is None:
            total = await self.broadcast_repo.count(
                author_id=author_id,
                subdivision_id=subdivision_id,
                status=status,
                search=search,
                date_from=date_from,
                date_to=date_to,
                kind=kind,
                scope_author_id=scope_author_id,
                scope_subdivision_ids=scope_subdivision_ids,
            )
        summaries = await self.broadcast_repo.list_summaries([item.id for item in items])
        last = items[-1] if len(items) == limit else None
        return {
            "items": [
                self._serialize_list_item(item, summaries.get(item.id)) for item in items
            ],
            "total": total,
            "next_cursor": (
                {"created_at": last.created_at.isoformat(), "id": last.id}
                if last is not None
                else None
            ),
        }

    async def get(self, broadcast_id: int) -> dict[str, Any] | None:
        b = await self.broadcast_repo.get_by_id(broadcast_id)
        if not b:
            return None
        return {
            "id": b.id,
            "title": b.title,
            "kind": b.kind,
            "recipient_name": self._single_recipient_name(b),
            "content": b.content,
            "status": b.status,
            "scheduled_at": b.scheduled_at.isoformat() if b.scheduled_at else None,
            "sent_at": b.sent_at.isoformat() if b.sent_at else None,
            "queued_at": b.queued_at.isoformat() if b.queued_at else None,
            "cancelled_at": b.cancelled_at.isoformat() if b.cancelled_at else None,
            "failed_at": b.failed_at.isoformat() if b.failed_at else None,
            "created_at": b.created_at.isoformat(),
            "created_by": b.created_by,
            "created_by_id": b.created_by_id,
            "author_subdivision_id": b.author_subdivision_id,
            "author_subdivision_name": b.author_subdivision_name,
            "subdivision_ids": sorted(
                link.subdivision_id for link in b.subdivision_links
            ),
            "target_type": self._primary_target_type(b.targets),
            "send_to_group_chats": b.send_to_group_chats,
            "group_chat_personal_messages": b.group_chat_personal_messages,
            "email_enabled": b.email_enabled,
            "survey_points": b.survey_points,
            "dispatch_task_id": b.dispatch_task_id,
            "dispatch_error": b.dispatch_error,
            "recurrence_id": b.recurrence_id,
            "attachment_type": b.attachment_type,
            "attachment_filename": b.attachment_filename,
            "attachment_content_type": b.attachment_content_type,
            "attachment_size": b.attachment_size,
            "attachment": self.attachments.serialize(b),
            "targets": [
                {
                    "id": t.id,
                    "type": t.target_type,
                    "target_id": t.target_id,
                    "recipient_variables": dict(t.recipient_variables or {}),
                    "source_row_number": t.source_row_number,
                }
                for t in b.targets
            ],
            "buttons": [
                {
                    "id": btn.id,
                    "text": btn.text,
                    "kind": btn.kind,
                    "payload": btn.payload,
                    "url": btn.url,
                    "notification": btn.notification,
                    "reply_text": btn.reply_text,
                    "row": btn.row,
                    "position": btn.position,
                }
                for btn in b.buttons
            ],
            "delivery_summary": self._build_delivery_plan_summary(b.delivery_plans),
        }

    async def create(
        self,
        *,
        title: str,
        content: str,
        scheduled_at: datetime | None,
        target_type: str,
        target_ids: list[int],
        buttons: list[dict[str, Any]],
        created_by: str,
        created_by_id: int | None = None,
        author_subdivision_id: int | None = None,
        author_subdivision_name: str = "",
        author_subdivision_ids: list[int] | None = None,
        targets: list[dict[str, Any]] | None = None,
        recipient_variables: list[dict[str, Any]] | None = None,
        send_to_group_chats: bool = False,
        group_chat_personal_messages: bool = False,
        email_enabled: bool = False,
        survey_points: int | None = None,
        attachment_type: str | None = None,
        attachment_filename: str | None = None,
        attachment_content: bytes | None = None,
        attachment_content_type: str | None = None,
    ) -> dict[str, Any]:
        survey_points = normalize_survey_points(survey_points)
        if survey_points is not None:
            require_survey_buttons(buttons)
        now = datetime.now(UTC)
        normalized_scheduled_at = self._ensure_utc(scheduled_at)
        target_items = self._normalize_target_items(target_type, target_ids, targets)
        self._validate_target_items(target_items)
        variables = self._normalize_recipient_variables(
            recipient_variables, target_items
        )
        status = (
            "scheduled"
            if normalized_scheduled_at and normalized_scheduled_at > now
            else "draft"
        )
        if (
            normalized_scheduled_at
            and normalized_scheduled_at <= now
            and self.scheduler is not None
            and self.scheduler.configured
        ):
            status = "queued"
        broadcast = await self.broadcast_repo.create(
            title=title,
            content=content,
            kind=KIND_BROADCAST,
            status=status,
            scheduled_at=normalized_scheduled_at,
            created_by=created_by,
            created_by_id=created_by_id,
            author_subdivision_id=author_subdivision_id,
            author_subdivision_name=author_subdivision_name,
            send_to_group_chats=bool(send_to_group_chats),
            group_chat_personal_messages=bool(group_chat_personal_messages),
            email_enabled=bool(email_enabled and has_email_actor(created_by_id)),
            email_actor_id=created_by_id if email_enabled and has_email_actor(created_by_id) else None,
            survey_points=survey_points,
        )

        await self._write_target_rows(broadcast.id, target_items, variables)
        await self._pin_subdivisions(broadcast.id, target_items, author_subdivision_ids)

        if buttons:
            await self.broadcast_repo.set_buttons(broadcast.id, buttons)

        if attachment_content is not None:
            if not attachment_type or not attachment_filename:
                raise ValueError("Неполные данные вложения")
            attachment_data = await self.attachments.store(
                broadcast.id,
                attachment_type=attachment_type,
                filename=attachment_filename,
                content=attachment_content,
                content_type=attachment_content_type,
            )
            await self.broadcast_repo.set_attachment(broadcast, **attachment_data)

        await self.rebuild_delivery_plan(broadcast.id)
        await self.broadcast_repo.session.commit()
        await self._sync_dispatch_job(broadcast.id)
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        refreshed = await self.broadcast_repo.get_by_id(broadcast.id)
        return {
            "id": broadcast.id,
            "status": refreshed.status if refreshed else broadcast.status,
        }

    async def duplicate(
        self,
        broadcast_id: int,
        *,
        created_by: str,
        created_by_id: int | None = None,
        author_subdivision_id: int | None = None,
        author_subdivision_name: str = "",
        author_subdivision_ids: list[int] | None = None,
        # Копирующий без права начислять баллы получает обычную рассылку: иначе
        # копия чужого опроса за баллы стала бы обходом этого права.
        keep_survey_points: bool = True,
    ) -> dict[str, Any]:
        source = await self.broadcast_repo.get_by_id(broadcast_id)
        if not source:
            return {"error": "Рассылка не найдена"}

        source_title = (source.title or "").strip()
        copy_title = f"{source_title} (копия)" if source_title else "Копия рассылки"

        # Копия без автора не имеет области доступа: users-service разрешает
        # аудиторию по автору и на `actor_id=None` не отдаёт никого, а копия
        # получается с пустым планом доставки. Поэтому автор либо тот, кто
        # дублирует, либо — когда его нет (планировщик повторов) — автор
        # исходной рассылки.
        if created_by_id is None:
            created_by_id = source.created_by_id
            author_subdivision_id = source.author_subdivision_id
            author_subdivision_name = source.author_subdivision_name or ""
            author_subdivision_ids = [
                link.subdivision_id for link in source.subdivision_links
            ]

        new_broadcast = await self.broadcast_repo.create(
            title=copy_title,
            content=source.content,
            kind=source.kind,
            status="draft",
            scheduled_at=None,
            created_by=created_by,
            created_by_id=created_by_id,
            author_subdivision_id=author_subdivision_id,
            author_subdivision_name=author_subdivision_name,
            send_to_group_chats=source.send_to_group_chats,
            group_chat_personal_messages=source.group_chat_personal_messages,
            email_enabled=bool(source.email_enabled and has_email_actor(created_by_id)),
            email_actor_id=created_by_id if source.email_enabled and has_email_actor(created_by_id) else None,
            survey_points=source.survey_points if keep_survey_points else None,
        )

        for target in source.targets:
            await self.broadcast_repo.add_target(
                new_broadcast.id,
                target.target_type,
                target.target_id,
                dict(target.recipient_variables or {}),
                source_row_number=target.source_row_number,
            )

        # Подразделения копии считаем заново, а не переносим: у нового автора
        # они свои, а адресованные кафедры берутся из тех же целей.
        await self._pin_subdivisions(
            new_broadcast.id,
            self._targets_to_audience_items(source.targets),
            author_subdivision_ids,
        )

        if source.buttons:
            buttons = [
                {
                    "text": button.text,
                    "kind": button.kind,
                    "url": button.url,
                    "notification": button.notification,
                    "reply_text": button.reply_text,
                    "row": button.row,
                    "position": button.position,
                }
                for button in source.buttons
                # Кнопки без подписи остались от рассылок, сохранённых до проверки
                # текста: копия не должна ни падать на них, ни тащить их дальше.
                if (button.text or "").strip()
            ]
            await self.broadcast_repo.set_buttons(new_broadcast.id, buttons)

        if source.attachment_file_id and source.attachment_type:
            if self.files_client is None or not self.files_client.configured:
                raise ValueError("Хранилище вложений не настроено")

            copied = await self.files_client.copy(source.attachment_file_id)
            await self.broadcast_repo.set_attachment(
                new_broadcast,
                attachment_type=source.attachment_type,
                attachment_file_id=int(copied["id"]),
                attachment_object_key=copied.get("object_key"),
                attachment_filename=source.attachment_filename,
                attachment_content_type=source.attachment_content_type,
                attachment_size=source.attachment_size,
                telegram_file_id=None,
            )

        await self.rebuild_delivery_plan(new_broadcast.id)
        await self.broadcast_repo.session.commit()
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        return {"id": new_broadcast.id, "status": "draft"}

    def _broadcast_update_values(
        self,
        *,
        title: str | None | object,
        content: str | None | object,
        scheduled_at: datetime | None | object,
    ) -> dict[str, Any]:
        values: dict[str, Any] = {}
        if title is not _UNSET:
            values["title"] = title
        if content is not _UNSET:
            values["content"] = content
        if scheduled_at is _UNSET:
            return values
        values["scheduled_at"] = scheduled_at
        if scheduled_at is None:
            values.update(status="draft", dispatch_task_id=None, queued_at=None)
            return values
        normalized = self._ensure_utc(scheduled_at)
        values["scheduled_at"] = normalized
        values["status"] = (
            "scheduled" if normalized > datetime.now(UTC) else "queued"
        )
        return values

    async def _replace_update_targets(
        self,
        *,
        broadcast: Any,
        broadcast_id: int,
        target_type: str | None | object,
        target_ids: list[int] | None | object,
        targets: list[dict[str, Any]] | None | object,
        recipient_variables: list[dict[str, Any]] | None | object,
    ) -> None:
        existing_variables = {
            (
                str(target.target_type),
                int(target.target_id),
                target.source_row_number,
            ): dict(target.recipient_variables or {})
            for target in broadcast.targets
            # `source_row_number` тоже сохраняем: у строки режима повторов
            # могут не быть собственных плейсхолдеров (файл был из одного
            # столбца «ФИО»), но её саму как отдельную цель терять нельзя.
            if target.recipient_variables or target.source_row_number is not None
        }
        if targets is not _UNSET:
            target_items = self._normalize_target_items(
                None, None, targets if isinstance(targets, list) else None
            )
            self._validate_target_items(target_items)
            await self.broadcast_repo.clear_targets(broadcast_id)
            variables = (
                self._normalize_recipient_variables(recipient_variables, target_items)
                if recipient_variables is not _UNSET
                else []
            )
            await self._write_target_rows(
                broadcast_id,
                target_items,
                variables,
                existing_variables if recipient_variables is _UNSET else None,
            )
            await self._repin_subdivisions(broadcast, target_items)
            return
        if target_type is _UNSET:
            return

        normalized_type = target_type if isinstance(target_type, str) else None
        self._ensure_known_target(normalized_type)
        new_target_ids = target_ids if isinstance(target_ids, list) else None
        if normalized_type not in _IDLESS_TARGET_TYPES:
            self._ensure_target_ids_selected(str(normalized_type), new_target_ids)
        await self.broadcast_repo.clear_targets(broadcast_id)
        target_items = [
            {"type": str(normalized_type), "ids": list(new_target_ids or [])}
        ]
        variables = (
            self._normalize_recipient_variables(recipient_variables, target_items)
            if recipient_variables is not _UNSET
            else []
        )
        await self._write_target_rows(
            broadcast_id,
            target_items,
            variables,
            existing_variables if recipient_variables is _UNSET else None,
        )

    async def _attachment_update_values(
        self,
        *,
        broadcast: Any,
        broadcast_id: int,
        attachment_type: str | None | object,
        attachment_filename: str | None | object,
        attachment_content: bytes | None | object,
        attachment_content_type: str | None | object,
    ) -> tuple[bool, dict[str, Any]]:
        if attachment_content is _UNSET:
            return False, {}
        if attachment_content is None:
            await self.broadcast_repo.clear_attachment(broadcast)
            return True, {}
        if attachment_type is _UNSET or attachment_filename is _UNSET:
            raise ValueError("Неполные данные вложения")
        values = await self.attachments.store(
            broadcast_id,
            attachment_type=attachment_type
            if isinstance(attachment_type, str)
            else "",
            filename=attachment_filename
            if isinstance(attachment_filename, str)
            else "",
            content=attachment_content,
            content_type=attachment_content_type
            if isinstance(attachment_content_type, str)
            else None,
        )
        return False, values

    async def _delete_replaced_attachment(
        self,
        *,
        previous_file_id: int | None,
        attachment_was_cleared: bool,
        values: dict[str, Any],
    ) -> None:
        replacement_file_id = values.get("attachment_file_id")
        should_delete = previous_file_id and (
            attachment_was_cleared
            or bool(replacement_file_id and replacement_file_id != previous_file_id)
        )
        if not self.files_client or not should_delete:
            return
        retained = await self.broadcast_repo.session.scalar(select(EmailDispatch.id).where(
            EmailDispatch.snapshot["file_id"].as_integer() == previous_file_id
        ).limit(1))
        if retained:
            # Email worker freezes the original file independently of edits to
            # messenger messages. Keep its reference until explicit cleanup.
            return
        try:
            await self.files_client.delete(previous_file_id)
        except Exception as exc:  # pragma: no cover
            logger.warning(
                "Failed to delete previous attachment %s: %s",
                previous_file_id,
                exc,
            )

    async def update(
        self,
        *,
        broadcast_id: int,
        title: str | None | object = _UNSET,
        content: str | None | object = _UNSET,
        scheduled_at: datetime | None | object = _UNSET,
        target_type: str | None | object = _UNSET,
        target_ids: list[int] | None | object = _UNSET,
        targets: list[dict[str, Any]] | None | object = _UNSET,
        recipient_variables: list[dict[str, Any]] | None | object = _UNSET,
        send_to_group_chats: bool | object = _UNSET,
        group_chat_personal_messages: bool | object = _UNSET,
        email_enabled: bool | object = _UNSET,
        survey_points: int | None | object = _UNSET,
        actor_id: int | None = None,
        buttons: list[dict[str, Any]] | None | object = _UNSET,
        attachment_type: str | None | object = _UNSET,
        attachment_filename: str | None | object = _UNSET,
        attachment_content: bytes | None | object = _UNSET,
        attachment_content_type: str | None | object = _UNSET,
    ) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if broadcast.status not in _BROADCAST_EDITABLE_STATUSES:
            raise ValueError("Редактировать можно только неотправленную рассылку")

        previous_attachment_file_id = broadcast.attachment_file_id
        if not has_email_actor(actor_id):
            broadcast.email_enabled, broadcast.email_actor_id = False, None
        else:
            if email_enabled is not _UNSET:
                broadcast.email_enabled = bool(email_enabled)
            broadcast.email_actor_id = actor_id if broadcast.email_enabled else None
        await cancel_pending(self.broadcast_repo.session, broadcast_id, "Рассылка изменена; прежняя почтовая версия отменена")
        if await already_dispatched(self.broadcast_repo.session, broadcast_id):
            # A broadcast has one immutable production email run. Editing a
            # failed messenger run must never silently resend accepted emails.
            # A deliberate new letter uses Duplicate and its new broadcast ID.
            broadcast.email_enabled, broadcast.email_actor_id = False, None
        kwargs = self._broadcast_update_values(
            title=title, content=content, scheduled_at=scheduled_at
        )
        if send_to_group_chats is not _UNSET:
            kwargs["send_to_group_chats"] = bool(send_to_group_chats)
            # Значение читается при пересборке плана, а он строится ниже по этой же
            # функции -- до коммита, поэтому флаг применяем сразу.
            broadcast.send_to_group_chats = bool(send_to_group_chats)
        if group_chat_personal_messages is not _UNSET:
            kwargs["group_chat_personal_messages"] = bool(group_chat_personal_messages)
            broadcast.group_chat_personal_messages = bool(group_chat_personal_messages)
        await self._replace_update_targets(
            broadcast=broadcast,
            broadcast_id=broadcast_id,
            target_type=target_type,
            target_ids=target_ids,
            targets=targets,
            recipient_variables=recipient_variables,
        )
        if survey_points is not _UNSET:
            broadcast.survey_points = normalize_survey_points(survey_points)
        if broadcast.survey_points is not None:
            require_survey_buttons(
                buttons
                if buttons is not _UNSET
                else [{"kind": button.kind} for button in broadcast.buttons]
            )
        if buttons is not _UNSET:
            await self.broadcast_repo.set_buttons(broadcast_id, buttons)
        attachment_was_cleared, attachment_values = (
            await self._attachment_update_values(
                broadcast=broadcast,
                broadcast_id=broadcast_id,
                attachment_type=attachment_type,
                attachment_filename=attachment_filename,
                attachment_content=attachment_content,
                attachment_content_type=attachment_content_type,
            )
        )
        kwargs.update(attachment_values)

        if kwargs:
            await self.broadcast_repo.update(broadcast, **kwargs)

        await self.rebuild_delivery_plan(broadcast_id, actor_id=actor_id)
        await self.broadcast_repo.session.commit()
        await self._delete_replaced_attachment(
            previous_file_id=previous_attachment_file_id,
            attachment_was_cleared=attachment_was_cleared,
            values=attachment_values,
        )
        await self._sync_dispatch_job(broadcast_id)
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        refreshed = await self.broadcast_repo.get_by_id(broadcast_id)
        return {
            "id": broadcast_id,
            "status": refreshed.status if refreshed else broadcast.status,
        }

    async def delivery_plan(self, broadcast_id: int) -> dict[str, Any]:
        """Возвращает план доставки рассылки."""
        plans = await self.broadcast_repo.list_delivery_plans(broadcast_id)
        return {
            "items": [self._serialize_delivery_plan_item(plan) for plan in plans],
            "summary": self._build_delivery_plan_summary(plans),
        }

    async def queue_send(self, broadcast_id: int, *, actor_id: int | None = None) -> dict[str, Any]:
        """Ставит рассылку в очередь отправки."""
        if self.scheduler is None or not self.scheduler.configured:
            raise ValueError("Планировщик рассылок не настроен")

        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if broadcast.status not in _BROADCAST_QUEUEABLE_STATUSES:
            raise ValueError("Эту рассылку больше нельзя отправить")

        # Record the actual sender account. Current permissions and exact
        # recipient scope are revalidated by users-service before every email.
        if not has_email_actor(actor_id):
            broadcast.email_enabled, broadcast.email_actor_id = False, None
            await cancel_pending(self.broadcast_repo.session, broadcast_id, "Не определён автор почтовой отправки")
        elif broadcast.email_enabled:
            broadcast.email_actor_id = actor_id

        await self.rebuild_delivery_plan(broadcast_id, actor_id=actor_id)
        plans = await self.broadcast_repo.list_delivery_plans(broadcast_id)
        now = datetime.now(UTC)
        for plan in plans:
            if plan.status in _PLAN_EDITABLE_STATUSES:
                plan.status = "queued"
                plan.queued_at = now
                plan.failed_at = None
                plan.error = ""

        if broadcast.dispatch_task_id:
            await self.scheduler.revoke(broadcast.dispatch_task_id)
        task_id = await self.scheduler.enqueue(broadcast_id)
        await self.broadcast_repo.update(
            broadcast,
            status="queued",
            queued_at=now,
            dispatch_task_id=task_id,
            dispatch_error="",
            cancelled_at=None,
            failed_at=None,
        )
        await self.broadcast_repo.session.commit()
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        return {"id": broadcast_id, "status": "queued", "task_id": task_id}

    async def cancel_scheduled_send(self, broadcast_id: int) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if broadcast.status not in {"scheduled", "queued"}:
            raise ValueError(
                "Отменить можно только запланированную или поставленную в очередь рассылку"
            )
        if self.scheduler and broadcast.dispatch_task_id:
            await self.scheduler.revoke(broadcast.dispatch_task_id)
        now = datetime.now(UTC)
        await self.broadcast_repo.update(
            broadcast,
            status="cancelled",
            cancelled_at=now,
            dispatch_task_id=None,
            queued_at=None,
        )
        plans = await self.broadcast_repo.list_delivery_plans(broadcast_id)
        for plan in plans:
            if plan.status in _PLAN_EDITABLE_STATUSES or plan.status == "queued":
                plan.status = "cancelled"
                plan.error = ""
        await self.broadcast_repo.session.commit()
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        return {"id": broadcast_id, "status": "cancelled"}

    async def logs(self, broadcast_id: int) -> list[dict[str, Any]]:
        """Возвращает журнал отправки рассылки."""
        logs = await self.broadcast_repo.get_logs(broadcast_id)
        return [
            {
                "id": log.id,
                "channel": log.channel,
                "channel_label": channel_label(log.channel),
                "employee_id": log.employee_id,
                "recipient_profile_id": log.recipient_profile_id,
                "recipient_max_user_id": log.recipient_max_user_id,
                "recipient_telegram_user_id": log.recipient_telegram_user_id,
                # Единственный адрес записи, ушедшей в беседу: ни профиля, ни id
                # мессенджера у неё нет, и без него строку журнала не подписать.
                "recipient_chat_id": log.recipient_chat_id,
                # Номер строки Excel режима повторов: без него две доставки
                # одному и тому же человеку выглядят в журнале одинаково, и
                # понять, какая строка файла уехала, а какая упала, нельзя.
                "source_row_number": log.source_row_number,
                "status": log.status,
                # Старые строки могли сохранить технический префикс с именем
                # сервиса и endpoint. На клиент отдаём только detail ответа.
                "error": _delivery_error_detail(log.error),
                "max_message_id": log.max_message_id,
                "message_edited_at": log.message_edited_at.isoformat()
                if log.message_edited_at
                else None,
                "message_revoked_at": log.message_revoked_at.isoformat()
                if log.message_revoked_at
                else None,
                "sent_at": log.sent_at.isoformat(),
            }
            for log in logs
        ]

    async def button_responses(self, broadcast_id: int) -> list[dict[str, Any]]:
        """Возвращает ответы на кнопки рассылки."""
        responses = await self.broadcast_repo.get_button_responses(broadcast_id)
        profile_ids = sorted(
            {
                int(item["recipient_profile_id"])
                for item in responses
                if item.get("recipient_profile_id") is not None
            }
        )
        if not profile_ids or self.users_client is None:
            return responses

        # Локальная таблица сотрудников и план доставки содержат только снимки.
        # Для старых нажатий их может не быть вовсе, хотя profile_id уже сохранён.
        # Одним запросом восстанавливаем ФИО и тип карточки из владельца профилей;
        # недоступность users-service не должна ломать просмотр самой истории.
        try:
            profiles = await self.users_client.get_profiles_scope_info(profile_ids)
        except Exception:
            logger.warning(
                "button response profiles could not be resolved: broadcast_id=%s",
                broadcast_id,
                exc_info=True,
            )
            return responses

        for item in responses:
            profile_id = item.get("recipient_profile_id")
            profile = profiles.get(int(profile_id)) if profile_id is not None else None
            if not profile:
                continue
            if not str(item.get("employee_name") or "").strip():
                full_name = str(profile.get("full_name") or "").strip()
                item["employee_name"] = full_name or None
            kind = str(profile.get("kind") or "").strip().lower()
            if kind == "student":
                item["recipient_kind"] = "student"
            elif kind in {"employee", "staff"}:
                item["recipient_kind"] = "staff"
        return responses

    async def build_export(self, broadcast_id: int, *, actor_id: int | None = None) -> tuple[str, bytes]:
        broadcast = await self.get(broadcast_id)
        if not broadcast:
            raise ValueError("Рассылка не найдена")
        delivery = await self.delivery_plan(broadcast_id)
        recipients = delivery.get("items", [])
        responses = await self.button_responses(broadcast_id)

        # Рассылка целиком по беседам: у адресата нет ни MAX ID, ни Telegram ID,
        # ни вида получателя — эти столбцы на листе были бы колонкой прочерков.
        chat_only = bool(recipients) and all(
            item.get("recipient_type") == PLAN_RECIPIENT_CONVERSATION
            for item in recipients
        )

        summary = broadcast.get("delivery_summary") or {}
        status_counts = summary.get("status_counts") or {}
        buttons = broadcast.get("buttons") or []
        attachment = broadcast.get("attachment_filename")
        if attachment:
            attachment = f"{attachment} ({broadcast.get('attachment_type') or '—'})"

        params_rows: list[list[object]] = [
            ["ID", broadcast.get("id")],
            ["Заголовок", broadcast.get("title") or "—"],
            [
                "Статус",
                _BROADCAST_STATUS_LABELS.get(
                    broadcast.get("status"), broadcast.get("status") or "—"
                ),
            ],
            ["Текст", broadcast.get("content") or "—"],
            ["Целевая аудитория", _describe_targets(broadcast.get("targets") or [])],
            ["Запланирована", _format_moscow(broadcast.get("scheduled_at"))],
            ["В очереди", _format_moscow(broadcast.get("queued_at"))],
            ["Отправлена", _format_moscow(broadcast.get("sent_at"))],
            ["Создана", _format_moscow(broadcast.get("created_at"))],
            ["Создал", broadcast.get("created_by") or "—"],
            ["Вложение", attachment or "—"],
            ["Кнопки", ", ".join(str(btn.get("text") or "") for btn in buttons) or "—"],
            ["Всего получателей", summary.get("total", 0)],
        ]
        # У рассылки по беседам сотрудников нет вовсе, у смешанной есть и те, и
        # другие: показываем только непустые итоги, чтобы лист не врал нулями.
        if not chat_only:
            params_rows.append(["Из них сотрудников", summary.get("employee_total", 0)])
        if summary.get("conversation_total", 0):
            params_rows.append(["Из них чатов", summary.get("conversation_total", 0)])
        params_rows.extend(
            [f"Статус доставки: {status}", count]
            for status, count in status_counts.items()
        )

        # Режим повторов Excel-импорта шлёт по сообщению на строку файла: без
        # её номера одинаковые ФИО в выгрузке неразличимы. У обычной рассылки
        # столбца нет вовсе -- он был бы колонкой прочерков.
        has_source_rows = any(
            item.get("source_row_number") is not None for item in recipients
        )

        def _recipient_row(item: dict[str, Any]) -> list[object]:
            head: list[object] = [item.get("recipient_name") or "—"]
            if has_source_rows:
                head.append(item.get("source_row_number") or "—")
            tail: list[object] = [
                _describe_sources(item.get("sources") or []),
                _DELIVERY_STATUS_LABELS.get(
                    item.get("status"), item.get("status") or "—"
                ),
                item.get("error") or "",
                _format_moscow(item.get("planned_at")),
                _format_moscow(item.get("sent_at")),
            ]
            if chat_only:
                return [*head, *tail]
            return [
                *head,
                item.get("recipient_max_user_id") or "—",
                item.get("recipient_telegram_user_id") or "—",
                "Абитуриент"
                if item.get("recipient_kind") == PLAN_RECIPIENT_KIND_ENTRANT
                else _PLAN_RECIPIENT_TYPE_LABELS.get(
                    item.get("recipient_type"), item.get("recipient_type") or "—"
                ),
                *tail,
            ]

        recipient_rows = [_recipient_row(item) for item in recipients]
        recipient_headers = ["Чат" if chat_only else "Получатель"]
        if has_source_rows:
            recipient_headers.append("Строка Excel")
        if not chat_only:
            recipient_headers += ["MAX ID", "Telegram ID", "Тип"]
        recipient_headers += [
            "Источник",
            "Статус",
            "Ошибка",
            "Запланирован",
            "Отправлено",
        ]

        details = {}
        ids = sorted({int(item["recipient_profile_id"]) for item in responses if item.get("recipient_profile_id")})
        if ids and actor_id and self.users_client is not None:
            details = await self.users_client.profile_export_details(ids, actor_id)
        response_rows = []
        for item in responses:
            pid = item.get("recipient_profile_id")
            person = details.get(int(pid)) if pid else None
            person = person or {}
            group = person.get("study_group") or {}
            groups = person.get("current_study_groups") or [group]
            contacts = person.get("contacts") or []
            def contact(*kinds):
                return "; ".join(dict.fromkeys(str(c.get("value") or "") for c in contacts if c.get("type") in kinds and c.get("value")))
            response_rows.append([
                _format_moscow(item.get("created_at")), item.get("button_text") or "—",
                person.get("full_name") or item.get("employee_name") or "—",
                "Студент" if item.get("recipient_kind")=="student" else "Сотрудник",
                "; ".join(dict.fromkeys(str(g.get("title") or "") for g in groups if g.get("title"))),
                "; ".join(str(v.get("name") or "") for v in person.get("subdivisions",[])) or "; ".join(dict.fromkeys(str(g.get("subdivision_name") or "") for g in groups if g.get("subdivision_name"))),
                contact("phone","mobile"),
                "; ".join(dict.fromkeys(str(c["value"]) for c in contacts if email_kind(c)=="personal" and c.get("value"))),
                "; ".join(dict.fromkeys(str(c["value"]) for c in contacts if email_kind(c)=="work" and c.get("value"))),
                "; ".join(dict.fromkeys(str(g.get("direction_name") or "") for g in groups if g.get("direction_name"))),
                "; ".join(dict.fromkeys(str(g.get("profile_name") or "") for g in groups if g.get("profile_name"))),
                channel_label(item.get("channel") or "max"), item.get("reply_text") or "",
                f"https://irip24.ru/structure/{'students' if item.get('recipient_kind')=='student' else 'employees'}/{pid}" if pid else "",
            ])

        sheets = [
            ("Параметры", ["Параметр", "Значение"], params_rows),
            ("Чаты" if chat_only else "Получатели", recipient_headers, recipient_rows),
            (
                "Нажатия на кнопки",
                ["Время", "Кнопка", "ФИО", "Тип", "Учебные группы", "Подразделение", "Телефон", "Личная почта", "Рабочая почта", "Направление", "Программа", "Канал", "Автоответ", "Профиль"],
                response_rows,
            ),
        ]
        filename = f"broadcast_{broadcast_id}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.xlsx"
        return filename, profile_hyperlinks(build_xlsx(sheets), 3, {f"N{i}": str(row[-1]) for i, row in enumerate(response_rows, start=2) if row[-1]})

    async def delete(self, broadcast_id: int) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if self.scheduler and broadcast.dispatch_task_id:
            await self.scheduler.revoke(broadcast.dispatch_task_id)
        await self.broadcast_repo.delete(broadcast)
        await self.broadcast_repo.session.commit()
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        return {"status": "deleted", "id": broadcast_id}

    async def _author_max_meta(self, broadcast: Broadcast) -> dict[str, Any]:
        """MAX-профиль автора рассылки — значения для `{my_max_profile}`.

        Спрашивается один раз на план и запоминается в нём рядом с остальными
        данными адресата: как и `{chat_link}`, ссылка в отредактированном или
        отложенном сообщении должна остаться той же, что уехала при отправке, —
        даже если автора к тому времени отвязали от MAX. Молчание
        users-service не ломает план: плейсхолдер просто останется пустым, как у
        получателя без привязки.
        """
        if self.users_client is None or broadcast.created_by_id is None:
            return {}
        try:
            resolved = await self.users_client.resolve_audience(
                [{"type": TARGET_PERSON, "ids": [int(broadcast.created_by_id)]}],
                system_context=True,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "broadcast=%s author max profile unavailable", broadcast.id,
                exc_info=True,
            )
            return {}
        author = next(iter(resolved.get("recipients") or []), None)
        if author is None:
            return {}
        return {
            "author_max_user_id": author.get("max_user_id"),
            "author_max_display_name": author.get("max_display_name") or "",
        }

    async def _preview_meta(self, profile_id: int | None) -> dict[str, Any] | None:
        """Данные адресата для тестовой отправки — те же, что в плане доставки.

        Тестовое сообщение автор отправляет себе, и подстановки в нём считаются по
        его собственному профилю: иначе `{chat_link}` в кнопке-ссылке не с чем
        сверить — она просто не приедет, и предпросмотр соврёт про рассылку.
        Молчание users-service предпросмотр не ломает: подстановки останутся
        видимыми, как у получателя без данных.
        """
        if profile_id is None or self.users_client is None:
            return None
        try:
            resolved = await self.users_client.resolve_audience(
                [{"type": TARGET_PERSON, "ids": [int(profile_id)]}],
                system_context=True,
            )
        except Exception:  # noqa: BLE001
            logger.warning("test send preview data unavailable", exc_info=True)
            return None
        recipient = next(iter(resolved.get("recipients") or []), None)
        if recipient is None:
            return None
        return {
            "full_name": recipient.get("full_name") or "",
            "meta": {
                "surname": recipient.get("surname", ""),
                "first_name": recipient.get("first_name", ""),
                "patronymic": recipient.get("patronymic", ""),
                "max_user_id": recipient.get("max_user_id"),
                "max_display_name": recipient.get("max_display_name", ""),
                "roles": recipient.get("roles", []),
                "chat_link": recipient.get("study_group_chat_link", ""),
                "curator_chat_links": recipient.get("curator_chat_links", []),
                "cloud_folder": recipient.get("personal_folder_url", ""),
                "group_curator_context": recipient.get(
                    "group_curator_context", []
                ),
            },
        }

    async def test_send(
        self,
        broadcast_id: int,
        max_user_id: int | None = None,
        *,
        messenger_ids: dict[str, int | None] | None = None,
        profile_id: int | None = None,
    ) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if broadcast.status not in _BROADCAST_EDITABLE_STATUSES:
            raise ValueError(
                "Тестовая отправка недоступна для уже отправляемой или отправленной рассылки"
            )

        ids = dict(messenger_ids or {})
        if max_user_id:
            ids.setdefault(CHANNEL_MAX, max_user_id)
        targets = {name: value for name, value in ids.items() if value}
        email_job = None
        if has_email_actor(profile_id) and broadcast.email_enabled:
            email_job = await capture_dispatch(self, broadcast, test_profile_id=profile_id)
            await self.broadcast_repo.session.commit()
        if not targets and email_job is None:
            raise ValueError("Укажите получателя для тестовой отправки")

        preview = await self._preview_meta(profile_id)
        # `{my_max_profile}` и в предпросмотре указывает на автора рассылки, а не
        # на того, кто нажал «тестовая отправка»: сообщение уедет получателям
        # именно с автором.
        author_meta = await self._author_max_meta(broadcast)
        attachment_cache: dict[str, list[dict[str, Any]] | None] = {}
        results: list[dict[str, Any]] = []
        for channel in self.channels:
            recipient_id = targets.get(channel.name)
            if not recipient_id:
                continue
            variables = self._recipient_variables(
                full_name=(preview or {}).get("full_name", ""),
                max_user_id=(preview or {}).get("meta", {}).get("max_user_id"),
                meta={**((preview or {}).get("meta") or {}), **author_meta},
                channel_name=channel.name,
            )
            text = self.template_engine.apply_html(broadcast.content, variables)
            keyboard = self._keyboard_for(broadcast, variables)
            if self.users_client is None:
                raise ValueError("Сервис проверки получателей недоступен")
            decision = (await self.users_client.broadcast_delivery_eligibility(
                [{"kind": "person", "profile_id": profile_id,
                  "max_user_id": recipient_id if channel.name == CHANNEL_MAX else None,
                  "telegram_user_id": recipient_id if channel.name == CHANNEL_TELEGRAM else None}],
                profile_id or broadcast.created_by_id,
                system_context=profile_id is None and broadcast.created_by_id is None))[0]
            if not decision["allowed"]:
                raise ValueError("Тестовая рассылка пропущена: " + decision["reason"])
            message_id = await self._send_via_channel(
                channel,
                broadcast=broadcast,
                target={"user_id": recipient_id},
                text=text,
                keyboard=keyboard,
                attachment_cache=attachment_cache,
            )
            results.append(
                {
                    "channel": channel.name,
                    "user_id": recipient_id,
                    "message_id": message_id,
                }
            )
        if not results and email_job is None:
            raise ValueError("Укажите получателя для тестовой отправки")
        max_result = next((r for r in results if r["channel"] == CHANNEL_MAX), None)
        return {
            "status": "sent",
            "deliveries": results,
            "email_status": "queued" if email_job else "disabled",
            "max_user_id": max_result["user_id"] if max_result else None,
            "max_message_id": max_result["message_id"] if max_result else None,
        }

    async def _author_may_still_send(self, broadcast: Broadcast) -> tuple[bool, str]:
        """Повторно проверяет права автора непосредственно перед отправкой."""
        if self.users_client is None or broadcast.created_by_id is None:
            return True, ""
        context = await self.users_client.get_authorization_context(
            broadcast.created_by_id
        )
        if not context.get("found"):
            return False, "Автор рассылки не найден — отправка остановлена"
        if not context.get("is_active"):
            return False, "Учётная запись автора отключена — отправка остановлена"
        permissions = set(context.get("permissions") or [])
        may_send = permissions & {
            "broadcasts.create.curated",
            "broadcasts.create.unit",
            "broadcasts.create.global",
            "system.admin",
        }
        if not may_send:
            return False, "У автора отозвано право на рассылки — отправка остановлена"
        return True, ""

    @staticmethod
    def _send_state_error(broadcast: Broadcast) -> dict[str, str] | None:
        messages = {
            "skipped": "Рассылка пропущена по правилам аудитории",
            "sent": "Рассылка уже отправлена",
            "partial_failed": "Рассылка уже отправлена",
            _BROADCAST_REVOKED_STATUS: "Рассылка отозвана",
            "cancelled": "Рассылка отменена",
            "sending": "Рассылка уже отправляется",
        }
        message = messages.get(broadcast.status)
        return {"error": message} if message else None

    async def _refuse_unauthorized_dispatch(
        self, broadcast: Broadcast, reason: str
    ) -> dict[str, str]:
        await self.broadcast_repo.update(
            broadcast,
            status="failed",
            failed_at=datetime.now(UTC),
            dispatch_task_id=None,
            dispatch_error=reason,
        )
        await self.broadcast_repo.session.commit()
        logger.warning(
            "Broadcast %s dispatch refused: %s (author=%s)",
            broadcast.id,
            reason,
            broadcast.created_by_id,
        )
        return {"error": reason, "status": "failed"}

    async def _prepare_dispatch(
        self, broadcast: Broadcast, db: AsyncSession
    ) -> tuple[list[Any], datetime]:
        plans = await self.broadcast_repo.list_delivery_plans(broadcast.id)
        if not plans or broadcast.status in {
            "draft",
            "scheduled",
            "failed",
        }:
            plans = await self.rebuild_delivery_plan(broadcast.id)
        now = datetime.now(UTC)
        await capture_dispatch(self, broadcast)
        await self.broadcast_repo.update(
            broadcast,
            status="sending",
            queued_at=broadcast.queued_at or now,
            dispatch_error="",
            failed_at=None,
        )
        # Блокировка защищает только захват работы. Сетевые обращения к
        # мессенджерам выполняются уже без открытой транзакции PostgreSQL.
        await db.commit()
        return plans, now

    async def _complete_empty_dispatch(
        self, broadcast: Broadcast, db: AsyncSession, sent_at: datetime
    ) -> dict[str, int]:
        await self.broadcast_repo.update(
            broadcast,
            status="sent",
            sent_at=sent_at,
            dispatch_task_id=None,
        )
        details = {"sent": 0, "failed": 0, "total": 0}
        await self.action_log_service.record(
            actor_type="system",
            actor_id=None,
            actor_name="system",
            action="send",
            entity_type="broadcast",
            entity_id=broadcast.id,
            summary=f"Рассылка #{broadcast.id} отправлена (нет получателей)",
            details_json=details,
        )
        await db.commit()
        return details

    async def _record_plan_without_channel(
        self, broadcast: Broadcast, plan: Any
    ) -> None:
        error = "Recipient has no messenger id"
        logger.error(
            "Failed to send broadcast=%s recipient=%s: %s",
            broadcast.id,
            plan.recipient_key,
            error,
        )
        plan.status = "failed"
        plan.failed_at = datetime.now(UTC)
        plan.error = error
        await self.broadcast_repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=plan.employee_id,
            recipient_profile_id=plan.recipient_profile_id,
            recipient_max_user_id=plan.recipient_max_user_id,
            target_type="person",
            target_id=plan.recipient_max_user_id or 0,
            status="failed",
            error=error,
            source_row_number=plan.source_row_number,
        )

    async def _chat_refusal(self, plan: Any) -> str:
        """Почему в эту беседу писать нельзя. Пустая строка — можно."""
        if not plan.recipient_chat_id:
            return "У чата не задан идентификатор беседы"
        if plan.conversation_id is None:
            return ""
        chat = await ChatRepository(self.broadcast_repo.session).get_by_id(
            plan.conversation_id
        )
        if chat is None:
            return "Чат удалён из системы"
        if chat.bot_status != CHAT_BOT_ACTIVE:
            return "Бот не состоит в чате"
        return ""

    async def _check_broadcast_recipient(self, broadcast, plan, channel):
        if self.users_client is None:
            raise RuntimeError("Сервис проверки получателей недоступен")
        meta = plan.recipient_meta or {}
        if plan.recipient_type == PLAN_RECIPIENT_CONVERSATION:
            chat = await ChatRepository(self.broadcast_repo.session).get_by_id(plan.conversation_id) if plan.conversation_id else None
            target = {"kind": "conversation", "group_id": chat.study_group_id if chat else None}
        else:
            target = {"kind": "entrant" if meta.get("kind") == "entrant" else "person",
                      "profile_id": plan.recipient_profile_id,
                      "group_id": meta.get("study_group_id"),
                      "student_audience": bool(meta.get("broadcast_student_audience", any(
                          source.get("type") in {TARGET_ALL_STUDENTS, TARGET_STUDY_GROUP, TARGET_COURSE, TARGET_DIRECTION, "group_chat_personal_messages"}
                          for source in (plan.sources or [])))),
                      "max_user_id": plan.recipient_max_user_id if channel.name == CHANNEL_MAX else None,
                      "telegram_user_id": plan.recipient_telegram_user_id if channel.name == "telegram" else None}
        decision = (await self.users_client.broadcast_delivery_eligibility(
            [target], broadcast.created_by_id, system_context=broadcast.created_by_id is None))[0]
        if not decision["allowed"]:
            raise BroadcastRecipientSuppressed(decision["reason"])

    async def _send_plan_channel(
        self,
        *,
        broadcast: Broadcast,
        plan: Any,
        channel: Any,
        attachment_cache: dict[str, list[dict[str, Any]] | None],
    ) -> tuple[bool, str | None, bool]:
        recipient_id = channel.recipient_id(plan)
        is_chat = plan.recipient_type == PLAN_RECIPIENT_CONVERSATION
        target = channel.target(plan)
        # В беседе нет одного получателя, к которому можно обратиться по имени:
        # подстановки ФИО там превратились бы в чужое обращение ко всей группе.
        variables = (
            self._conversation_variables(plan.recipient_meta)
            if is_chat
            else self._recipient_variables(
                full_name=plan.recipient_name,
                max_user_id=plan.recipient_max_user_id,
                meta=plan.recipient_meta,
                channel_name=channel.name,
            )
        )
        text = self.template_engine.apply_html(broadcast.content, variables)
        keyboard = self._keyboard_for(broadcast, variables)
        log_target_type = PLAN_RECIPIENT_CONVERSATION if is_chat else "person"
        try:
            # Every channel is rechecked independently immediately before its
            # external send. This also protects persisted plans and recurrence.
            await self._check_broadcast_recipient(broadcast, plan, channel)
            message_id = await self._send_via_channel(
                channel,
                broadcast=broadcast,
                target=target,
                text=text,
                keyboard=keyboard,
                attachment_cache=attachment_cache,
            )
            await self.broadcast_repo.add_log(
                broadcast_id=broadcast.id,
                channel=channel.name,
                employee_id=plan.employee_id,
                recipient_profile_id=plan.recipient_profile_id,
                recipient_max_user_id=plan.recipient_max_user_id,
                recipient_telegram_user_id=plan.recipient_telegram_user_id,
                recipient_chat_id=plan.recipient_chat_id,
                target_type=log_target_type,
                target_id=plan.conversation_id if is_chat else recipient_id,
                status="sent",
                max_message_id=message_id,
                source_row_number=plan.source_row_number,
            )
            setattr(plan, channel.plan_message_id_attr, message_id)
            await self._mirror_into_dialog(
                broadcast=broadcast,
                plan=plan,
                channel=channel.name,
                recipient_id=recipient_id,
                text=text,
                message_id=message_id,
            )
            return True, None, False
        except Exception as exc:
            logger.error(
                "Failed to send broadcast=%s recipient=%s channel=%s: %s",
                broadcast.id,
                plan.recipient_key,
                channel.name,
                exc,
            )
            suppressed = isinstance(exc, BroadcastRecipientSuppressed)
            error = str(exc) if suppressed else _delivery_error_detail(exc)
            await self.broadcast_repo.add_log(
                broadcast_id=broadcast.id,
                channel=channel.name,
                employee_id=plan.employee_id,
                recipient_profile_id=plan.recipient_profile_id,
                recipient_max_user_id=plan.recipient_max_user_id,
                recipient_telegram_user_id=plan.recipient_telegram_user_id,
                recipient_chat_id=plan.recipient_chat_id,
                target_type=log_target_type,
                target_id=(plan.conversation_id if is_chat else recipient_id) or 0,
                status="skipped" if suppressed else "failed",
                error=error,
                source_row_number=plan.source_row_number,
            )
            return False, error, suppressed

    async def _send_delivery_plan(
        self,
        *,
        broadcast: Broadcast,
        plan: Any,
        attachment_cache: dict[str, list[dict[str, Any]] | None],
    ) -> bool:
        plan.status = "sending"
        plan.error = ""
        if (
            plan.recipient_type != PLAN_RECIPIENT_CONVERSATION
            and plan.recipient_max_user_id is None
            and plan.employee_id
        ):
            employee = await self.employee_repo.get_by_id(plan.employee_id)
            plan.recipient_max_user_id = employee.max_user_id if employee else None

        if plan.recipient_type == PLAN_RECIPIENT_CONVERSATION:
            refusal = await self._chat_refusal(plan)
            if refusal:
                # Понятная причина вместо кода ошибки MAX: «бота нет в беседе»
                # чинится действием в мессенджере, а не повтором отправки.
                plan.status = "failed"
                plan.error = refusal
                plan.failed_at = datetime.now(UTC)
                await self.broadcast_repo.add_log(
                    broadcast_id=broadcast.id,
                    channel=CHANNEL_MAX,
                    recipient_chat_id=plan.recipient_chat_id,
                    target_type=PLAN_RECIPIENT_CONVERSATION,
                    target_id=plan.conversation_id or 0,
                    status="failed",
                    error=refusal,
                )
                return False

        channels = self.channels.for_plan(plan)
        if not channels:
            await self._record_plan_without_channel(broadcast, plan)
            return False

        results = [
            await self._send_plan_channel(
                broadcast=broadcast,
                plan=plan,
                channel=channel,
                attachment_cache=attachment_cache,
            )
            for channel in channels
        ]
        delivered = any(success for success, _, _ in results)
        plan.error = "; ".join(error for _, error, _ in results if error)
        if delivered:
            plan.status = "sent"
            plan.sent_at = datetime.now(UTC)
            plan.failed_at = None
        elif results and all(suppressed for _, _, suppressed in results):
            plan.status = "skipped"
            plan.failed_at = None
        else:
            plan.status = "failed"
            plan.failed_at = datetime.now(UTC)
        return delivered

    async def _dispatch_plans(
        self,
        *,
        db: AsyncSession,
        broadcast: Broadcast,
        plans: list[Any],
        attachment_cache: dict[str, list[dict[str, Any]] | None],
    ) -> tuple[int, int, bool]:
        sent_count = 0
        failed_count = 0
        for index, plan in enumerate(plans):
            if index and index % 25 == 0:
                await db.commit()
                status = await self.broadcast_repo.status_of(broadcast.id)
                if status in {"cancelled", _BROADCAST_REVOKED_STATUS}:
                    return sent_count, failed_count, True
            delivered = await self._send_delivery_plan(
                broadcast=broadcast,
                plan=plan,
                attachment_cache=attachment_cache,
            )
            sent_count += int(delivered)
            failed_count += int(not delivered and plan.status != "skipped")
        return sent_count, failed_count, False

    async def _finalize_dispatch(
        self,
        *,
        broadcast: Broadcast,
        plans: list[Any],
        sent_count: int,
        failed_count: int,
    ) -> dict[str, int]:
        skipped_count = sum(p.status == "skipped" for p in plans)
        if not sent_count and not failed_count:
            final_status = "skipped"
        elif sent_count and (failed_count or any(p.status == "sent" and p.error for p in plans)):
            final_status = "partial_failed"
        elif failed_count:
            final_status = "failed"
        else:
            final_status = "sent"
        partial_channels = sum(p.status == "sent" and bool(p.error) for p in plans)
        await self.broadcast_repo.update(
            broadcast,
            status=final_status,
            sent_at=datetime.now(UTC) if sent_count else None,
            failed_at=datetime.now(UTC) if failed_count and not sent_count else None,
            dispatch_task_id=None,
            dispatch_error=("Нет разрешённых получателей после проверки правил рассылки" if final_status == "skipped" else
                            f"Для {partial_channels} получателей сообщение доставлено не во все мессенджеры. Причины указаны в истории отправки." if partial_channels else ""),
        )
        details = {
            "sent": sent_count,
            "failed": failed_count,
            "skipped": skipped_count,
            "partial_channels": partial_channels,
            "total": len(plans),
            "employee_total": sum(
                1 for plan in plans if plan.recipient_type == "employee"
            ),
            "conversation_total": sum(
                1 for plan in plans if plan.recipient_type == "conversation"
            ),
        }
        await self.action_log_service.record(
            actor_type="system",
            actor_id=None,
            actor_name="system",
            action="send",
            entity_type="broadcast",
            entity_id=broadcast.id,
            summary=f"Рассылка #{broadcast.id} отправлена",
            details_json=details,
        )
        return {key: details[key] for key in ("sent", "failed", "total")}

    async def send(self, db: AsyncSession, broadcast_id: int) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        state_error = self._send_state_error(broadcast)
        if state_error:
            return state_error

        allowed, reason = await self._author_may_still_send(broadcast)
        if not allowed:
            return await self._refuse_unauthorized_dispatch(broadcast, reason)

        plans, now = await self._prepare_dispatch(broadcast, db)

        if not plans:
            return await self._complete_empty_dispatch(broadcast, db, now)

        # Клавиатура здесь не собирается: подписи и адреса кнопок несут те же
        # подстановки, что и текст, поэтому у каждого адресата она своя.
        attachment_cache: dict[str, list[dict[str, Any]] | None] = {}
        sent_count, failed_count, stopped = await self._dispatch_plans(
            db=db,
            broadcast=broadcast,
            plans=plans,
            attachment_cache=attachment_cache,
        )
        await db.commit()
        current_status = await self.broadcast_repo.status_of(broadcast_id)
        if stopped or current_status in {"cancelled", _BROADCAST_REVOKED_STATUS}:
            return {
                "sent": sent_count,
                "failed": failed_count,
                "total": len(plans),
                "status": current_status or "cancelled",
            }
        return await self._finalize_dispatch(
            broadcast=broadcast,
            plans=plans,
            sent_count=sent_count,
            failed_count=failed_count,
        )

    async def edit_sent_message(
        self,
        *,
        broadcast_id: int,
        actor_id: int | None = None,
        title: str | None | object = _UNSET,
        content: str | None | object = _UNSET,
        buttons: list[dict[str, Any]] | None | object = _UNSET,
        attachment_type: str | None | object = _UNSET,
        attachment_filename: str | None | object = _UNSET,
        attachment_content: bytes | None | object = _UNSET,
        attachment_content_type: str | None | object = _UNSET,
    ) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if broadcast.status not in _BROADCAST_SENT_MESSAGE_STATUSES:
            raise ValueError(
                "Редактировать сообщение можно только у отправленной рассылки"
            )
        # Already submitted email is immutable; editing messenger content
        # never resubmits it or changes its recorded email actor.

        kwargs = self._broadcast_update_values(
            title=title, content=_UNSET, scheduled_at=_UNSET
        )
        if content is not _UNSET:
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Текст рассылки не может быть пустым")
            kwargs["content"] = content
        if buttons is not _UNSET:
            await self.broadcast_repo.set_buttons(broadcast_id, buttons or [])
        _, attachment_values = await self._attachment_update_values(
            broadcast=broadcast,
            broadcast_id=broadcast_id,
            attachment_type=attachment_type,
            attachment_filename=attachment_filename,
            attachment_content=attachment_content,
            attachment_content_type=attachment_content_type,
        )
        kwargs.update(attachment_values)
        if kwargs:
            await self.broadcast_repo.update(broadcast, **kwargs)

        refreshed_broadcast = await self.broadcast_repo.get_by_id(broadcast_id)
        if refreshed_broadcast is None:
            return {"error": "Рассылка не найдена"}

        delivery_logs = await self.broadcast_repo.get_delivery_logs_for_message_actions(
            broadcast_id
        )
        if not delivery_logs:
            raise ValueError("Не найдено отправленных сообщений с сохранённым ID в MAX")

        result = await self._sync_sent_message_content(
            broadcast=refreshed_broadcast, logs=delivery_logs
        )
        await self.broadcast_repo.session.commit()
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        return result

    async def revoke_sent_messages(self, *, broadcast_id: int) -> dict[str, Any]:
        broadcast = await self.broadcast_repo.get_by_id_for_update(broadcast_id)
        if not broadcast:
            return {"error": "Рассылка не найдена"}
        if broadcast.status not in _BROADCAST_SENT_MESSAGE_STATUSES:
            raise ValueError("Отозвать можно только отправленную рассылку")

        delivery_logs = await self.broadcast_repo.get_delivery_logs_for_message_actions(
            broadcast_id
        )
        if not delivery_logs:
            raise ValueError(
                "Не найдено активных отправленных сообщений с сохранённым ID в MAX"
            )

        revoked = 0
        failed = 0
        for log in delivery_logs:
            log_channel = getattr(log, "channel", None) or CHANNEL_MAX
            if not self.channels.has(log_channel):
                logger.warning(
                    "Cannot revoke broadcast=%s message_id=%s: channel %s is not configured",
                    broadcast.id,
                    log.max_message_id,
                    log_channel,
                )
                failed += 1
                continue
            channel = self.channels.get(log_channel)
            try:
                await channel.delete(
                    log.max_message_id, chat_id=channel.log_address(log)
                )
                log.message_revoked_at = datetime.now(UTC)
                revoked += 1
            except Exception as exc:
                logger.error(
                    "Failed to revoke sent message for broadcast=%s channel=%s message_id=%s: %s",
                    broadcast.id,
                    channel.name,
                    log.max_message_id,
                    exc,
                )
                failed += 1

        if failed == 0:
            await self.broadcast_repo.update(
                broadcast,
                status=_BROADCAST_REVOKED_STATUS,
                dispatch_task_id=None,
            )

        await self.broadcast_repo.session.commit()
        await invalidate_cache_namespaces(
            BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )
        return {"revoked": revoked, "failed": failed}


async def send_broadcast(
    db: AsyncSession,
    broadcast_id: int,
    client: MaxClient,
    files_client: FilesClient | None = None,
    channels: ChannelRegistry | None = None,
    dialog_service: Any | None = None,
) -> dict[str, Any]:
    from src.config import get_settings

    settings = get_settings()
    broadcast_repo = BroadcastRepository(db)
    emp_repo = EmployeeRepository(db)
    scheduler = BroadcastScheduler(settings)
    users_client = UsersClient.from_settings(settings)
    service = BroadcastService(
        broadcast_repo,
        emp_repo,
        client,
        files_client,
        scheduler=scheduler,
        users_client=users_client,
        channels=channels,
        dialog_service=dialog_service,
    )
    try:
        result = await service.send(db, broadcast_id)
        await db.commit()
    finally:
        await users_client.close()
    await invalidate_cache_namespaces(
        BROADCASTS_NAMESPACE, LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE
    )
    return result
