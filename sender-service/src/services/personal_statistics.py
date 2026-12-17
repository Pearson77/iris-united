"""Private student data. A messenger actor, never a callback profile ID, owns the query."""
from __future__ import annotations

import logging
import math
import re
from html import escape
from typing import Any

from src.bot.keyboards import callback_button, inline_keyboard
from src.services.bot_replies import BotReplier

logger = logging.getLogger(__name__)
PREFIX = "personal:"
COMMANDS = {"/statistics": "statistics", "/initiative": "initiative"}
LABELS = {"Статистика": "statistics", "Инициативность": "initiative"}


def parse_personal_payload(payload: str) -> tuple[str, int | None] | None:
    # The cursor is a ledger row ID, not a profile ID. Ownership is checked anew.
    match = re.fullmatch(r"personal:(statistics|initiative)(?::([1-9][0-9]{0,18}))?", payload or "")
    if not match:
        return None
    kind, cursor = match.groups()
    if kind == "statistics" and cursor is not None:
        return None
    value = int(cursor) if cursor else None
    if value is not None and value > 2**63 - 1:
        return None
    return kind, value


def personal_menu(next_before_id: int | None = None, *, channel: str = "max") -> list:
    if channel == "telegram" and next_before_id is None:
        return [{"type": "reply_keyboard", "payload": {"buttons": [["Статистика", "Инициативность"]]}}]
    rows = [[callback_button("Статистика", PREFIX + "statistics"),
             callback_button("Инициативность", PREFIX + "initiative")]]
    if isinstance(next_before_id, int) and not isinstance(next_before_id, bool) and next_before_id > 0:
        rows.append([callback_button("Ещё начисления", f"{PREFIX}initiative:{next_before_id}")])
    return inline_keyboard(rows)


def _text(value: Any, limit: int = 300) -> str:
    # Strip links from any upstream free text: this bot never distributes group files.
    raw = str(value or "")
    raw = re.sub(r"(?:https?://|www\.|cloud\.mirea\.ru)\S+", "[ссылка]", raw, flags=re.I)
    if len(raw) > limit:
        raw = raw[:limit - 1] + "…"
    return escape(raw, quote=False)


def _number(value: Any, suffix: str = "") -> str:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        return "нет данных"
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",") + suffix


class PersonalStatisticsService(BotReplier):
    def __init__(self, client, users_client, proactive_client, *, channel: str, dialog_service=None):
        super().__init__(client, channel=channel, dialog_service=dialog_service)
        self.users = users_client
        self.proactive = proactive_client

    async def handle(self, user_id: int, kind: str, *, before_id: int | None = None,
                     chat_id: str | None = None, callback_id: str | None = None) -> dict:
        # Even a stale/forwarded inline button in a group must not disclose data there.
        if (chat_id or self.channel not in {"max", "telegram"} or
                isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0 or
                kind not in {"statistics", "initiative"}):
            return {"status": "ignored"}
        if callback_id:
            await self._answer(callback_id, notification="")
        target = {"user_id": user_id}
        try:
            profile = await self.users.personal_academic_statistics(user_id, channel=self.channel)
        except Exception:
            logger.warning("personal statistics identity service unavailable", exc_info=True)
            await self.send(target, "Не удалось получить данные. Попробуйте немного позже.", keyboard=personal_menu(channel=self.channel))
            return {"status": "unavailable"}
        pid = profile.get("profile_id")
        if (profile.get("registered") is not True or isinstance(pid, bool) or
                not isinstance(pid, int) or pid <= 0):
            await self.send(target, "Ваш аккаунт не привязан к профилю на платформе. Для регистрации нажмите /start и укажите полное ФИО.")
            return {"status": "unregistered"}
        try:
            ledger = await self.proactive.personal_initiative_history(pid, before_id=before_id, limit=3)
        except Exception:
            logger.warning("personal initiative ledger unavailable", exc_info=True)
            ledger = None
        if kind == "initiative":
            if ledger is None:
                await self.send(target, "Начисления временно недоступны. Попробуйте немного позже.", keyboard=personal_menu(channel=self.channel))
                return {"status": "unavailable"}
            text = self._initiative(profile, ledger)
            while len(text) > 3900 and len(ledger.get("items") or []) > 1:
                ledger = dict(ledger, items=ledger["items"][:-1])
                ledger["next_before_id"] = ledger["items"][-1]["id"]
                text = self._initiative(profile, ledger)
            if len(text) > 3900:
                # Keep a complete source title even for a pathological escaped
                # name/title. Comment is an optional excerpt, not a ledger entry.
                ledger = dict(ledger, items=[dict(row, comment="") for row in ledger["items"]])
                text = self._initiative(profile, ledger)
            keyboard = personal_menu(ledger.get("next_before_id"), channel=self.channel)
        else:
            text = self._statistics(profile, ledger)
            keyboard = personal_menu(channel=self.channel)
        sent = await self.send(target, text, keyboard=keyboard)
        return {"status": "ok" if sent else "error"}

    @staticmethod
    def _statistics(profile: dict, ledger: dict | None) -> str:
        lines = [f"📊 {_text(profile.get('full_name'), 255)}", ""]
        items = profile.get("items") or []
        if not items:
            lines.append("Отчёт об успеваемости пока не загружен.")
        for row in items:
            lines.extend([
                f"Группа: {_text(row.get('study_group_title'), 80)}",
                f"Отчёт на: {_text(row.get('report_date'), 10)}",
                f"Средняя посещаемость: {_number(row.get('attendance_percent'), '%')}",
                f"Средние баллы за посещаемость: {_number(row.get('attendance_points'))}",
                f"Средний балл БРС по дисциплинам: {_number(row.get('average_brs'))}", "",
            ])
        total = _number(ledger.get("earned")) if ledger is not None else "временно недоступны"
        lines.append(f"Бонусы за инициативность за всё время: {total}")
        text = "\n".join(lines)
        # Normal bound-profile responses contain one current group. Never cut a
        # long HTML entity or silently drop groups if the upstream contract expands.
        if len(text) > 3900:
            return "Отчёт слишком большой для одного сообщения. Обратитесь к куратору для уточнения учебных групп."
        return text

    @staticmethod
    def _initiative(profile: dict, ledger: dict) -> str:
        lines = [f"✨ {_text(profile.get('full_name'), 255)}",
                 f"Бонусы за инициативность за всё время: {_number(ledger.get('earned'))}", ""]
        labels = {"event": "Мероприятие", "survey": "Опрос", "achievement": "Достижение", "manual": "Корректировка"}
        items = ledger.get("items") or []
        if not items:
            lines.append("Начислений на этой странице пока нет.")
        for row in items:
            kind = labels.get(row.get("source"), "Начисление")
            date = _text(str(row.get("created_at") or "")[:10], 10)
            title = _text(row.get("title") or kind, 300)
            points = row.get("points")
            sign = "+" if isinstance(points, (int, float)) and points > 0 else ""
            lines.append(f"{date} · {kind}\n{title}\n{sign}{_number(points)} бонусов\n")
            if row.get("comment"):
                lines.append(_text(row["comment"], 120) + "\n")
        return "\n".join(lines)
