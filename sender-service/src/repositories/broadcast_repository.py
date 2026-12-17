from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy import false as sa_false
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.core.utils import is_reserved_callback_payload, normalize_button_url
from src.db.models import (
    Broadcast,
    BroadcastButton,
    BroadcastButtonResponse,
    BroadcastDeliveryPlan,
    BroadcastLog,
    BroadcastSubdivision,
    BroadcastTarget,
    Employee,
)

logger = logging.getLogger(__name__)


class BroadcastRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def scoped_broadcast_ids(
        *,
        scope_author_id: int | None,
        scope_subdivision_ids: set[int] | None,
    ):
        """Подзапрос идентификаторов рассылок в области доступа.

        Вынесен из `_apply_scope_filter`, чтобы ту же область можно было
        приложить к расписаниям: у них своя таблица, но видимость общая.
        """
        return BroadcastRepository._apply_scope_filter(
            select(Broadcast.id),
            scope_author_id=scope_author_id,
            scope_subdivision_ids=scope_subdivision_ids,
        )

    @staticmethod
    def _apply_scope_filter(
        query,
        *,
        scope_author_id: int | None,
        scope_subdivision_ids: set[int] | None,
    ):
        if scope_subdivision_ids is None and scope_author_id is None:
            return query
        clauses = []
        if scope_author_id is not None:
            clauses.append(Broadcast.created_by_id == scope_author_id)
        if scope_subdivision_ids:
            clauses.append(
                Broadcast.id.in_(
                    select(BroadcastSubdivision.broadcast_id).where(
                        BroadcastSubdivision.subdivision_id.in_(
                            sorted(scope_subdivision_ids)
                        )
                    )
                )
            )
        return query.where(or_(*clauses)) if clauses else query.where(sa_false())

    @staticmethod
    def _apply_broadcast_filters(
        query,
        *,
        author_id: int | None,
        subdivision_id: int | None,
        status: str | None,
        search: str | None,
        date_from: datetime | None,
        date_to: datetime | None,
        kind: str | None = None,
        scope_author_id: int | None = None,
        scope_subdivision_ids: set[int] | None = None,
    ):
        if kind:
            query = query.where(Broadcast.kind == kind)
        if author_id is not None:
            query = query.where(Broadcast.created_by_id == author_id)
        if subdivision_id is not None:
            query = query.where(
                Broadcast.id.in_(
                    select(BroadcastSubdivision.broadcast_id).where(
                        BroadcastSubdivision.subdivision_id == subdivision_id
                    )
                )
            )
        query = BroadcastRepository._apply_scope_filter(
            query,
            scope_author_id=scope_author_id,
            scope_subdivision_ids=scope_subdivision_ids,
        )
        if status:
            query = query.where(Broadcast.status == status)
        if search:
            like = f"%{search.strip()}%"
            query = query.where(
                or_(Broadcast.title.ilike(like), Broadcast.content.ilike(like))
            )
        if date_from is not None:
            query = query.where(Broadcast.created_at >= date_from)
        if date_to is not None:
            query = query.where(Broadcast.created_at <= date_to)
        return query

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
    ) -> list[Broadcast]:
        query = self._apply_broadcast_filters(
            select(Broadcast),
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
        if cursor_created_at is not None and cursor_id is not None:
            query = query.where(
                or_(
                    Broadcast.created_at < cursor_created_at,
                    (Broadcast.created_at == cursor_created_at)
                    & (Broadcast.id < cursor_id),
                )
            )
            offset = 0
        result = await self.session.scalars(
            query.options(
                selectinload(Broadcast.targets),
                selectinload(Broadcast.subdivision_links),
            )
            .order_by(Broadcast.created_at.desc(), Broadcast.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result)

    async def list_summaries(
        self, broadcast_ids: list[int]
    ) -> dict[int, dict[str, Any]]:
        if not broadcast_ids:
            return {}

        plan_rows = (
            await self.session.execute(
                select(
                    BroadcastDeliveryPlan.broadcast_id,
                    BroadcastDeliveryPlan.recipient_type,
                    BroadcastDeliveryPlan.status,
                    func.count(BroadcastDeliveryPlan.id),
                    func.min(BroadcastDeliveryPlan.recipient_name),
                )
                .where(BroadcastDeliveryPlan.broadcast_id.in_(broadcast_ids))
                .group_by(
                    BroadcastDeliveryPlan.broadcast_id,
                    BroadcastDeliveryPlan.recipient_type,
                    BroadcastDeliveryPlan.status,
                )
            )
        ).all()
        summaries: dict[int, dict[str, Any]] = {}

        def summary_for(broadcast_id: int) -> dict[str, Any]:
            return summaries.setdefault(
                int(broadcast_id),
                {
                    "total": 0,
                    "employee_total": 0,
                    "conversation_total": 0,
                    "status_counts": {},
                    "recipient_name": None,
                    "log_count": 0,
                },
            )

        for broadcast_id, recipient_type, status, count, recipient_name in plan_rows:
            summary = summary_for(int(broadcast_id))
            amount = int(count)
            summary["total"] += amount
            if recipient_type == "employee":
                summary["employee_total"] += amount
            elif recipient_type == "conversation":
                summary["conversation_total"] += amount
            summary["status_counts"][str(status)] = amount
            if amount == 1:
                summary["recipient_name"] = recipient_name or None

        identities = (
            select(
                BroadcastLog.broadcast_id,
                BroadcastLog.recipient_profile_id,
                BroadcastLog.employee_id,
                BroadcastLog.recipient_max_user_id,
                BroadcastLog.recipient_telegram_user_id,
            )
            .where(BroadcastLog.broadcast_id.in_(broadcast_ids))
            .where(BroadcastLog.status.in_(("sent", "failed")))
            .distinct()
            .subquery()
        )
        log_rows = (
            await self.session.execute(
                select(identities.c.broadcast_id, func.count())
                .select_from(identities)
                .group_by(identities.c.broadcast_id)
            )
        ).all()
        for broadcast_id, count in log_rows:
            summary_for(int(broadcast_id))["log_count"] = int(count)

        for summary in summaries.values():
            if summary["total"] != 1:
                summary["recipient_name"] = None
        return summaries

    async def count(
        self,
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
    ) -> int:
        query = self._apply_broadcast_filters(
            select(func.count(Broadcast.id)),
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
        return int(await self.session.scalar(query) or 0)

    async def get_by_id(self, broadcast_id: int) -> Broadcast | None:
        result = await self.session.scalars(
            select(Broadcast)
            .options(
                selectinload(Broadcast.targets),
                selectinload(Broadcast.subdivision_links),
                selectinload(Broadcast.buttons),
                selectinload(Broadcast.delivery_plans),
                selectinload(Broadcast.logs),
            )
            .filter(Broadcast.id == broadcast_id)
        )
        return result.first()

    async def get_by_id_for_update(self, broadcast_id: int) -> Broadcast | None:
        result = await self.session.scalars(
            select(Broadcast)
            .options(
                selectinload(Broadcast.targets),
                selectinload(Broadcast.subdivision_links),
                selectinload(Broadcast.buttons),
                selectinload(Broadcast.delivery_plans),
                selectinload(Broadcast.logs),
            )
            .filter(Broadcast.id == broadcast_id)
            .with_for_update()
        )
        return result.first()

    async def status_of(self, broadcast_id: int) -> str | None:
        return await self.session.scalar(
            select(Broadcast.status).where(Broadcast.id == broadcast_id)
        )

    async def list_by_statuses(self, statuses: list[str]) -> list[Broadcast]:
        result = await self.session.scalars(
            select(Broadcast)
            .options(
                selectinload(Broadcast.targets),
                selectinload(Broadcast.subdivision_links),
                selectinload(Broadcast.buttons),
                selectinload(Broadcast.delivery_plans),
                selectinload(Broadcast.logs),
            )
            .filter(Broadcast.status.in_(statuses))
            .order_by(Broadcast.created_at.asc())
        )
        return list(result)

    async def create(self, **kwargs: Any) -> Broadcast:
        b = Broadcast(**kwargs)
        self.session.add(b)
        await self.session.flush()
        return b

    async def update(self, broadcast: Broadcast, **kwargs: Any) -> Broadcast:
        for key, value in kwargs.items():
            setattr(broadcast, key, value)
        await self.session.flush()
        return broadcast

    async def set_attachment(self, broadcast: Broadcast, **kwargs: Any) -> Broadcast:
        return await self.update(broadcast, **kwargs)

    async def clear_attachment(self, broadcast: Broadcast) -> Broadcast:
        return await self.update(
            broadcast,
            attachment_type=None,
            attachment_file_id=None,
            attachment_object_key=None,
            attachment_filename=None,
            attachment_content_type=None,
            attachment_size=None,
            telegram_file_id=None,
        )

    async def delete(self, broadcast: Broadcast) -> None:
        await self.session.delete(broadcast)
        await self.session.flush()

    async def set_subdivisions(
        self, broadcast_id: int, subdivision_ids: list[int]
    ) -> None:
        await self.session.execute(
            delete(BroadcastSubdivision).where(
                BroadcastSubdivision.broadcast_id == broadcast_id
            )
        )
        await self.session.flush()
        for subdivision_id in dict.fromkeys(subdivision_ids):
            self.session.add(
                BroadcastSubdivision(
                    broadcast_id=broadcast_id, subdivision_id=subdivision_id
                )
            )
        await self.session.flush()

    async def subdivision_ids(self, broadcast_id: int) -> list[int]:
        """Возвращает идентификаторы подразделений."""
        result = await self.session.scalars(
            select(BroadcastSubdivision.subdivision_id).where(
                BroadcastSubdivision.broadcast_id == broadcast_id
            )
        )
        return sorted(result)

    async def add_target(
        self,
        broadcast_id: int,
        target_type: str,
        target_id: int,
        recipient_variables: dict[str, str] | None = None,
        *,
        source_row_number: int | None = None,
    ) -> BroadcastTarget:
        t = BroadcastTarget(
            broadcast_id=broadcast_id,
            target_type=target_type,
            target_id=target_id,
            recipient_variables=recipient_variables or {},
            source_row_number=source_row_number,
        )
        self.session.add(t)
        await self.session.flush()
        return t

    async def add_button(self, broadcast_id: int, **kwargs: Any) -> BroadcastButton:
        btn = BroadcastButton(broadcast_id=broadcast_id, **kwargs)
        self.session.add(btn)
        await self.session.flush()
        return btn

    async def set_buttons(
        self, broadcast_id: int, buttons: list[dict[str, Any]]
    ) -> None:
        # Кнопку без подписи мессенджер не принимает и отвергает с ней всё
        # сообщение — рассылка упала бы целиком уже при отправке. Проверяем до
        # удаления старых кнопок, чтобы отказ ничего не стёр.
        for btn in buttons:
            if not str(btn.get("text") or "").strip():
                raise ValueError("У кнопки не указан текст")
        await self.session.execute(
            delete(BroadcastButton).where(BroadcastButton.broadcast_id == broadcast_id)
        )
        for i, btn in enumerate(buttons):
            kind = (
                "link"
                if str(btn.get("kind") or "").strip().lower() == "link"
                else "callback"
            )
            if kind == "link":
                # Ссылка не возвращается в бота: payload генерировать некому и незачем,
                # автоответ отправить не с чего, всплывающее уведомление показать негде.
                # Обнуляем явно, чтобы старая кнопка, переключённая в ссылку, не тащила
                # за собой мёртвый payload и не попадала в сводку ответов.
                payload, url, notification, reply_text = (
                    "",
                    # Плейсхолдеры в адресе разрешены: `{chat_link}` превращается в
                    # ссылку у каждого получателя своей, и схему у такого адреса
                    # проверяет уже сборка клавиатуры — после подстановки.
                    normalize_button_url(btn.get("url"), allow_placeholders=True),
                    "",
                    "",
                )
            else:
                url, notification = "", btn.get("notification", "")
                reply_text = btn.get("reply_text", "")
                generated = f"broadcast:{broadcast_id}:button:{i}"
                payload = btn.get("payload") or generated
                if is_reserved_callback_payload(payload):
                    logger.warning(
                        "broadcast %s button %s used a reserved callback payload %r -- replaced",
                        broadcast_id,
                        i,
                        payload,
                    )
                    payload = generated
            await self.add_button(
                broadcast_id=broadcast_id,
                text=btn["text"],
                kind=kind,
                payload=payload,
                url=url,
                notification=notification,
                reply_text=reply_text,
                row=int(btn.get("row") or 0),
                position=int(
                    btn.get("position") if btn.get("position") is not None else i
                ),
                sort_order=i,
            )
        await self.session.flush()

    async def get_logs(self, broadcast_id: int) -> list[BroadcastLog]:
        result = await self.session.scalars(
            select(BroadcastLog)
            .filter(BroadcastLog.broadcast_id == broadcast_id)
            .filter(BroadcastLog.status.in_(("sent", "failed")))
            .order_by(BroadcastLog.sent_at.desc())
        )
        return list(result)

    async def get_delivery_logs_for_message_actions(
        self, broadcast_id: int
    ) -> list[BroadcastLog]:
        result = await self.session.scalars(
            select(BroadcastLog)
            .filter(BroadcastLog.broadcast_id == broadcast_id)
            .filter(BroadcastLog.status == "sent")
            .filter(BroadcastLog.max_message_id.is_not(None))
            .filter(BroadcastLog.message_revoked_at.is_(None))
            .order_by(BroadcastLog.sent_at.asc())
        )
        return list(result)

    async def add_log(self, **kwargs: Any) -> BroadcastLog:
        log = BroadcastLog(**kwargs)
        self.session.add(log)
        return log

    async def list_delivery_plans(
        self, broadcast_id: int
    ) -> list[BroadcastDeliveryPlan]:
        result = await self.session.scalars(
            select(BroadcastDeliveryPlan)
            .filter(BroadcastDeliveryPlan.broadcast_id == broadcast_id)
            .order_by(
                BroadcastDeliveryPlan.recipient_type.asc(),
                BroadcastDeliveryPlan.recipient_name.asc(),
            )
        )
        return list(result)

    async def get_delivery_plan_for_recipient(
        self, broadcast_id: int, *, id_field: str, user_id: int
    ) -> BroadcastDeliveryPlan | None:
        """Строка плана доставки по адресу получателя в мессенджере.

        Нужна автоответу на нажатие кнопки: в плане лежит то, что подставлялось
        этому человеку в сообщение, и ответ должен говорить то же самое.
        `id_field` — колонка адреса канала (`log_id_field` канала).
        """
        column = getattr(BroadcastDeliveryPlan, id_field, None)
        if column is None:
            return None
        result = await self.session.scalars(
            select(BroadcastDeliveryPlan)
            .filter(
                BroadcastDeliveryPlan.broadcast_id == broadcast_id,
                column == user_id,
            )
            .limit(1)
        )
        return result.first()

    async def get_delivery_plan_for_chat(
        self, broadcast_id: int, chat_id: str, *, channel: str | None = None,
    ) -> BroadcastDeliveryPlan | None:
        """Строка плана беседы для плейсхолдеров нажатой в чате кнопки."""
        result = await self.session.scalars(
            select(BroadcastDeliveryPlan)
            .filter(
                BroadcastDeliveryPlan.broadcast_id == broadcast_id,
                BroadcastDeliveryPlan.recipient_chat_id == str(chat_id),
            )
        )
        return next((row for row in result if channel is None
                     or str((row.recipient_meta or {}).get("channel") or "max") == channel), None)

    async def clear_delivery_plans(self, broadcast_id: int) -> None:
        await self.session.execute(
            delete(BroadcastDeliveryPlan).where(
                BroadcastDeliveryPlan.broadcast_id == broadcast_id
            )
        )
        await self.session.flush()

    async def add_delivery_plan(self, **kwargs: Any) -> BroadcastDeliveryPlan:
        plan = BroadcastDeliveryPlan(**kwargs)
        self.session.add(plan)
        await self.session.flush()
        return plan

    async def add_delivery_plans(
        self, rows: list[dict[str, Any]]
    ) -> list[BroadcastDeliveryPlan]:
        plans = [BroadcastDeliveryPlan(**row) for row in rows]
        self.session.add_all(plans)
        await self.session.flush()
        return plans

    async def get_button_responses(self, broadcast_id: int) -> list[dict[str, Any]]:
        result = await self.session.execute(
            select(BroadcastButtonResponse, BroadcastButton, Employee)
            .join(
                BroadcastButton, BroadcastButton.id == BroadcastButtonResponse.button_id
            )
            .join(
                Employee,
                Employee.id == BroadcastButtonResponse.employee_id,
                isouter=True,
            )
            .where(BroadcastButtonResponse.broadcast_id == broadcast_id)
            .order_by(BroadcastButtonResponse.created_at.desc())
        )
        rows = result.all()

        plan_rows = (
            await self.session.execute(
                select(
                    BroadcastDeliveryPlan.recipient_profile_id,
                    BroadcastDeliveryPlan.recipient_max_user_id,
                    BroadcastDeliveryPlan.recipient_name,
                ).where(BroadcastDeliveryPlan.broadcast_id == broadcast_id)
            )
        ).all()
        names_by_profile: dict[int, str] = {}
        plan_by_max_id: dict[int, tuple[int | None, str]] = {}
        for profile_id, max_user_id, name in plan_rows:
            if profile_id:
                names_by_profile[profile_id] = name
            if max_user_id is not None:
                plan_by_max_id[int(max_user_id)] = (profile_id, name)

        def _identity(
            response: BroadcastButtonResponse, employee: Employee | None
        ) -> tuple[int | None, str]:
            profile_id = response.recipient_profile_id
            # Снимок имени, сделанный при нажатии, -- первый источник: он есть и у
            # того, кто нажал кнопку в беседе, и после пересчёта плана доставки.
            # Остальное -- восстановление для строк, записанных до появления
            # снимка (см. миграцию `20260903_button_response_name`).
            name = (response.recipient_name or "").strip()
            if not name and employee is not None:
                name = employee.full_name
            if profile_id is None and employee is not None:
                profile_id, plan_name = plan_by_max_id.get(
                    int(employee.max_user_id), (None, "")
                )
                name = name or plan_name
            if not name and profile_id is not None:
                name = names_by_profile.get(profile_id, "")
            return profile_id, name

        responses: list[dict[str, Any]] = []
        for response, button, employee in rows:
            profile_id, name = _identity(response, employee)
            responses.append(
                {
                    "id": response.id,
                    "button_id": button.id,
                    "button_text": button.text,
                    "reply_text": button.reply_text,
                    "channel": response.channel,
                    "employee_id": employee.id if employee else response.employee_id,
                    "recipient_profile_id": profile_id,
                    "employee_name": name or None,
                    "created_at": response.created_at.isoformat(),
                }
            )
        return responses

    async def clear_targets(self, broadcast_id: int) -> None:
        await self.session.execute(
            delete(BroadcastTarget).where(BroadcastTarget.broadcast_id == broadcast_id)
        )
        await self.session.flush()
