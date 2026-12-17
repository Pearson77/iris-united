"""Опрос поступивших: бот задаёт вопросы сразу после регистрации студента.

Вопросы и ответы живут в users-service — здесь только разговор. Состояние разговора
(на каком вопросе человек и что успел отметить) лежит в `LoginStateStore`, а не в
памяти процесса: опрос растягивается на часы, а сервис за это время перезапускается.

Если состояние всё-таки потеряно (Redis перезапустился, истёк срок), опрос не
пропадает: место в нём знает users-service — первый вопрос без ответа. Поэтому
`/start` у зарегистрированного студента продолжает опрос с того же места.

Вопрос-чекбоксы — кнопки-переключатели: нажатие помечает вариант «✓» и
перерисовывает сообщение, «Готово» записывает набранное, «Пропустить» пишет пропуск.
Промежуточные галочки в базу не идут — иначе ответом считалась бы каждая
комбинация, через которую человек прошёл.
"""

from __future__ import annotations

import logging
from typing import Any

from src.bot.keyboards import callback_button, inline_keyboard
from src.services.bot_replies import BotReplier
from src.services.channels import CHANNEL_MAX
from src.services.login_state import LoginStateStore
from src.services.personal_statistics import personal_menu
from src.services.users_client import UsersClient, UsersServiceError

logger = logging.getLogger(__name__)


SURVEY_CALLBACK_PREFIX = "sv:"

# Действия в payload кнопки. Однобуквенные: у Telegram на `callback_data` 64 байта, а
# в них должны уместиться ещё и коды вопроса с вариантом.
ACTION_TOGGLE = "t"
ACTION_DONE = "d"
ACTION_SKIP = "s"

SKIP_LABEL = "Пропустить"
DONE_LABEL = "Готово"
CHOSEN_MARK = "✓ "

_BUTTON_LABEL_LIMIT = 64


INTRO_MESSAGE = (
    "Осталось ответить на несколько вопросов — это займёт пару минут.\n"
    "Любой вопрос можно пропустить."
)

MULTIPLE_HINT = "Можно выбрать несколько вариантов, затем нажмите «Готово»."

FINISHED_MESSAGE = "Спасибо, опрос пройден! Ваши ответы сохранены."

CHAT_INVITE_MESSAGE = (
    "Вступайте в чат своей учебной группы в MAX — там будут новости, "
    "расписание и связь с куратором:"
)

SKIPPED_NOTICE = "Вопрос пропущен"
SAVED_NOTICE = "Ответ сохранён"


def parse_survey_payload(payload: str) -> tuple[str, str, str] | None:
    """Разбирает `sv:{действие}:{вопрос}[:{вариант}]`."""
    if not payload.startswith(SURVEY_CALLBACK_PREFIX):
        return None
    parts = payload[len(SURVEY_CALLBACK_PREFIX) :].split(":")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return None
    action, question_id = parts[0], parts[1]
    option_id = parts[2] if len(parts) > 2 else ""
    return action, question_id, option_id


def _label(text: str, chosen: bool) -> str:
    label = f"{CHOSEN_MARK}{text}" if chosen else text
    if len(label) > _BUTTON_LABEL_LIMIT:
        label = label[: _BUTTON_LABEL_LIMIT - 1].rstrip() + "…"
    return label


