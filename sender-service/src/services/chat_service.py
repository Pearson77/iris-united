"""Беседа мессенджера как сущность системы.

Раньше «чат» был двумя полями, которые администратор вводил руками, и ничего не
знал о реальной беседе. Здесь запись держится в согласии с MAX тремя способами
сразу, и каждый закрывает дыру предыдущего:

* **события вебхука** (`bot_added`, `bot_removed`, …) — быстро, но теряются, пока
  сервис лежит или пока подписка не перерегистрирована;
* **периодическая сверка** `sync_all` — медленно, зато чинит любое расхождение,
  включая пропущенные события;
* **точечное обновление** `refresh` — когда человек смотрит на запись и хочет
  знать, что там сейчас.

Запись не удаляется, когда бота выгоняют из беседы: привязка к учебной группе и
история рассылок должны это пережить.
"""

from __future__ import annotations

import asyncio
import logging
import re
from base64 import b64encode
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    CHAT_BOT_ACTIVE,
    CHAT_BOT_LEFT,
    CHAT_BOT_NOT_FOUND,
    CHAT_BOT_REMOVED,
    CHAT_BOT_UNKNOWN,
    CHAT_SYNC_ERROR,
    CHAT_SYNC_PENDING,
    Conversation,
    now_utc,
)
from src.infrastructure.cache import (
    ACTION_LOGS_NAMESPACE,
    CONVERSATIONS_NAMESPACE,
    invalidate_cache_namespaces,
)
from src.repositories.action_log_repository import ActionLogRepository
from src.repositories.chat_repository import ChatRepository
from src.services.action_log_service import ActionLogService
from src.services.max_client import MaxApiError
from src.services.xlsx_export import build_xlsx

logger = logging.getLogger(__name__)


# Колонки выгрузки чатов. Направление и кафедра определяются по привязанной
# учебной группе -- сам чат их не хранит.
CHAT_EXPORT_HEADERS: tuple[str, ...] = (
    "Название",
    "Учебная группа",
    "Направление",
    "Подразделение",
    "Участников",
)


class ChatError(ValueError):
    """Отказ, который нужно показать человеку дословно."""


def serialize_chat(chat: Conversation) -> dict[str, Any]:
    return {
        "id": chat.id,
        "name": chat.name,
        "display_name": chat.display_name,
        "max_chat_id": chat.max_chat_id,
        "channel": chat.channel,
        "title": chat.title,
        "chat_type": chat.chat_type,
        "link": chat.link,
        "description": chat.description,
        "owner_user_id": chat.owner_user_id,
        "participants_count": chat.participants_count,
        "bot_status": chat.bot_status,
        "is_active": chat.is_active,
        "last_event_at": chat.last_event_at.isoformat() if chat.last_event_at else None,
        "synced_at": chat.synced_at.isoformat() if chat.synced_at else None,
        "sync_status": chat.sync_status,
        "sync_error": chat.sync_error,
        "study_group_id": chat.study_group_id,
        "study_group_title": chat.study_group_title,
        "created_at": chat.created_at.isoformat() if chat.created_at else None,
    }


