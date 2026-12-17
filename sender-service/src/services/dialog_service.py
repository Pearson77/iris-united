"""Ведёт отдельную переписку каждого аккаунта MAX/Telegram с ботом.

Профиль собеседника — обновляемые метаданные треда. Привязка, отвязка или перенос
аккаунта к другому профилю меняют ФИО, роль и область доступа, но не историю пары
«канал + идентификатор в мессенджере».

Все точки, где бот что-то пишет человеку или человек пишет боту, сходятся в
`record_message`: он идемпотентен по `external_key`, обновляет агрегаты треда и
публикует событие для SSE.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from src.core.utils import extract_message_id
from src.db.models import (
    DIALOG_COUNTERPART_UNKNOWN,
    DIALOG_DIRECTION_IN,
    DIALOG_DIRECTION_OUT,
    DIALOG_MESSAGE_AUTO,
    DIALOG_MESSAGE_BROADCAST,
    DIALOG_MESSAGE_EVENT,
    DIALOG_MESSAGE_PERSONAL,
    Dialog,
    DialogMessage,
    dialog_key_for_messenger,
)
from src.repositories.dialog_repository import DialogRepository
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry

logger = logging.getLogger(__name__)

# Снимок принадлежности собеседника обновляется лениво: перевод студента в другую
# группу меняет круг тех, кто видит переписку, но не настолько срочно, чтобы ради
# этого ходить в users-service на каждый чих.
SCOPE_TTL_SECONDS = 6 * 3600

PREVIEW_LIMIT = 255


@dataclass(slots=True)
class DialogAttachment:
    """Вложение сообщения в том же виде, в каком его знает служба вложений."""

    attachment_type: str
    attachment_file_id: int | None = None
    attachment_object_key: str | None = None
    attachment_filename: str | None = None
    attachment_content_type: str | None = None
    attachment_size: int | None = None
    telegram_file_id: str | None = None
    # Идентификатор нужен `BroadcastAttachmentService`, который умеет работать с
    # любым носителем полей `attachment_*`.
    id: int = 0

    def as_json(self) -> dict[str, Any]:
        """Снимок вложения для хранения в ленте."""
        return {
            "type": self.attachment_type,
            "file_id": self.attachment_file_id,
            "object_key": self.attachment_object_key,
            "filename": self.attachment_filename,
            "content_type": self.attachment_content_type,
            "size": self.attachment_size,
        }


@dataclass(slots=True)
class SendResult:
    messages: list[DialogMessage] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class DialogSendError(ValueError):
    """Validation failure before any messenger delivery."""


def _preview(text: str) -> str:
    collapsed = " ".join((text or "").split())
    return collapsed[:PREVIEW_LIMIT]


class DialogService:
    def __init__(
        self,
        repo: DialogRepository,
        *,
        users_client: Any | None = None,
        channels: ChannelRegistry | None = None,
        events: Any | None = None,
        attachments: Any | None = None,
    ) -> None:
        self.repo = repo
        self.users_client = users_client
        self.channels = channels
        self.events = events
        self.attachments = attachments

    @property
    def session(self):
        """Возвращает сессию БД, на которой работает репозиторий."""
        return self.repo.session

    # -- треды ------------------------------------------------------------------------

    @staticmethod
    def dialog_channel(dialog: Dialog) -> str:
        """Возвращает единственный канал, которому принадлежит переписка."""
        if dialog.max_user_id is not None:
            return CHANNEL_MAX
        if dialog.telegram_user_id is not None:
            return CHANNEL_TELEGRAM
        return ""

    @staticmethod
    def dialog_user_id(dialog: Dialog) -> int | None:
        """Возвращает неизменный идентификатор аккаунта этой переписки."""
        return dialog.max_user_id or dialog.telegram_user_id

    async def ensure_messenger_dialog(
        self,
        channel: str,
        user_id: int,
        *,
        profile_id: int | None = None,
        full_name: str = "",
        refresh_scope: bool = True,
    ) -> Dialog:
        """Находит или создаёт тред конкретного аккаунта MAX/Telegram.

        Профиль здесь только изменяемые метаданные. Перепривязка того же аккаунта
        к другому профилю обновляет ФИО, роль и область, но не ключ и не историю.
        """
        if channel not in {CHANNEL_MAX, CHANNEL_TELEGRAM} or user_id <= 0:
            raise ValueError("Некорректный аккаунт мессенджера")
        key = dialog_key_for_messenger(channel, user_id)
        dialog = await self.repo.get_by_key(key)
        if dialog is None:
            dialog = await self.repo.create(
                dialog_key=key,
                profile_id=profile_id,
                counterpart_kind=DIALOG_COUNTERPART_UNKNOWN,
                counterpart_name=full_name,
                max_user_id=user_id if channel == CHANNEL_MAX else None,
                telegram_user_id=user_id if channel == CHANNEL_TELEGRAM else None,
                last_channel=channel,
            )
        else:
            detached = dialog.profile_id is not None and profile_id is None
            if profile_id != dialog.profile_id:
                dialog.profile_id = profile_id
                dialog.scope_synced_at = None
            if full_name:
                dialog.counterpart_name = full_name
            # Старые профильные треды могли содержать оба ID. После перехода
            # экземпляр всегда принадлежит ровно одному аккаунту.
            dialog.max_user_id = user_id if channel == CHANNEL_MAX else None
            dialog.telegram_user_id = user_id if channel == CHANNEL_TELEGRAM else None
            dialog.dialog_key = key
            dialog.last_channel = channel
            if detached:
                await self._detach_profile(dialog)
        if refresh_scope and self.scope_is_stale(dialog):
            await self.refresh_scope([dialog])
        return dialog

    async def resolve_by_messenger(
        self, channel: str, user_id: int, *, fallback_name: str = ""
    ) -> Dialog:
        """Находит тред аккаунта и обновляет его текущий связанный профиль."""
        profile = None
        if self.users_client is not None:
            profile = await self.users_client.get_profile_by_messenger(
                user_id, channel=channel
            )
        if profile and profile.get("profile_id"):
            profile_id = int(profile["profile_id"])
            return await self.ensure_messenger_dialog(
                channel,
                user_id,
                profile_id=profile_id,
                full_name=str(profile.get("full_name") or fallback_name),
            )

        dialog = await self.ensure_messenger_dialog(
            channel,
            user_id,
            full_name=fallback_name,
            refresh_scope=False,
        )
        if dialog.profile_id is not None:
            await self._detach_profile(dialog)
        elif fallback_name:
            dialog.counterpart_name = fallback_name
        return dialog

    async def awaiting_admin(self, channel: str, user_id: int) -> bool:
        """Ждёт ли этот человек ответа администратора в своей переписке.

        Тред здесь не заводится: вопрос задаётся о существующем разговоре, и создавать
        ради ответа «нет» пустую запись незачем.
        """
        dialog = await self.repo.get_by_key(dialog_key_for_messenger(channel, user_id))
        return dialog is not None and dialog.admin_help_requested_at is not None

    async def _detach_profile(self, dialog: Dialog) -> None:
        """Убирает изменяемый профильный снимок, сохраняя аккаунт и его ленту."""
        dialog.profile_id = None
        dialog.counterpart_kind = DIALOG_COUNTERPART_UNKNOWN
        dialog.counterpart_role = ""
        dialog.counterpart_role_name = ""
        dialog.study_group_id = None
        dialog.study_group_title = ""
        dialog.scope_synced_at = None
        await self.repo.set_subdivisions(dialog, [])

    async def merge_after_bind(
        self, *, profile_id: int, channel: str, user_id: int
    ) -> None:
        """Обновляет профильный снимок после привязки, не меняя тред аккаунта."""
        await self.ensure_messenger_dialog(
            channel,
            user_id,
            profile_id=profile_id,
        )
        await self.session.commit()

    async def apply_binding_change(
        self,
        *,
        profile_id: int,
        full_name: str,
        channel: str,
        old_user_id: int | None,
        new_user_id: int | None,
    ) -> int:
        """Применяет подтверждённую users-service ручную привязку или отвязку."""
        updated = 0
        if old_user_id is not None and old_user_id != new_user_id:
            old_dialog = await self.repo.get_by_key(
                dialog_key_for_messenger(channel, old_user_id)
            )
            # Уведомления могут прийти не по порядку. Поздняя отвязка старого
            # профиля не должна очистить уже назначенного нового владельца.
            if old_dialog is not None and old_dialog.profile_id == profile_id:
                await self._detach_profile(old_dialog)
                updated += 1
        if new_user_id is not None:
            await self.ensure_messenger_dialog(
                channel,
                new_user_id,
                profile_id=profile_id,
                full_name=full_name,
            )
            updated += 1
        return updated

    # -- снимок принадлежности --------------------------------------------------------

    @staticmethod
    def scope_is_stale(dialog: Dialog) -> bool:
        if dialog.profile_id is None:
            return False
        if dialog.scope_synced_at is None:
            return True
        synced_at = dialog.scope_synced_at
        if synced_at.tzinfo is None:
            synced_at = synced_at.replace(tzinfo=UTC)
        return synced_at < datetime.now(UTC) - timedelta(seconds=SCOPE_TTL_SECONDS)

    async def refresh_scope(self, dialogs: Iterable[Dialog]) -> int:
        """Обновляет снимок группы и подразделений собеседников.

        Недоступность users-service не считается ошибкой вызывающего: диалог
        останется со старым снимком, а следующая попытка его догонит.
        """
        targets = [d for d in dialogs if d.profile_id is not None]
        if not targets or self.users_client is None:
            return 0
        info = await self.users_client.get_profiles_scope_info(
            [d.profile_id for d in targets]
        )
        if not info:
            return 0
        now = datetime.now(UTC)
        updated = 0
        for dialog in targets:
            item = info.get(dialog.profile_id)
            if not item:
                continue
            channel = self.dialog_channel(dialog)
            expected_user_id = self.dialog_user_id(dialog)
            bound_user_id = item.get(
                "max_user_id" if channel == CHANNEL_MAX else "telegram_user_id"
            )
            aliases=item.get('max_user_ids'if channel==CHANNEL_MAX else'telegram_user_ids')
            if isinstance(aliases,list)and all(type(v)is int and v>0 for v in aliases):
                verified_ids=set(aliases)
                if type(bound_user_id)is int and bound_user_id>0:verified_ids.add(bound_user_id)
                binding_verified=expected_user_id in verified_ids
            elif type(bound_user_id)is int and bound_user_id==expected_user_id:
                binding_verified=True
            else:
                # Sender-first rollout can precede alias-array support. A
                # primary mismatch does not prove a verified secondary was
                # removed. Keep the snapshot unchanged; live access fails closed.
                continue
            if expected_user_id is None or not binding_verified:
                await self._detach_profile(dialog)
                updated += 1
                continue
            dialog.counterpart_kind = str(
                item.get("kind") or DIALOG_COUNTERPART_UNKNOWN
            )
            dialog.counterpart_name = str(
                item.get("full_name") or dialog.counterpart_name
            )
            dialog.counterpart_role = str(item.get("role") or "")
            dialog.counterpart_role_name = str(item.get("role_name") or "")
            dialog.study_group_id = item.get("study_group_id")
            dialog.study_group_title = str(item.get("study_group_title") or "")
            dialog.scope_synced_at = now
            await self.repo.set_subdivisions(dialog, item.get("subdivision_ids") or [])
            updated += 1
        return updated

    async def refresh_stale_scopes(
        self, *, batch_size: int = 200, max_batches: int = 50
    ) -> int:
        """Догоняет снимки, устаревшие или не заполненные миграцией.

        Идёт пачками до исчерпания: у перенесённых из рассылок диалогов снимка нет
        вовсе, а без него переписка видна только глобальной области.
        `max_batches` держит проход конечным, чтобы старт сервиса не зависел от
        размера базы.
        """
        older_than = datetime.now(UTC) - timedelta(seconds=SCOPE_TTL_SECONDS)
        total = 0
        for _ in range(max_batches):
            stale = await self.repo.list_stale_scope(
                older_than=older_than, limit=batch_size
            )
            if not stale:
                break
            updated = await self.refresh_scope(stale)
            if not updated:
                # users-service не ответил или не знает этих профилей -- повторный
                # проход даст тот же результат, значит пора остановиться.
                break
            await self.session.commit()
            total += updated
            if len(stale) < batch_size:
                break
        return total

    # -- запись сообщений -------------------------------------------------------------

    async def record_message(
        self,
        dialog: Dialog,
        *,
        direction: str,
        kind: str = DIALOG_MESSAGE_PERSONAL,
        channel: str = CHANNEL_MAX,
        text: str = "",
        attachments: list[dict[str, Any]] | None = None,
        author_profile_id: int | None = None,
        author_name: str = "",
        broadcast_id: int | None = None,
        external_message_id: str | None = None,
        external_key: str | None = None,
        status: str = "sent",
        error: str = "",
        created_at: datetime | None = None,
        commit: bool = True,
    ) -> DialogMessage | None:
        """Пишет сообщение в ленту. Возвращает None, если оно уже записано.

        Вебхук мессенджера и повторная отправка рассылки приходят по несколько раз,
        поэтому дубликаты отсекаются по `external_key`, а не по содержимому.
        """
        if external_key:
            existing = await self.repo.message_by_external_key(external_key)
            if existing is not None:
                return None

        moment = created_at or datetime.now(UTC)
        message = await self.repo.add_message(
            dialog_id=dialog.id,
            direction=direction,
            kind=kind,
            channel=channel,
            text_body=text or "",
            attachments=attachments or [],
            author_profile_id=author_profile_id,
            author_name=author_name,
            broadcast_id=broadcast_id,
            external_message_id=external_message_id,
            external_key=external_key,
            status=status,
            error=error,
            created_at=moment,
        )
        self._apply_to_thread(dialog, message)
        if commit:
            await self.session.commit()
            await self._publish(dialog, message)
        return message

    @staticmethod
    def _apply_to_thread(dialog: Dialog, message: DialogMessage) -> None:
        last_at = dialog.last_message_at
        if last_at is not None and last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=UTC)
        if last_at is None or message.created_at >= last_at:
            dialog.last_message_at = message.created_at
            dialog.last_message_preview = _preview(message.text_body)
            dialog.last_direction = message.direction
        if message.direction == DIALOG_DIRECTION_IN:
            dialog.last_channel = message.channel
            # Кнопки и другие события остаются в истории, но внимания сотрудника
            # требуют только сообщения, которые человек сам отправил боту.
            last_read_at = dialog.last_read_at
            if last_read_at is not None and last_read_at.tzinfo is None:
                last_read_at = last_read_at.replace(tzinfo=UTC)
            if message.kind == DIALOG_MESSAGE_PERSONAL and (
                last_read_at is None or message.created_at > last_read_at
            ):
                dialog.unread_count += 1

    async def _publish(self, dialog: Dialog, message: DialogMessage) -> None:
        if self.events is None:
            return
        await self.events.publish(
            {
                "type": "dialog.message",
                "dialog_id": dialog.id,
                "message_id": message.id,
                "direction": message.direction,
                "kind": message.kind,
                "channel": message.channel,
                "preview": _preview(message.text_body),
                "created_at": message.created_at.isoformat(),
                "counterpart_name": dialog.counterpart_name,
                "counterpart_kind": dialog.counterpart_kind,
                "unread_count": dialog.unread_count,
                "admin_help": dialog.admin_help_requested_at is not None,
                # Поля скоупа: SSE-поток отдаёт событие только тем, чья область
                # видимости покрывает собеседника.
                "study_group_id": dialog.study_group_id,
                "subdivision_ids": dialog.subdivision_ids,
                "profile_id": dialog.profile_id,
            }
        )

    async def record_inbound(
        self,
        *,
        channel: str,
        user_id: int,
        text: str,
        external_message_id: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        sender_name: str = "",
    ) -> DialogMessage | None:
        """Кладёт входящее сообщение в тред человека."""
        dialog = await self.resolve_by_messenger(
            channel, user_id, fallback_name=sender_name
        )
        external_key = (
            f"{channel}:msg:{external_message_id}" if external_message_id else None
        )
        return await self.record_message(
            dialog,
            direction=DIALOG_DIRECTION_IN,
            kind=DIALOG_MESSAGE_PERSONAL,
            channel=channel,
            text=text,
            attachments=attachments,
            external_message_id=external_message_id,
            external_key=external_key,
            status="received",
        )

    async def record_bot_reply(
        self,
        *,
        channel: str,
        user_id: int,
        text: str,
        kind: str = DIALOG_MESSAGE_AUTO,
        external_message_id: str | None = None,
        external_key: str | None = None,
    ) -> DialogMessage | None:
        """Пишет в ленту то, что бот ответил сам: регистрация, ответ на кнопку."""
        dialog = await self.resolve_by_messenger(channel, user_id)
        return await self.record_message(
            dialog,
            direction=DIALOG_DIRECTION_OUT,
            kind=kind,
            channel=channel,
            text=text,
            external_message_id=external_message_id,
            external_key=external_key,
        )

    async def record_event(
        self, *, channel: str, user_id: int, text: str, external_key: str | None = None
    ) -> DialogMessage | None:
        """Отмечает в ленте системное событие — например, нажатие кнопки."""
        dialog = await self.resolve_by_messenger(channel, user_id)
        return await self.record_message(
            dialog,
            direction=DIALOG_DIRECTION_IN,
            kind=DIALOG_MESSAGE_EVENT,
            channel=channel,
            text=text,
            external_key=external_key,
        )

    async def request_admin_help(
        self, *, channel: str, user_id: int, text: str
    ) -> Dialog:
        """Помечает переписку как ждущую администратора и пишет об этом в ленту.

        Отметка и запись в ленте ставятся вместе: по списку видно, где ждут, а по
        самой переписке — когда позвали и что было до этого.
        """
        dialog = await self.resolve_by_messenger(channel, user_id)
        dialog.admin_help_requested_at = datetime.now(UTC)
        await self.record_message(
            dialog,
            direction=DIALOG_DIRECTION_IN,
            kind=DIALOG_MESSAGE_EVENT,
            channel=channel,
            text=text,
        )
        return dialog

    async def record_broadcast_delivery(
        self,
        *,
        channel: str,
        profile_id: int | None,
        user_id: int | None,
        text: str,
        broadcast_id: int,
        plan_id: int,
        author_profile_id: int | None = None,
        author_name: str = "",
        external_message_id: str | None = None,
        recipient_name: str = "",
    ) -> DialogMessage | None:
        """Зеркалит доставленную рассылку в переписку получателя.

        Человек видит её в мессенджере вперемешку с личными сообщениями — лента на
        сайте должна показывать ровно то же самое.

        Идентификатор в мессенджере берётся из плана доставки: рассылка нередко
        заводит тред первой, и без него в новой переписке было бы «нет
        привязанного мессенджера» до первого ответа users-service.
        """
        if user_id is None:
            return None
        if profile_id is None:
            dialog = await self.resolve_by_messenger(
                channel, user_id, fallback_name=recipient_name
            )
        else:
            dialog = await self.ensure_messenger_dialog(
                channel,
                user_id,
                profile_id=profile_id,
                full_name=recipient_name,
            )
        return await self.record_message(
            dialog,
            direction=DIALOG_DIRECTION_OUT,
            kind=DIALOG_MESSAGE_BROADCAST,
            channel=channel,
            text=text,
            author_profile_id=author_profile_id,
            author_name=author_name,
            broadcast_id=broadcast_id,
            external_message_id=external_message_id,
            external_key=f"bcast:{broadcast_id}:{plan_id}:{channel}",
        )

    # -- отправка из веб-интерфейса ---------------------------------------------------

    async def linked_send_info(self, dialog: Dialog, *, student_only: bool = False) -> dict[str, Any] | None:
        """Read current profile bindings; never infer a recipient from a stale thread."""
        if dialog.profile_id is None or self.users_client is None:
            return None
        if student_only:
            from src.services.users_client import current_dialog_scope_info
            info=(await current_dialog_scope_info(self.users_client,[dialog.profile_id])).get(dialog.profile_id)
        else:
            info=(await self.users_client.get_profiles_scope_info([dialog.profile_id])).get(dialog.profile_id)
        if not info:
            return None
        current = self.dialog_channel(dialog)
        bound = info.get("max_user_id" if current == CHANNEL_MAX else "telegram_user_id")
        if student_only:
            aliases=info.get(current+'_user_ids')
            verified={v for v in [bound,*(aliases if isinstance(aliases,list)else[])]if type(v)is int and v>0}
            if self.dialog_user_id(dialog)not in verified:return None
        elif type(bound) is not int or bound != self.dialog_user_id(dialog):
            return None
        return info

    async def send_options(self, dialog: Dialog) -> list[str]:
        info = await self.linked_send_info(dialog)
        if info is None:
            return [c.name for c in self.channels_for(dialog)]
        return [name for name in (CHANNEL_MAX, CHANNEL_TELEGRAM)
                if self.channels and self.channels.has(name)
                and type(info.get(f"{name}_user_id")) is int and info[f"{name}_user_id"] > 0]

    async def prepare_send_targets(self, dialog: Dialog, requested: list[str] | None, *, can_write: Any, student_only: bool = False) -> list[Dialog]:
        """Validate every destination before creating threads or sending anything."""
        selected = list(dict.fromkeys(requested)) if requested is not None else None
        if selected is not None and (not selected or any(name not in (CHANNEL_MAX, CHANNEL_TELEGRAM) for name in selected)):
            raise DialogSendError("Некорректный мессенджер")
        current = self.dialog_channel(dialog)
        if dialog.profile_id is None:
            if selected is not None and selected != [current]:
                raise DialogSendError("Для отправки в другой мессенджер нужен привязанный профиль")
            return [dialog]
        info = await self.linked_send_info(dialog,student_only=True)if student_only else await self.linked_send_info(dialog)
        if info is None:
            raise DialogSendError("Не удалось подтвердить актуальные привязки. Обновите диалог перед отправкой")
        if selected is None:
            # Automatic sending uses one fresh binding snapshot, not UI defaults.
            selected = [name for name in (CHANNEL_MAX, CHANNEL_TELEGRAM)
                        if type(info.get(f"{name}_user_id")) is int and info[f"{name}_user_id"] > 0]
        unit=info.get('study_group_subdivision_id')
        scope_units=([unit]if type(unit)is int and unit>0 else[])if student_only else info.get('subdivision_ids')or[]
        if not can_write({"counterpart_kind":info.get("kind"),"study_group_id": info.get("study_group_id"),
                          "subdivision_ids":scope_units}):
            raise DialogSendError("Нет права отправлять сообщения этому профилю")
        recipients = []
        for name in selected:
            user_id = info.get(f"{name}_user_id")
            if type(user_id) is not int or user_id <= 0:
                raise DialogSendError(f"Привязка {name} изменилась. Обновите диалог")
            if not self.channels or not self.channels.has(name):
                raise DialogSendError(f"Канал {name} сейчас не настроен")
            # Confirm ownership in the reverse lookup too, before either send.
            owner = await self.users_client.get_profile_by_messenger(user_id, channel=name)
            allowed_owners={dialog.profile_id,info.get('canonical_profile_id')}if student_only else{dialog.profile_id}
            if not owner or owner.get("profile_id") not in allowed_owners:
                raise DialogSendError(f"Не удалось подтвердить владельца {name}. Обновите диалог")
            recipients.append((name, user_id))
        targets = []
        for name, user_id in recipients:
            target = dialog if name == current else await self.ensure_messenger_dialog(
                name, user_id, profile_id=dialog.profile_id,
                full_name=str(info.get("full_name") or dialog.counterpart_name),
            )
            targets.append(target)
        return targets

    def channels_for(self, dialog: Dialog, requested: str | None = None) -> list[Any]:
        """Возвращает единственный канал, которому принадлежит переписка."""
        if self.channels is None:
            return []
        channel_name = self.dialog_channel(dialog)
        if not channel_name or (requested and requested != channel_name):
            return []
        return [channel for channel in self.channels if channel.name == channel_name]

    @staticmethod
    def _recipient_id(dialog: Dialog, channel_name: str) -> int | None:
        if channel_name == CHANNEL_MAX:
            return dialog.max_user_id
        if channel_name == CHANNEL_TELEGRAM:
            return dialog.telegram_user_id
        return None

    async def send_message(
        self,
        dialog: Dialog,
        *,
        text: str,
        author_profile_id: int | None,
        author_name: str,
        channel: str | None = None,
        attachment: DialogAttachment | None = None,
    ) -> SendResult:
        """Отправляет сообщение от лица бота и записывает его в ленту."""
        result = SendResult()
        targets = self.channels_for(dialog, channel)
        if not targets:
            result.errors.append("У получателя нет привязанного мессенджера")
            return result

        for messenger in targets:
            recipient_id = self._recipient_id(dialog, messenger.name)
            try:
                response = await self._deliver(
                    messenger, recipient_id, text, attachment
                )
                # Only successful delivery resolves the request for an administrator.
                dialog.admin_help_requested_at = None
                message = await self.record_message(
                    dialog,
                    direction=DIALOG_DIRECTION_OUT,
                    kind=DIALOG_MESSAGE_PERSONAL,
                    channel=messenger.name,
                    text=text,
                    attachments=[attachment.as_json()] if attachment else None,
                    author_profile_id=author_profile_id,
                    author_name=author_name,
                    external_message_id=extract_message_id(response),
                )
            except Exception as exc:  # noqa: BLE001 -- ошибка канала попадает в ленту
                logger.error(
                    "dialog %s send failed via %s: %s", dialog.id, messenger.name, exc
                )
                result.errors.append(f"{messenger.name}: {exc}")
                message = await self.record_message(
                    dialog,
                    direction=DIALOG_DIRECTION_OUT,
                    kind=DIALOG_MESSAGE_PERSONAL,
                    channel=messenger.name,
                    text=text,
                    attachments=[attachment.as_json()] if attachment else None,
                    author_profile_id=author_profile_id,
                    author_name=author_name,
                    status="failed",
                    error=str(exc),
                )
            if message is not None:
                result.messages.append(message)
        return result

    async def _deliver(
        self,
        messenger: Any,
        recipient_id: int | None,
        text: str,
        attachment: DialogAttachment | None,
    ) -> Any:
        """Отправляет сообщение с учётом того, как канал принимает вложение.

        В MAX файл сначала загружается в мессенджер и уходит токеном. В Telegram
        токена (`file_id`) у нового вложения ещё нет, поэтому первый раз файл
        отправляется телом запроса -- иначе сообщение ушло бы без него.
        """
        if attachment is None or self.attachments is None:
            return await messenger.send(recipient_id, text)

        if messenger.name != CHANNEL_TELEGRAM:
            payloads = await self.attachments.build_max_payloads(attachment)
            return await messenger.send(recipient_id, text, attachments=payloads)

        payloads = self.attachments.build_telegram_payloads(attachment)
        if payloads is not None:
            return await messenger.send(recipient_id, text, attachments=payloads)

        source = await self.attachments.telegram_source(attachment)
        if source is None:
            return await messenger.send(recipient_id, text)
        upload_type, filename, content, content_type = source
        result = await messenger.client.send_with_file(
            {"user_id": recipient_id},
            text,
            attachment_type=upload_type,
            filename=filename,
            content=content,
            content_type=content_type,
        )
        # Повторная отправка того же файла уже пойдёт токеном.
        file_id = result.get("file_id")
        if file_id:
            attachment.telegram_file_id = str(file_id)
        return result.get("responses", result)

    async def mark_read(self, dialog: Dialog, *, actor_id: int | None) -> Dialog:
        """Сбрасывает счётчик непрочитанных.

        Непрочитанное общее на переписку, как в личных сообщениях сообщества:
        прочитал один сотрудник — прочитано для всех, кто её ведёт.
        """
        dialog.unread_count = 0
        dialog.last_read_at = datetime.now(UTC)
        dialog.last_read_by_profile_id = actor_id
        # Вызов администратора гаснет вместе с непрочитанным: переписку открыли, а
        # красная метка нужна ровно до этого момента.
        dialog.admin_help_requested_at = None
        await self.session.commit()
        return dialog

    # -- сериализация -----------------------------------------------------------------

    @staticmethod
    def serialize_dialog(dialog: Dialog) -> dict[str, Any]:
        channel = DialogService.dialog_channel(dialog)
        channels = [channel] if channel else []
        return {
            "id": dialog.id,
            "profile_id": dialog.profile_id,
            "channel": channel,
            "counterpart": {
                "profile_id": dialog.profile_id,
                "name": dialog.counterpart_name,
                "kind": dialog.counterpart_kind,
                "role": dialog.counterpart_role,
                "role_name": dialog.counterpart_role_name,
                "study_group_id": dialog.study_group_id,
                "study_group_title": dialog.study_group_title,
                "is_registered": dialog.profile_id is not None,
            },
            "channels": channels,
            "last_channel": dialog.last_channel,
            "last_message": {
                "preview": dialog.last_message_preview,
                "at": dialog.last_message_at,
                "direction": dialog.last_direction,
            },
            "unread_count": dialog.unread_count,
            "last_read_at": dialog.last_read_at,
            # Красная метка в списке: в переписке позвали администратора и ещё не
            # ответили. Время вызова наружу не отдаём -- показывать его негде.
            "admin_help": dialog.admin_help_requested_at is not None,
            "created_at": dialog.created_at,
        }

    async def author_names(self, messages: Iterable[DialogMessage]) -> dict[int, str]:
        """Полные имена авторов исходящих сообщений.

        В самом сообщении лежит то, чем представилась учётка, — обычно логин: его
        кладёт заголовком api-gateway. Подписывать им ленту нельзя, а держать в
        `dialog_messages` копию ФИО значило бы обновлять её при каждом
        переименовании, поэтому имя запрашивается на чтении — тем же
        `scope-info`, которым обновляется снимок принадлежности собеседника.

        Молчание users-service ленту не ломает: подписью останется логин.
        """
        if self.users_client is None:
            return {}
        ids = sorted({m.author_profile_id for m in messages if m.author_profile_id})
        if not ids:
            return {}
        info = await self.users_client.get_profiles_scope_info(ids)
        return {
            profile_id: str(item.get("full_name") or "")
            for profile_id, item in info.items()
            if item.get("full_name")
        }

    @staticmethod
    def serialize_message(
        message: DialogMessage, author_names: dict[int, str] | None = None
    ) -> dict[str, Any]:
        author_id = message.author_profile_id
        full_name = (author_names or {}).get(author_id) if author_id else None
        return {
            "id": message.id,
            "dialog_id": message.dialog_id,
            "direction": message.direction,
            "kind": message.kind,
            "channel": message.channel,
            "text": message.text_body,
            "attachments": message.attachments or [],
            "author": {
                "profile_id": author_id,
                # `name` -- то, чем представилась учётка; `full_name` -- ФИО из
                # справочника, из которого интерфейс собирает «Фамилия И.О.».
                # Второе поле пустое, если профиля автора уже нет.
                "name": message.author_name,
                "full_name": full_name or "",
            },
            "broadcast_id": message.broadcast_id,
            "status": message.status,
            "error": message.error,
            "created_at": message.created_at,
        }
