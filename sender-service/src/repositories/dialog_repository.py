"""Хранит треды переписки с ботом и ленту сообщений.

Область видимости считается по собеседнику, а не по автору сообщения, и
применяется в SQL до limit/offset: иначе постраничная выдача сначала отрезала бы
страницу, а потом убирала из неё чужие диалоги, и страницы получались бы рваными.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, or_, select, and_, tuple_
from sqlalchemy import false as sa_false
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.db.models import (
    DIALOG_DIRECTION_IN,
    DIALOG_MESSAGE_PERSONAL,
    Dialog,
    DialogMessage,
    DialogSubdivision,
)


class DialogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- скоуп ------------------------------------------------------------------------

    @staticmethod
    def _apply_scope(
        query,
        *,
        everything: bool,
        subdivision_ids: set[int] | None,
        study_group_ids: set[int] | None,
        student_only: bool = False, live_max_pairs=(), live_telegram_pairs=(),
    ):
        """Ограничивает выборку диалогами, доступными пользователю.

        `everything` -- глобальная область. Иначе доступ даёт либо подразделение
        собеседника, либо кураторство над его группой; без обоих условий выборка
        должна быть пустой, а не полной.
        """
        if student_only:
            bindings=[]
            if live_max_pairs:bindings.append(tuple_(Dialog.profile_id,Dialog.max_user_id).in_(list(live_max_pairs)))
            if live_telegram_pairs:bindings.append(and_(Dialog.max_user_id.is_(None),tuple_(Dialog.profile_id,Dialog.telegram_user_id).in_(list(live_telegram_pairs))))
            return query.where(or_(*bindings)if bindings else sa_false())
        if everything:
            return query
        clauses = []
        if subdivision_ids:
            clauses.append(
                Dialog.id.in_(
                    select(DialogSubdivision.dialog_id).where(
                        DialogSubdivision.subdivision_id.in_(sorted(subdivision_ids))
                    )
                )
            )
        if study_group_ids:
            clauses.append(Dialog.study_group_id.in_(sorted(study_group_ids)))
        if not clauses:
            return query.where(sa_false())
        return query.where(or_(*clauses))

    @staticmethod
    def _unread_conditions():
        return (
            DialogMessage.direction == DIALOG_DIRECTION_IN,
            DialogMessage.kind == DIALOG_MESSAGE_PERSONAL,
            or_(Dialog.last_read_at.is_(None), DialogMessage.created_at > Dialog.last_read_at),
        )

    @classmethod
    def _unread_messages(cls):
        return (
            select(DialogMessage)
            .where(DialogMessage.dialog_id == Dialog.id, *cls._unread_conditions())
            .correlate(Dialog)
        )

    @classmethod
    def _apply_filters(
        cls,
        query,
        *,
        search: str | None,
        only_unread: bool,
        channel: str | None,
        only_admin_help: bool = False,
    ):
        if search:
            like = f"%{search.strip()}%"
            matching_message = (
                cls._unread_messages().where(DialogMessage.text_body.ilike(like)).exists()
                if only_unread else Dialog.last_message_preview.ilike(like)
            )
            query = query.where(
                or_(
                    Dialog.counterpart_name.ilike(like),
                    matching_message,
                )
            )
        if only_unread:
            query = query.where(cls._unread_messages().exists())
        if only_admin_help:
            query = query.where(Dialog.admin_help_requested_at.is_not(None))
        if channel == "max":
            query = query.where(Dialog.max_user_id.is_not(None))
        elif channel == "telegram":
            query = query.where(Dialog.telegram_user_id.is_not(None))
        return query

    # -- чтение -----------------------------------------------------------------------

    async def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
        only_unread: bool = False,
        only_admin_help: bool = False,
        channel: str | None = None,
        everything: bool = False,
        subdivision_ids: set[int] | None = None,
        study_group_ids: set[int] | None = None,
        student_only: bool = False, live_max_pairs=(), live_telegram_pairs=(),
    ) -> list[Dialog]:
        query = self._apply_scope(
            self._apply_filters(
                select(Dialog),
                search=search,
                only_unread=only_unread,
                only_admin_help=only_admin_help,
                channel=channel,
            ),
            everything=everything,
            subdivision_ids=subdivision_ids,
            study_group_ids=study_group_ids,
            student_only=student_only,live_max_pairs=live_max_pairs,live_telegram_pairs=live_telegram_pairs,
        )
        activity_at = (
            self._unread_messages()
            .with_only_columns(DialogMessage.created_at)
            .order_by(DialogMessage.created_at.desc(), DialogMessage.id.desc())
            .limit(1).scalar_subquery()
            if only_unread else Dialog.last_message_at
        )
        query = query.order_by(
            activity_at.desc().nullslast(), Dialog.id.desc()
        ).options(selectinload(Dialog.subdivision_links))
        result = await self.session.execute(query.limit(limit).offset(offset))
        return list(result.scalars().unique().all())

    async def count(
        self,
        *,
        search: str | None = None,
        only_unread: bool = False,
        only_admin_help: bool = False,
        channel: str | None = None,
        everything: bool = False,
        subdivision_ids: set[int] | None = None,
        study_group_ids: set[int] | None = None,
        student_only: bool = False, live_max_pairs=(), live_telegram_pairs=(),
    ) -> int:
        query = self._apply_scope(
            self._apply_filters(
                select(func.count(Dialog.id)),
                search=search,
                only_unread=only_unread,
                only_admin_help=only_admin_help,
                channel=channel,
            ),
            everything=everything,
            subdivision_ids=subdivision_ids,
            study_group_ids=study_group_ids,
            student_only=student_only,live_max_pairs=live_max_pairs,live_telegram_pairs=live_telegram_pairs,
        )
        return int((await self.session.execute(query)).scalar_one())

    async def profile_ids_for_scope(self):
        result=await self.session.scalars(select(Dialog.profile_id).where(Dialog.profile_id.is_not(None)).distinct())
        return [pid for pid in result.all()if type(pid)is int and pid>0]

    async def get(self, dialog_id: int) -> Dialog | None:
        result = await self.session.execute(
            select(Dialog)
            .where(Dialog.id == dialog_id)
            .options(selectinload(Dialog.subdivision_links))
        )
        return result.scalars().unique().one_or_none()

    async def unread_summaries(self, dialog_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
        """Последнее непрочитанное сообщение человека и его счётчик за один запрос."""
        ids = list(dialog_ids)
        if not ids:
            return {}
        ranked = (
            select(
                DialogMessage.dialog_id, DialogMessage.id, DialogMessage.text_body.label("text_body"),
                DialogMessage.attachments, DialogMessage.created_at,
                func.count().over(partition_by=DialogMessage.dialog_id).label("unread_count"),
                func.row_number().over(
                    partition_by=DialogMessage.dialog_id,
                    order_by=(DialogMessage.created_at.desc(), DialogMessage.id.desc()),
                ).label("position"),
            )
            .join(Dialog, Dialog.id == DialogMessage.dialog_id)
            .where(DialogMessage.dialog_id.in_(ids), *self._unread_conditions())
            .subquery()
        )
        rows = (await self.session.execute(select(ranked).where(ranked.c.position == 1))).mappings()
        summaries = {}
        for row in rows:
            preview = " ".join((row["text_body"] or "").split())[:255]
            if not preview and row["attachments"]:
                preview = row["attachments"][0].get("filename") or "Вложение"
            summaries[row["dialog_id"]] = {
                "count": row["unread_count"],
                "message": {"id": row["id"], "preview": preview, "at": row["created_at"], "direction": DIALOG_DIRECTION_IN},
            }
        return summaries

    async def get_by_key(self, dialog_key: str) -> Dialog | None:
        result = await self.session.execute(
            select(Dialog)
            .where(Dialog.dialog_key == dialog_key)
            .options(selectinload(Dialog.subdivision_links))
        )
        return result.scalars().unique().one_or_none()

    async def messages(
        self, dialog_id: int, *, limit: int = 50, before_id: int | None = None
    ) -> list[DialogMessage]:
        """Отдаёт ленту от новых к старым: разворачивает её потребитель."""
        query = select(DialogMessage).where(DialogMessage.dialog_id == dialog_id)
        if before_id is not None:
            query = query.where(DialogMessage.id < before_id)
        query = query.order_by(DialogMessage.created_at.desc(), DialogMessage.id.desc())
        result = await self.session.execute(query.limit(limit))
        return list(result.scalars().all())

    async def get_message(self, dialog_id: int, message_id: int) -> DialogMessage | None:
        result = await self.session.execute(
            select(DialogMessage)
            .where(DialogMessage.id == message_id)
            .where(DialogMessage.dialog_id == dialog_id)
        )
        return result.scalars().first()

    async def message_by_external_key(self, external_key: str) -> DialogMessage | None:
        result = await self.session.execute(
            select(DialogMessage).where(DialogMessage.external_key == external_key)
        )
        return result.scalars().first()

    async def list_stale_scope(
        self, *, older_than: datetime, limit: int = 200
    ) -> list[Dialog]:
        """Диалоги с устаревшим снимком принадлежности собеседника."""
        result = await self.session.execute(
            select(Dialog)
            .where(Dialog.profile_id.is_not(None))
            .where(
                or_(
                    Dialog.scope_synced_at.is_(None),
                    Dialog.scope_synced_at < older_than,
                )
            )
            .order_by(Dialog.scope_synced_at.asc().nullsfirst(), Dialog.id)
            .options(selectinload(Dialog.subdivision_links))
            .limit(limit)
        )
        return list(result.scalars().unique().all())

    # -- запись -----------------------------------------------------------------------

    async def create(self, **kwargs: Any) -> Dialog:
        dialog = Dialog(**kwargs)
        self.session.add(dialog)
        await self.session.flush()
        # Коллекция подразделений читается сразу после создания (скоуп, событие для
        # SSE), а ленивая подгрузка в async-сессии падает -- загружаем явно.
        await self.session.refresh(dialog, ["subdivision_links"])
        return dialog

    async def add_message(self, **kwargs: Any) -> DialogMessage:
        message = DialogMessage(**kwargs)
        self.session.add(message)
        await self.session.flush()
        return message

    async def set_subdivisions(
        self, dialog: Dialog, subdivision_ids: Iterable[int]
    ) -> None:
        wanted = {int(value) for value in subdivision_ids}
        existing = await self.session.execute(
            select(DialogSubdivision.subdivision_id).where(
                DialogSubdivision.dialog_id == dialog.id
            )
        )
        current = set(existing.scalars().all())
        if wanted == current:
            return
        if current - wanted:
            await self.session.execute(
                delete(DialogSubdivision)
                .where(DialogSubdivision.dialog_id == dialog.id)
                .where(DialogSubdivision.subdivision_id.in_(sorted(current - wanted)))
            )
        for subdivision_id in sorted(wanted - current):
            self.session.add(
                DialogSubdivision(
                    dialog_id=dialog.id, subdivision_id=subdivision_id
                )
            )
        await self.session.flush()
        await self.session.refresh(dialog, ["subdivision_links"])

    async def recount_unread(self, dialog_id: int) -> int:
        """Считает сообщения человека после последнего прочтения, без кнопок."""
        result = await self.session.execute(
            select(func.count(DialogMessage.id))
            .join(Dialog, Dialog.id == DialogMessage.dialog_id)
            .where(DialogMessage.dialog_id == dialog_id)
            .where(DialogMessage.direction == DIALOG_DIRECTION_IN)
            .where(DialogMessage.kind == DIALOG_MESSAGE_PERSONAL)
            .where(
                or_(
                    Dialog.last_read_at.is_(None),
                    DialogMessage.created_at > Dialog.last_read_at,
                )
            )
        )
        return int(result.scalar_one())