class ChatService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        max_client: Any = None,
        users_client: Any = None,
    ) -> None:
        self.session = session
        self.repo = ChatRepository(session)
        self.max_client = max_client
        self.users_client = users_client
        self.action_log_service = ActionLogService(ActionLogRepository(session))

    # -- журнал -----------------------------------------------------------------------

    async def _log(
        self,
        *,
        actor_name: str,
        action: str,
        chat: Conversation,
        summary: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        await self.action_log_service.record(
            actor_type="admin",
            actor_id=None,
            actor_name=actor_name,
            action=action,
            entity_type="conversation",
            entity_id=chat.id,
            summary=summary,
            details_json=details
            or {"name": chat.name, "max_chat_id": chat.max_chat_id},
        )

    @staticmethod
    async def _invalidate() -> None:
        # Список бесед больше не кэшируется: выдача зависит от области доступа
        # читателя, и общий ключ отдавал бы одному пользователю чужие чаты.
        # Сброс namespace оставлен — он чистит записи, осевшие до этой правки, и
        # не даёт им пережить выкат.
        await invalidate_cache_namespaces(
            CONVERSATIONS_NAMESPACE, ACTION_LOGS_NAMESPACE
        )

    # -- чтение -----------------------------------------------------------------------

    async def _group_snapshot(
        self, chats: list[Conversation]
    ) -> dict[int, dict[str, Any]]:
        """Учебные группы бесед со своими направлением и кафедрой.

        Чат хранит только `study_group_id`: направление и кафедра живут в
        users-service, поэтому и область видимости, и колонки таблицы считаются
        через этот снимок. Недоступность справочника оставляет словарь пустым --
        решение об этом принимает вызывающий, у списка и у выгрузки оно разное.
        """
        group_ids = [
            int(chat.study_group_id)
            for chat in chats
            if chat.study_group_id is not None
        ]
        if not group_ids or self.users_client is None:
            return {}
        return await self.users_client.get_study_groups(group_ids)

    async def list_chats(self, context: Any = None) -> dict[str, Any]:
        """Беседы в области доступа пользователя.

        Без контекста (внутренние вызовы) отдаётся всё -- так этот метод работал
        до разведения областей. Пришедший контекст режет выдачу: институт видит
        УО и выше, кафедру -- её руководство, свои курируемые группы -- куратор.
        """
        chats = await self.repo.list()
        if context is None:
            return {"items": [serialize_chat(chat) for chat in chats]}
        groups = await self._group_snapshot(chats)
        items = []
        for chat in chats:
            payload = serialize_chat(chat)
            group = groups.get(int(chat.study_group_id or 0))
            subdivision_id = group.get("subdivision_id") if group else None
            if not context.can_view_chat(payload, subdivision_id):
                continue
            items.append(payload)
        return {"items": items}

    async def export_chats(self, context: Any = None) -> dict[str, Any]:
        """Выгружает видимые пользователю беседы одним файлом."""
        chats = await self.repo.list()
        groups = await self._group_snapshot(chats)
        rows: list[list[str | int]] = []
        for chat in chats:
            payload = serialize_chat(chat)
            group = groups.get(int(chat.study_group_id or 0)) or {}
            subdivision_id = group.get("subdivision_id")
            if context is not None and not context.can_view_chat(
                payload, subdivision_id
            ):
                continue
            rows.append(
                [
                    payload["display_name"],
                    payload["study_group_title"] or str(group.get("title") or ""),
                    str(group.get("direction_name") or ""),
                    str(group.get("subdivision_name") or ""),
                    payload["participants_count"]
                    if payload["participants_count"] is not None
                    else "",
                ]
            )
        return {
            "file_name": f"chats_{now_utc().strftime('%Y-%m-%d_%H%M')}.xlsx",
            "format": "xlsx",
            "content_base64": b64encode(
                build_xlsx([("Чаты", list(CHAT_EXPORT_HEADERS), rows)])
            ).decode("ascii"),
        }

    # -- CRUD -------------------------------------------------------------------------

    async def create_chat(
        self,
        name: str,
        max_chat_id: str,
        *,
        actor_name: str = "",
        study_group_id: int | None = None,
    ) -> dict[str, Any]:
        max_chat_id = str(max_chat_id).strip()
        if await self.repo.get_by_max_chat_id(max_chat_id):
            raise ChatError("Чат с таким идентификатором уже заведён")
        chat = Conversation(
            name=name,
            max_chat_id=max_chat_id,
            bot_status=CHAT_BOT_UNKNOWN,
            sync_status=CHAT_SYNC_PENDING,
        )
        self.repo.add(chat)
        await self.session.flush()
        if study_group_id is not None:
            await self._assign_study_group(chat, study_group_id)
        await self._log(
            actor_name=actor_name,
            action="create",
            chat=chat,
            summary=f"Создан чат {chat.name}",
        )
        await self.session.commit()
        # Сразу после создания видно, нашлась ли беседа и стоит ли в ней бот, --
        # иначе человек узнал бы об опечатке в chat_id только из упавшей рассылки.
        await self._refresh_quietly(chat)
        await self.session.commit()
        await self._invalidate()
        return serialize_chat(chat)

    async def update_chat(
        self,
        chat_id: int,
        *,
        actor_name: str = "",
        name: str | None = None,
        max_chat_id: str | None = None,
    ) -> bool:
        chat = await self.repo.get_by_id(chat_id)
        if not chat:
            return False
        if name is not None:
            chat.name = name
        if max_chat_id is not None and str(max_chat_id).strip() != chat.max_chat_id:
            new_id = str(max_chat_id).strip()
            existing = await self.repo.get_by_max_chat_id(new_id)
            if existing is not None and existing.id != chat.id:
                raise ChatError("Чат с таким идентификатором уже заведён")
            chat.max_chat_id = new_id
            # Смена адреса обнуляет всё, что было снято со старой беседы.
            chat.bot_status = CHAT_BOT_UNKNOWN
            chat.is_active = False
            chat.sync_status = CHAT_SYNC_PENDING
            chat.sync_error = ""
        await self._log(
            actor_name=actor_name,
            action="update",
            chat=chat,
            summary=f"Обновлён чат {chat.name}",
        )
        await self.session.commit()
        await self._invalidate()
        return True

    async def delete_chat(self, chat_id: int, *, actor_name: str = "") -> bool:
        chat = await self.repo.get_by_id(chat_id)
        if not chat:
            return False
        await self._log(
            actor_name=actor_name,
            action="delete",
            chat=chat,
            summary=f"Удалён чат {chat.name}",
        )
        await self.repo.delete(chat)
        await self.session.commit()
        await self._invalidate()
        return True

    # -- привязка к учебной группе ----------------------------------------------------

    async def _assign_study_group(
        self, chat: Conversation, study_group_id: int | None
    ) -> None:
        if study_group_id is None:
            chat.study_group_id = None
            chat.study_group_title = ""
            return
        groups = (
            await self.users_client.get_study_groups([study_group_id])
            if self.users_client is not None
            else {}
        )
        group = groups.get(int(study_group_id))
        if group is None:
            raise ChatError("Учебная группа не найдена")
        taken = await self.repo.get_by_study_group_id(
            int(study_group_id), channel=chat.channel
        )
        if taken is not None and taken.id != chat.id:
            raise ChatError(f"К этой группе уже привязан чат «{taken.display_name}»")
        chat.study_group_id = int(study_group_id)
        chat.study_group_title = str(group.get("title") or "")

    async def bind_study_group(
        self, chat_id: int, study_group_id: int | None, *, actor_name: str = ""
    ) -> dict[str, Any] | None:
        chat = await self.repo.get_by_id(chat_id)
        if not chat:
            return None
        await self._assign_study_group(chat, study_group_id)
        await self._log(
            actor_name=actor_name,
            action="update",
            chat=chat,
            summary=(
                f"Чат {chat.display_name} привязан к группе {chat.study_group_title}"
                if study_group_id is not None
                else f"С чата {chat.display_name} снята привязка к группе"
            ),
            details={
                "max_chat_id": chat.max_chat_id,
                "study_group_id": chat.study_group_id,
            },
        )
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            # Гонка двух одновременных привязок: UNIQUE ловит то, чего не увидела
            # предварительная проверка.
            raise ChatError("К этой группе уже привязан чат") from exc
        await self._invalidate()
        return serialize_chat(chat)

    # -- синхронизация ----------------------------------------------------------------

    async def _refresh_quietly(self, chat: Conversation) -> None:
        """Обновляет запись, не роняя вызывающего: недоступный MAX — не отказ.

        Список чатов обязан открываться и тогда, когда мессенджер молчит; о том,
        что данные устарели, скажут `sync_status` и `sync_error`.
        """
        if self.max_client is None or chat.channel != "max":
            return
        try:
            payload = await self.max_client.get_chat(chat.max_chat_id)
        except (MaxApiError, TimeoutError) as exc:
            logger.warning("chat %s refresh failed: %s", chat.max_chat_id, exc)
            chat.sync_status = CHAT_SYNC_ERROR
            chat.sync_error = str(exc)[:2000]
            chat.synced_at = now_utc()
            return
        if payload.get("status") == "not_found":
            self.repo.mark_synced(chat, bot_status=CHAT_BOT_NOT_FOUND)
            return
        snapshot = payload.get("chat") or {}
        self.repo.apply_snapshot(chat, snapshot)
        member = payload.get("bot_is_member", True)
        self.repo.mark_synced(
            chat, bot_status=CHAT_BOT_ACTIVE if member else CHAT_BOT_REMOVED
        )

    async def _autobind_study_group(self, chat: Conversation) -> None:
        """Bind only a unique exact group code; never replace a manual binding."""
        if chat.study_group_id is not None or self.users_client is None:
            return
        code = (chat.title or chat.name or "").strip().strip("'\"«» ").upper()
        if not re.fullmatch(r"[А-ЯЁ]{4}-\d{2}-\d{2}", code):
            return
        search = getattr(self.users_client, "search_study_groups", None)
        if search is None:
            return
        result = await search(code, limit=20)
        matches = [g for g in result.get("items", []) if str(g.get("title", "")).upper() == code]
        if result.get("truncated") or len(matches) != 1:
            return
        group = matches[0]
        taken = await self.repo.get_by_study_group_id(int(group["id"]), channel=chat.channel)
        if taken is None or taken.id == chat.id:
            chat.study_group_id = int(group["id"])
            chat.study_group_title = str(group["title"])

    async def refresh(self, chat_id: int) -> dict[str, Any] | None:
        chat = await self.repo.get_by_id(chat_id)
        if not chat:
            return None
        await self._refresh_quietly(chat)
        await self._autobind_study_group(chat)
        await self.session.commit()
        await self._invalidate()
        return serialize_chat(chat)

    async def sync_all(self) -> dict[str, int]:
        """Verify registered chats individually: MAX retired GET /chats.

        New chats are registered from signed webhook events. An incomplete
        registry is never interpreted as evidence that the bot left a chat.
        """
        if self.max_client is None:
            return {"discovered": 0, "updated": 0, "left": 0}
        known = [c for c in await self.repo.list() if c.channel == "max"]
        updated = left = errors = 0
        for offset in range(0, len(known), 4):
            batch = known[offset:offset + 4]
            # Only HTTP/attribute work is concurrent; AsyncSession use stays serial.
            await asyncio.gather(*(self._refresh_quietly(c) for c in batch))
            for chat in batch:
                if chat.sync_status == CHAT_SYNC_ERROR:
                    errors += 1
                elif chat.bot_status == CHAT_BOT_ACTIVE:
                    updated += 1
                    await self._autobind_study_group(chat)
                else:
                    left += 1
            if offset + 4 < len(known):
                await asyncio.sleep(0.4)
        await self.session.commit()
        await self._invalidate()
        return {"discovered": 0, "updated": updated, "left": left, "errors": errors}

    # -- события вебхука --------------------------------------------------------------

    async def apply_event(
        self,
        *,
        event: str,
        max_chat_id: str,
        chat: dict[str, Any] | None = None,
        title: str = "",
    ) -> str:
        """Применяет событие беседы. Возвращает `ok` либо `ignored`."""
        max_chat_id = str(max_chat_id or "").strip()
        if not max_chat_id:
            return "ignored"

        record = await self.repo.get_by_max_chat_id(max_chat_id)

        if event == "chat_seen":
            if record is not None and record.bot_status == CHAT_BOT_ACTIVE and record.title:
                return "ok"
            if record is None:
                record = Conversation(name="", max_chat_id=max_chat_id, channel="max")
                self.repo.add(record)
            await self._refresh_quietly(record)
        elif event == "bot_added":
            if record is None:
                record = Conversation(name="", max_chat_id=max_chat_id)
                self.repo.add(record)
            if chat:
                self.repo.apply_snapshot(record, chat)
            self.repo.mark_synced(record, bot_status=CHAT_BOT_ACTIVE)
        elif event == "bot_removed":
            if record is None:
                # Бота выгнали из беседы, которой у нас не было: заводить запись
                # незачем — рассылать в неё уже нельзя.
                return "ignored"
            self.repo.mark_synced(record, bot_status=CHAT_BOT_REMOVED)
        elif event == "chat_title_changed":
            if record is None:
                return "ignored"
            record.title = str(title or "")
        elif event in ("user_added", "user_removed"):
            if record is None:
                record = Conversation(name="", max_chat_id=max_chat_id, channel="max")
                self.repo.add(record)
                await self._refresh_quietly(record)
                if record.bot_status == CHAT_BOT_ACTIVE:
                    await self._autobind_study_group(record)
                await self.session.commit()
                await self._invalidate()
                return "ok"
            if chat:
                # Событие пришло вместе со свежим снимком — счётчик берём из него,
                # а не правим на единицу: пропущенные события уводят его в сторону.
                self.repo.apply_snapshot(record, chat)
            elif record.participants_count is not None:
                delta = 1 if event == "user_added" else -1
                record.participants_count = max(0, record.participants_count + delta)
        else:
            return "ignored"

        if record.bot_status == CHAT_BOT_ACTIVE:
            await self._autobind_study_group(record)
        await self.session.commit()
        await self._invalidate()
        return "ok"