class StudentSurveyService(BotReplier):
    def __init__(
        self,
        client: Any,
        users_client: UsersClient,
        login_state: LoginStateStore,
        channel: str = CHANNEL_MAX,
        dialog_service: Any | None = None,
    ) -> None:
        super().__init__(client, channel=channel, dialog_service=dialog_service)
        self.users_client = users_client
        self.login_state = login_state

    # -- вход в опрос ------------------------------------------------------------------

    async def start(self, user_id: int, profile_id: int) -> dict[str, Any]:
        """Начинает опрос сразу после успешной регистрации студента."""
        await self.send({"user_id": int(user_id)}, INTRO_MESSAGE)
        return await self._advance(user_id, profile_id)

    async def resume(self, user_id: int, profile_id: int) -> dict[str, Any]:
        """Возвращает человека к первому вопросу без ответа.

        Вызывается на `/start` у уже зарегистрированного студента: у того, кто опрос
        закончил, ничего не спрашивает и говорит об этом статусом `completed`.
        """
        return await self._advance(user_id, profile_id)

    async def pending_question(self, user_id: int) -> str | None:
        """Вопрос, ответ на который бот ждёт сообщением (свободный текст)."""
        return await self.login_state.get_survey_question(int(user_id), self.channel)

    # -- ответы ------------------------------------------------------------------------

    async def handle_text(
        self, user_id: int, profile_id: int, text: str
    ) -> dict[str, Any]:
        question_id = await self.pending_question(user_id)
        if not question_id:
            return {"status": "ignored"}
        answer = (text or "").strip()
        if not answer:
            return {"status": "ignored"}
        try:
            await self.users_client.survey_answer(
                profile_id, question_id, text=answer, channel=self.channel, user_id=int(user_id)
            )
        except UsersServiceError:
            logger.warning("survey answer not saved", exc_info=True)
            await self.send(
                {"user_id": int(user_id)},
                "Не удалось сохранить ответ, попробуйте написать его ещё раз.",
            )
            return {"status": "error"}
        return await self._advance(user_id, profile_id)

    async def handle_callback(
        self,
        user_id: int,
        profile_id: int,
        payload: str,
        callback_id: str | None = None,
    ) -> dict[str, Any]:
        parsed = parse_survey_payload(payload)
        if parsed is None:
            return {"status": "ignored"}
        action, question_id, option_id = parsed
        question = await self._question(question_id)
        if question is None:
            await self._answer(callback_id, notification="")
            return {"status": "ignored"}

        if action == ACTION_TOGGLE:
            return await self._toggle(user_id, question, option_id, callback_id)
        if action == ACTION_DONE:
            return await self._done(user_id, profile_id, question, callback_id)
        if action == ACTION_SKIP:
            return await self._skip(user_id, profile_id, question, callback_id)

        logger.info("unknown survey action: %s", action)
        await self._answer(callback_id, notification="")
        return {"status": "ignored"}

    async def _toggle(
        self,
        user_id: int,
        question: dict[str, Any],
        option_id: str,
        callback_id: str | None,
    ) -> dict[str, Any]:
        question_id = str(question["id"])
        known = {str(option["id"]) for option in question.get("options", [])}
        if option_id not in known:
            await self._answer(callback_id, notification="")
            return {"status": "ignored"}

        chosen = await self.login_state.get_survey_choice(
            int(user_id), question_id, self.channel
        )
        if option_id in chosen:
            chosen = [code for code in chosen if code != option_id]
        elif question.get("multiple"):
            chosen = [*chosen, option_id]
        else:
            # Вопрос без множественного выбора: нажатие заменяет прежний вариант.
            chosen = [option_id]
        await self.login_state.set_survey_choice(
            int(user_id), question_id, chosen, self.channel
        )
        await self._answer(
            callback_id,
            notification="",
            message=self._replace_with_keyboard(
                self._question_text(question), self._rows(question, chosen)
            ),
        )
        return {"status": "toggled", "selected": chosen}

    async def _done(
        self,
        user_id: int,
        profile_id: int,
        question: dict[str, Any],
        callback_id: str | None,
    ) -> dict[str, Any]:
        question_id = str(question["id"])
        chosen = await self.login_state.get_survey_choice(
            int(user_id), question_id, self.channel
        )
        # «Готово» без единой галочки — это тот же пропуск: ответа человек не дал.
        return await self._store(
            user_id,
            profile_id,
            question,
            callback_id,
            option_ids=chosen,
            skipped=not chosen,
            notification=SAVED_NOTICE if chosen else SKIPPED_NOTICE,
        )

    async def _skip(
        self,
        user_id: int,
        profile_id: int,
        question: dict[str, Any],
        callback_id: str | None,
    ) -> dict[str, Any]:
        return await self._store(
            user_id,
            profile_id,
            question,
            callback_id,
            option_ids=[],
            skipped=True,
            notification=SKIPPED_NOTICE,
        )

    async def _store(
        self,
        user_id: int,
        profile_id: int,
        question: dict[str, Any],
        callback_id: str | None,
        *,
        option_ids: list[str],
        skipped: bool,
        notification: str,
    ) -> dict[str, Any]:
        question_id = str(question["id"])
        try:
            await self.users_client.survey_answer(
                profile_id,
                question_id,
                option_ids=option_ids,
                skipped=skipped,
                channel=self.channel,
                user_id=int(user_id),
            )
        except UsersServiceError:
            logger.warning("survey answer not saved", exc_info=True)
            await self._answer(
                callback_id, notification="Не удалось сохранить ответ"
            )
            return {"status": "error"}

        await self.login_state.clear_survey_choice(
            int(user_id), question_id, self.channel
        )
        # Клавиатуру снимаем и оставляем след ответа: пролистав ленту, человек видит,
        # что он выбрал, а не голый вопрос с живыми кнопками.
        await self._answer(
            callback_id,
            notification=notification,
            message=self._replace_and_clear_keyboard(
                self._answered_text(question, option_ids, skipped)
            ),
        )
        return await self._advance(user_id, profile_id)

    # -- следующий вопрос ---------------------------------------------------------------

    async def _advance(self, user_id: int, profile_id: int) -> dict[str, Any]:
        try:
            state = await self.users_client.survey_state(profile_id, channel=self.channel, user_id=int(user_id))
        except UsersServiceError:
            logger.warning("survey state unavailable", exc_info=True)
            return {"status": "error"}

        question = state.get("next_question")
        if not question:
            await self.login_state.clear_survey(int(user_id), self.channel)
            await self.send({"user_id": int(user_id)}, FINISHED_MESSAGE, keyboard=personal_menu(channel=self.channel))
            # Ссылка на чат группы — последним шагом регистрации: до конца опроса
            # её не шлём, иначе человек уходит в чат, не ответив на вопросы.
            # Пустая ссылка (группы нет или её чат не заведён) блок просто снимает.
            chat_link = str(state.get("chat_link") or "").strip()
            if chat_link:
                await self.send(
                    {"user_id": int(user_id)}, f"{CHAT_INVITE_MESSAGE}\n{chat_link}"
                )
            return {"status": "completed", "chat_link": chat_link}

        await self.login_state.set_survey_question(
            int(user_id), str(question["id"]), self.channel
        )
        await self._ask(user_id, question)
        return {"status": "asked", "question_id": question["id"]}

    async def _ask(self, user_id: int, question: dict[str, Any]) -> None:
        rows = self._rows(question, [])
        await self.send(
            {"user_id": int(user_id)},
            self._question_text(question),
            keyboard=inline_keyboard(rows),
        )

    def _rows(
        self, question: dict[str, Any], chosen: list[str]
    ) -> list[list[dict[str, Any]]]:
        question_id = str(question["id"])
        rows: list[list[dict[str, Any]]] = [
            [
                callback_button(
                    _label(str(option["text"]), str(option["id"]) in chosen),
                    f"{SURVEY_CALLBACK_PREFIX}{ACTION_TOGGLE}:{question_id}:{option['id']}",
                )
            ]
            for option in question.get("options", [])
        ]
        controls = []
        if question.get("options"):
            controls.append(
                callback_button(
                    DONE_LABEL,
                    f"{SURVEY_CALLBACK_PREFIX}{ACTION_DONE}:{question_id}",
                )
            )
        controls.append(
            callback_button(
                SKIP_LABEL, f"{SURVEY_CALLBACK_PREFIX}{ACTION_SKIP}:{question_id}"
            )
        )
        rows.append(controls)
        # Statistics is available even while registration questions are pending.
        # These separate payloads are dispatched before survey handling and do
        # not save an answer or clear the pending question/selected options.
        rows.append([
            callback_button("Статистика", "personal:statistics"),
            callback_button("Инициативность", "personal:initiative"),
        ])
        return rows

    @staticmethod
    def _question_text(question: dict[str, Any]) -> str:
        text = str(question.get("text") or "")
        if question.get("multiple"):
            return f"{text}\n\n{MULTIPLE_HINT}"
        return text

    @staticmethod
    def _answered_text(
        question: dict[str, Any], option_ids: list[str], skipped: bool
    ) -> str:
        text = str(question.get("text") or "")
        if skipped:
            return f"{text}\n\n— {SKIPPED_NOTICE}"
        by_id = {str(o["id"]): str(o["text"]) for o in question.get("options", [])}
        chosen = [by_id[code] for code in option_ids if code in by_id]
        return f"{text}\n\nВаш ответ: {', '.join(chosen)}" if chosen else text

    async def _question(self, question_id: str) -> dict[str, Any] | None:
        try:
            questions = await self.users_client.survey_questions()
        except UsersServiceError:
            logger.warning("survey catalogue unavailable", exc_info=True)
            return None
        return next(
            (item for item in questions if str(item.get("id")) == question_id), None
        )
