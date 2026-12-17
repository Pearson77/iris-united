from __future__ import annotations

import logging
import hashlib
import html
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Broadcast, BroadcastButton, BroadcastButtonResponse, CallbackReply
from src.infrastructure.cache import (
    ACTION_LOGS_NAMESPACE,
    LOGS_NAMESPACE,
    invalidate_cache_namespaces,
)
from src.repositories.action_log_repository import ActionLogRepository
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.action_log_service import ActionLogService
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry
from src.services.max_client import MaxClient
from src.config import get_settings
from src.services.callback_replies import CallbackReplyService
from src.services.users_client import UsersServiceError
from src.services.template_engine import TemplateEngine

logger = logging.getLogger(__name__)

# Автоответ по умолчанию: кнопку часто создают без своего текста, а нажавший должен
# видеть, что клик дошёл. Пустой `reply_text` кнопки означает «текст не задан», а не
# «отвечать не надо».
DEFAULT_BUTTON_REPLY = "Информация принята"


class CallbackHandler:

    def __init__(
        self,
        broadcast_repo: BroadcastRepository,
        employee_repo: EmployeeRepository | None = None,
        client: MaxClient | None = None,
        session: AsyncSession | None = None,
        action_log_service: ActionLogService | None = None,
        channels: ChannelRegistry | None = None,
        users_client: Any = None,
        dialog_service: Any = None,
        proactive_client: Any = None,
    ) -> None:
        self.broadcast_repo = broadcast_repo
        self.employee_repo = employee_repo
        self.client = client
        self.session = session or broadcast_repo.session
        self.action_log_service = action_log_service or ActionLogService(
            ActionLogRepository(self.session)
        )
        self.channels = channels or (
            ChannelRegistry.max_only(client) if client else None
        )
        self.users_client = users_client
        # Нажатие кнопки и автоответ человек видит в мессенджере, поэтому они
        # попадают и в ленту диалога.
        self.dialog_service = dialog_service
        # Опрос за баллы: о нажатии кнопки-ответа узнаёт «Инициативный студент».
        self.proactive_client = proactive_client

    async def _reply_variables(
        self,
        broadcast_id: int,
        user_id: int,
        channel: str,
        clicker: dict[str, Any],
        chat_id: str | None = None,
    ) -> Any:
        """Подстановки для автоответа — те же, что были в самом сообщении.

        Берутся из плана доставки: в нём записано, что этому человеку подставили
        при отправке, включая ссылку на чат его группы и столбцы из Excel. Строки
        плана может не быть (нажали кнопку старой рассылки, план пересчитан) —
        тогда в ответе останется хотя бы ФИО нажавшего.
        """
        id_field = (
            "recipient_telegram_user_id"
            if channel == CHANNEL_TELEGRAM
            else "recipient_max_user_id"
        )
        plan = None
        if chat_id:
            plan = await self.broadcast_repo.get_delivery_plan_for_chat(
                broadcast_id, chat_id, channel=channel,
            )
        if plan is None:
            plan = await self.broadcast_repo.get_delivery_plan_for_recipient(
                broadcast_id, id_field=id_field, user_id=int(user_id)
            )
        if plan is None:
            return TemplateEngine.variables(full_name=clicker.get("full_name") or "")
        meta = plan.recipient_meta or {}
        if plan.recipient_type == "conversation":
            return TemplateEngine.variables(
                full_name=clicker.get("full_name") or "",
                enable_max_profile_link=channel == CHANNEL_MAX,
                chat_link=str(meta.get("chat_link") or ""),
                group_curator_context=meta.get("group_curator_context") or [],
                custom_variables=meta.get("custom_variables") or {},
                author_max_user_id=meta.get("author_max_user_id") or "",
                author_max_display_name=str(
                    meta.get("author_max_display_name") or ""
                ),
            )
        return TemplateEngine.variables(
            full_name=plan.recipient_name or clicker.get("full_name") or "",
            surname=meta.get("surname", ""),
            first_name=meta.get("first_name", ""),
            patronymic=meta.get("patronymic", ""),
            max_user_id=plan.recipient_max_user_id,
            max_display_name=str(meta.get("max_display_name") or ""),
            enable_max_profile_link=channel == CHANNEL_MAX,
            roles=TemplateEngine.resolve_roles(meta.get("roles") or []),
            chat_link=str(meta.get("chat_link") or ""),
            curator_chat_links=TemplateEngine.resolve_curator_chat_links(
                meta.get("curator_chat_links")
            ),
            cloud_folder=str(meta.get("cloud_folder") or ""),
            group_curator_context=meta.get("group_curator_context") or [],
            custom_variables=meta.get("custom_variables") or {},
            author_max_user_id=meta.get("author_max_user_id") or "",
            author_max_display_name=str(meta.get("author_max_display_name") or ""),
        )

    def _client_for(self, channel: str):
        if self.channels is not None and self.channels.has(channel):
            return self.channels.get(channel).client
        return self.client if channel == CHANNEL_MAX else None

    async def process(
        self,
        employee_id: int | None,
        broadcast_id: int,
        button_id: int,
        payload: str,
        actor_name: str = "",
        reply_text: str = "",
        notification: str = "",
        user_max_id: int | None = None,
        callback_id: str | None = None,
        channel: str = CHANNEL_MAX,
        recipient_profile_id: int | None = None,
        button_label: str = "",
        # Беседа, в которой нажали кнопку; пусто -- нажали в личной переписке. На
        # доставку ответа не влияет (он всегда личный), но в журнале «где нажали»
        # видно только отсюда: разбирать нажатие без этого пришлось бы по сырым
        # апдейтам мессенджера.
        source_chat_id: str | None = None,
    ) -> dict[str, Any]:
        await self.action_log_service.record(
            actor_type="employee",
            actor_id=employee_id if employee_id is not None else recipient_profile_id,
            actor_name=actor_name,
            action="click",
            entity_type="broadcast_button",
            entity_id=button_id,
            summary=f"Нажата кнопка рассылки #{broadcast_id}",
            details_json={
                "broadcast_id": broadcast_id,
                "button_id": button_id,
                "payload": payload,
                "channel": channel,
                **({"chat_id": source_chat_id} if source_chat_id else {}),
            },
        )

        response = BroadcastButtonResponse(
            broadcast_id=broadcast_id,
            button_id=button_id,
            employee_id=employee_id,
            recipient_profile_id=recipient_profile_id,
            # То же ФИО, что уходит в журнал действий, -- снимком, а не ссылкой на
            # профиль: карточка рассылки показывает, кто нажал, и не должна ради
            # этого ходить в users-service (см. `BroadcastButtonResponse`).
            recipient_name=(actor_name or "").strip()[:255],
            channel=channel,
            payload=payload,
        )
        # Legacy entry point obeys the same database uniqueness rule.
        try:
            async with self.session.begin_nested():
                self.session.add(response)
                await self.session.flush()
        except IntegrityError:
            reply_text = "Ваш ответ на этот опрос уже учтён ранее. Повторное нажатие не учитывается."
        await self.session.commit()
        await invalidate_cache_namespaces(LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE)

        client = self._client_for(channel)
        # Ответ на нажатие всегда уходит в личную переписку -- в том числе когда
        # кнопку нажали в беседе. Всплывающего окна у бота MAX нет: `POST /answers`
        # с `notification` отвечает `success: true` и не показывает ничего, а в
        # текущей схеме метода этого поля уже и не значится. Значит, ответить одному
        # человеку, а не всей беседе, можно только личным сообщением.
        if client and callback_id:
            await client.answer_callback(callback_id, notification=notification)
        reply = reply_text.strip() or DEFAULT_BUTTON_REPLY
        if client and user_max_id:
            await client.send_message({"user_id": user_max_id}, reply)

        if user_max_id:
            await self._mirror_into_dialog(
                channel=channel,
                user_id=int(user_max_id),
                button_label=button_label,
                reply=reply if client else "",
                broadcast_id=broadcast_id,
                button_id=button_id,
                callback_id=callback_id,
            )

        return {"status": "handled", "payload": payload}

    async def _mirror_into_dialog(
        self,
        *,
        channel: str,
        user_id: int,
        button_label: str,
        reply: str,
        broadcast_id: int,
        button_id: int,
        callback_id: str | None,
    ) -> None:
        """Отмечает нажатие и автоответ в ленте, не мешая обработке нажатия."""
        if self.dialog_service is None:
            return
        # У MAX `callback_id` уникален; без него ключ собирается из кнопки и
        # получателя -- повторное нажатие той же кнопки тогда не задвоится.
        suffix = callback_id or f"{button_id}:{user_id}"
        try:
            await self.dialog_service.record_event(
                channel=channel,
                user_id=user_id,
                text=(
                    f"Нажата кнопка «{button_label}»"
                    if button_label
                    else "Нажата кнопка рассылки"
                ),
                external_key=f"cb:{suffix}",
            )
            if reply:
                await self.dialog_service.record_bot_reply(
                    channel=channel,
                    user_id=user_id,
                    text=reply,
                    external_key=f"cb-reply:{suffix}",
                )
        except Exception:  # noqa: BLE001
            logger.warning("button press not mirrored into the dialog", exc_info=True)

    async def _resolve_clicker(self, user_id: int, channel: str) -> dict[str, Any] | None:
        if self.users_client is None:
            raise UsersServiceError("Проверка регистрации недоступна")
        profile = await self.users_client.get_profile_by_messenger(int(user_id), channel=channel, strict=True)
        if not profile or not profile.get("profile_id"):
            return None
        employee = None
        if channel == CHANNEL_MAX and self.employee_repo is not None:
            employee = await self.employee_repo.get_by_max_user_id(int(user_id))
        return {"employee_id": employee.id if employee else None,
                "profile_id": profile["profile_id"], "full_name": profile.get("full_name") or ""}

    async def handle_webhook(
        self, user_id: int, payload: str, callback_id: str | None = None,
        channel: str = CHANNEL_MAX, chat_id: str | None = None,
        actor_name: str = "", thread_id: int | None = None,
    ) -> dict[str, Any] | None:
        if channel not in (CHANNEL_MAX, CHANNEL_TELEGRAM) or self._client_for(channel) is None:
            return None
        buttons = list(await self.session.scalars(select(BroadcastButton).where(
            BroadcastButton.payload == payload, BroadcastButton.kind == "callback").limit(2)))
        if len(buttons) != 1:
            return None
        button = buttons[0]
        event_key = hashlib.sha256((callback_id or uuid.uuid4().hex).encode()).hexdigest()
        existing = await self.session.scalar(select(CallbackReply).where(
            CallbackReply.channel == channel, CallbackReply.event_key == event_key))
        if existing is not None:
            return {"status": "handled", "duplicate": True, "payload": payload}
        client = self._client_for(channel)
        unavailable = False
        try:
            clicker = await self._resolve_clicker(user_id, channel)
        except UsersServiceError:
            clicker = None
            unavailable = True
        keyboard = None
        broadcast = await self.session.get(Broadcast, button.broadcast_id)
        if broadcast is None:
            return None
        previous_vote = None
        if clicker:
            previous_vote = await self.session.scalar(select(BroadcastButtonResponse.id).where(
                BroadcastButtonResponse.broadcast_id == button.broadcast_id,
                BroadcastButtonResponse.recipient_profile_id == clicker["profile_id"]).limit(1))
        if clicker:
            variables = await self._reply_variables(button.broadcast_id, user_id, channel, clicker, chat_id)
            body = TemplateEngine.apply_html(button.reply_text, variables).strip() or DEFAULT_BUTTON_REPLY
            if previous_vote:
                body = "Ваш ответ на этот опрос уже учтён ранее. Повторное нажатие не учитывается."
            name = html.escape(clicker["full_name"].strip())
            reply = f"{name},\n{body}" if name and not body.startswith(name) else body
        else:
            name = html.escape(" ".join(actor_name.split())[:255])
            prefix = f"{name}, " if name else ""
            if unavailable:
                reply = prefix + "сейчас не удалось проверить регистрацию. Ваш голос пока не учтён. Пожалуйста, попробуйте нажать кнопку немного позже."
            else:
                messenger = "Telegram" if channel == CHANNEL_TELEGRAM else "MAX"
                reply = (prefix + f"ваш аккаунт {messenger} не привязан к профилю на платформе IRIP24.\n\n"
                         "<b>Ваш голос не учтён.</b> Чтобы он был учтён, зарегистрируйтесь: перейдите в личные сообщения бота, "
                         "начните диалог и следуйте инструкциям — выберите роль и введите полное ФИО (фамилию, имя и отчество).\n\n"
                         "После регистрации вернитесь к рассылке и нажмите кнопку ещё раз.")
                settings = get_settings()
                url = settings.telegram_registration_bot_url if channel == CHANNEL_TELEGRAM else settings.max_registration_bot_url
                keyboard = [[{"type": "link", "text": f"Зарегистрироваться в {messenger}", "url": url}]]
        # Preserve configured callback notifications for registered people only.
        if callback_id:
            try:
                note = TemplateEngine.apply(button.notification, variables) if clicker else ""
                await client.answer_callback(callback_id, notification=note)
            except Exception:
                logger.warning("Callback acknowledgement failed", exc_info=True)
        # Debounce rapid new clicks, independently of webhook duplicate detection.
        cutoff = datetime.now(UTC) - timedelta(seconds=5)
        recent = await self.session.scalar(select(CallbackReply.id).where(
            CallbackReply.channel == channel, CallbackReply.user_id == user_id,
            CallbackReply.broadcast_id == button.broadcast_id,
            CallbackReply.chat_id == (chat_id or None), CallbackReply.created_at >= cutoff,
            # Registration/error prompts must never suppress a newly bound vote.
            CallbackReply.profile_id == (clicker["profile_id"] if clicker else None),
        ).limit(1))
        if recent:
            return {"status": "handled", "throttled": True, "payload": payload}
        row = CallbackReply(channel=channel, event_key=event_key, user_id=user_id,
            chat_id=chat_id or None, thread_id=thread_id if chat_id else None,
            profile_id=clicker["profile_id"] if clicker else None,
            broadcast_id=button.broadcast_id, reply_text=reply, keyboard=keyboard,
            survey_points=int(broadcast.survey_points or 0) if clicker else 0,
            survey_title=(broadcast.title or "")[:255],
            award_pending=bool(clicker and broadcast.survey_points))
        try:
            # The unique event key protects against simultaneous duplicate events.
            # The receipt and accepted vote are one transaction.
            self.session.add(row)
            await self.session.flush()
            if clicker:
                vote_recorded = False
                if previous_vote is None:
                    try:
                        async with self.session.begin_nested():
                            self.session.add(BroadcastButtonResponse(broadcast_id=button.broadcast_id,
                                button_id=button.id, employee_id=clicker["employee_id"],
                                recipient_profile_id=clicker["profile_id"], recipient_name=clicker["full_name"][:255],
                                channel=channel, payload=payload))
                            await self.session.flush()
                        vote_recorded = True
                    except IntegrityError:
                        # Another channel or button won the first-vote race.
                        row.reply_text = (html.escape(clicker["full_name"].strip()) + ",\n" if clicker["full_name"].strip() else "") + "Ваш ответ на этот опрос уже учтён ранее. Повторное нажатие не учитывается."
                await self.action_log_service.record(actor_type="employee",
                    actor_id=clicker["employee_id"] or clicker["profile_id"],
                    actor_name=clicker["full_name"], action="click", entity_type="broadcast_button",
                    entity_id=button.id, summary=f"Нажата кнопка рассылки #{button.broadcast_id}",
                    details_json={"broadcast_id":button.broadcast_id, "button_id":button.id,
                                  "payload":payload,"channel":channel,"chat_id":chat_id,"vote_recorded":vote_recorded})
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            return {"status": "handled", "duplicate": True, "payload": payload}
        reply_id = row.id
        if clicker:
            await invalidate_cache_namespaces(LOGS_NAMESPACE, ACTION_LOGS_NAMESPACE)
        delivery = await CallbackReplyService(self.session, self.channels, self.proactive_client).deliver(reply_id)
        if clicker:
            # A group reply is a journal event with an explicit location, not an
            # outgoing private message in the platform's conversation history.
            if chat_id and self.dialog_service is not None:
                try:
                    await self.dialog_service.record_event(channel=channel, user_id=user_id,
                        text=(f"Нажата кнопка «{button.text}» в чате {chat_id}. " +
                              ("Ответ отправлен в этот чат." if delivery and delivery.status == "sent" and delivery.chat_id else
                               "Доставка ответа пока не подтверждена.")),
                        external_key=f"cb:{channel}:{event_key}")
                except Exception:
                    logger.warning("Group callback not mirrored", exc_info=True)
            elif not chat_id and delivery and delivery.status == "done":
                from src.services.callback_replies import bonus_text
                delivered_reply = delivery.reply_text + ("\n\n" + bonus_text(delivery.award_result) if delivery.survey_points else "")
                await self._mirror_into_dialog(channel=channel, user_id=user_id,
                    button_label=button.text, reply=delivered_reply, broadcast_id=button.broadcast_id,
                    button_id=button.id, callback_id=callback_id)
        return {"status": "handled" if clicker else "verification_unavailable" if unavailable else "registration_required", "payload":payload}

    @staticmethod
    async def handle(
        db: AsyncSession,
        employee_id: int,
        broadcast_id: int,
        button_id: int,
        payload: str,
        callback_id: str | None = None,
        client: MaxClient | None = None,
    ) -> dict[str, Any]:
        handler = CallbackHandler(BroadcastRepository(db), client=client, session=db)
        return await handler.process(
            employee_id, broadcast_id, button_id, payload, callback_id=callback_id
        )


async def handle_callback(
    db: AsyncSession,
    employee_id: int,
    broadcast_id: int,
    button_id: int,
    payload: str,
    callback_id: str | None = None,
    client: MaxClient | None = None,
) -> dict[str, Any]:
    handler = CallbackHandler(BroadcastRepository(db), client=client, session=db)
    return await handler.process(
        employee_id, broadcast_id, button_id, payload, callback_id=callback_id
    )
