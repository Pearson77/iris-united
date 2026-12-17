"""Абитуриенты: запуск бота по QR-коду со стенда приёмной комиссии.

Стенд в аудитории В-408 показывает ссылки `https://t.me/<бот>?start=entrant` и
`https://max.ru/<бот>?start=entrant`. Запуск с этим токеном -- не регистрация: ФИО у
поступающего не спрашиваем и профиль не ищем, а записываем аккаунт мессенджера в
список абитуриентов и здороваемся. Дальше по этому списку делают рассылку.

Под приветствием -- кнопки абитуриента (`ent:*`): тест на профориентацию, лаборатории,
страница института и соцсети. Тест повторяет тест стенда (см. `career_guidance`).
"""

from __future__ import annotations

import html
import logging
from typing import Any

from src.bot.keyboards import callback_button, inline_keyboard, link_button
from src.repositories.entrant_repository import EntrantRepository
from src.services.bot_replies import BotReplier
from src.services.career_guidance import (
    DIRECTIONS,
    LEVEL_BACHELOR,
    LEVEL_LABELS,
    LEVEL_MASTER,
    CareerAnswers,
)

logger = logging.getLogger(__name__)


# Токен ссылки на стенде. Регистр не важен: ссылку могли набрать руками.
ENTRANT_START_TOKEN = "entrant"

ENTRANT_WELCOME = (
    "👋 Дорогой абитуриент, приветствуем тебя на платформе института ИРИП!\n"
    "\n"
    "Этот бот поможет лучше узнать наш Институт, расскажет о предстоящих мероприятиях "
    "для абитуриентов и будет помогать тебе весь период обучения, когда ты поступишь!\n"
    "\n"
    "Прямо сейчас ты можешь:\n"
    "📌 Пройти тест на профориентацию — бот задаст несколько вопросов и предложит "
    "тебе самые подходящие направления подготовки для поступления\n"
    "📌 Посетить страницу нашего Института на сайте РТУ МИРЭА и получить список всех "
    "социальных сетей, которые мы ведём\n"
    "📌 Задать вопрос — и руководство Института ответит на него в ближайшее время"
)

INSTITUTE_URL = (
    "https://www.mirea.ru/education/the-institutes-and-faculties/"
    "institut-radioelektroniki-i-industrialnogo-programmirovaniya/about-the-institute/"
)
GUIDE_URL = "https://priem.mirea.ru/guide?institute=irip"

INFRASTRUCTURE_URL = (
    "https://www.mirea.ru/education/the-institutes-and-faculties/"
    "institut-radioelektroniki-i-industrialnogo-programmirovaniya/infrastruktura/"
)
PARTNERS_URL = (
    "https://www.mirea.ru/education/the-institutes-and-faculties/"
    "institut-radioelektroniki-i-industrialnogo-programmirovaniya/predpriyatiya-partnyery/"
)
_MEGALAB_URL = "https://www.mirea.ru/education/megalaboratories/"

UNAVAILABLE_MESSAGE = "Временно недоступно"

# Мегалаборатории со страницы «Инфраструктура» института: (эмодзи, название,
# что там делают, страница). Без своей страницы на mirea.ru — пустая ссылка.
MEGALABS: tuple[tuple[str, str, str, str], ...] = (
    (
        "📡",
        "Мегалаборатория «Радиоэлектронные технологии»",
        "комплекс лабораторий для практики по современным и перспективным "
        "радиоэлектронным технологиям",
        _MEGALAB_URL + "megalaboratoriya-radioelektronnye-tekhnologii/",
    ),
    (
        "🎬",
        "Мегалаборатория цифрового телевидения, саунд-технологий и медиасвязи",
        "медиастудийный полигон, созданный вместе с ВГТРК",
        _MEGALAB_URL
        + "megalaboratoriya-tsifrovogo-televideniya-saund-tekhnologiy-i-mediasvyazi/",
    ),
    (
        "💡",
        "Мегалаборатория лазерных технологий",
        "лазерные комплексы для обработки и гравировки, оптические стенды "
        "и фемтосекундный лазер",
        "",
    ),
    (
        "🏭",
        "Мегалаборатория цифровых и аддитивных технологий в машиностроении",
        "полный цикл производства: от 3D-модели и 3D-печати до станков с ЧПУ "
        "и VR-моделирования",
        "",
    ),
)


def labs_message() -> str:
    lines = [
        "🔬 <b>Мегалаборатории ИРИП</b>",
        "",
        "Мегалаборатории объединяют оборудование нескольких кафедр — здесь учатся "
        "и ведут проекты студенты всех курсов.",
    ]
    for emoji, title, about, url in MEGALABS:
        name = f"<b>{html.escape(title, quote=False)}</b>"
        if url:
            name = f'<a href="{html.escape(url)}">{name}</a>'
        lines += ["", f"{emoji} {name} — {html.escape(about, quote=False)}"]
    return "\n".join(lines)

# --- кнопки ------------------------------------------------------------------------
#
# Payload короткий: у Telegram на `callback_data` 64 байта. Ответы теста лежат в нём
# же (битовые маски), поэтому состояния разговора у теста нет.

ENTRANT_CALLBACK_PREFIX = "ent:"
ACTION_TEST = "test"  # начать тест новым сообщением
ACTION_LABS = "labs"
ACTION_SOCIAL = "social"
ACTION_STEP1 = "s1"  # вернуться к первому шагу в том же сообщении
ACTION_LEVEL = "lv"  # ent:lv:{уровень} -- выбрана форма обучения
ACTION_DIRECTIONS = "dir"  # ent:dir:{уровень}:{маска направлений}
ACTION_EXAMS = "ex"  # ent:ex:{маска направлений}:{маска экзаменов}
ACTION_RESULT = "res"  # ent:res:{уровень}:{маска направлений}:{маска экзаменов}

CHOSEN_MARK = "✓ "
BACK_LABEL = "« Назад"
NEXT_LABEL = "Далее »"
RESULT_LABEL = "Показать результат »"

# Мессенджеры режут длинные сообщения (MAX — 4000 символов); список программ
# обрывается раньше, а за полным списком отправляем в гид.
_RESULT_TEXT_LIMIT = 3500

EMPTY_RESULT_MESSAGE = (
    "К сожалению, нет ни одной программы обучения, соответствующей выбранным "
    "вступительным экзаменам. Попробуйте выбрать другие экзамены или направления."
)


def is_entrant_start(payload: str | None) -> bool:
    return (payload or "").strip().casefold() == ENTRANT_START_TOKEN


def is_entrant_callback(payload: str | None) -> bool:
    return str(payload or "").startswith(ENTRANT_CALLBACK_PREFIX)


def _payload(*parts: object) -> str:
    return ENTRANT_CALLBACK_PREFIX + ":".join(str(part) for part in parts)


def _label(text: str, chosen: bool) -> str:
    return f"{CHOSEN_MARK}{text}" if chosen else text


def _pairs(buttons: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    return [buttons[i : i + 2] for i in range(0, len(buttons), 2)]


def welcome_rows() -> list[list[dict[str, Any]]]:
    return [
        [
            callback_button("🧭 Профориентация", _payload(ACTION_TEST)),
            callback_button("🔬 Лаборатории", _payload(ACTION_LABS)),
        ],
        # «Соц. сети» вернутся, когда будет готов список; нажатие на кнопку из
        # уже отправленных сообщений по-прежнему отвечает «Временно недоступно».
        [
            link_button("🌐 Страница ИРИП", INSTITUTE_URL),
            link_button("🤝 Партнёры", PARTNERS_URL),
        ],
    ]


class EntrantService:
    def __init__(self, repo: EntrantRepository) -> None:
        self.repo = repo

    async def is_entrant(self, channel: str, user_id: int) -> bool:
        return await self.repo.get_by_messenger(channel, user_id) is not None

    async def handle_start(
        self,
        *,
        channel: str,
        user_id: int,
        user: dict[str, Any],
        replier: BotReplier,
    ) -> dict[str, Any]:
        """Записывает абитуриента и отправляет приветствие.

        Приветствие уходит и при повторном скане: человек открыл бота заново и
        должен увидеть, что тот живой, а не пустой экран.
        """
        entrant, created = await self.repo.register_start(channel, user_id, user)
        logger.info(
            "entrant start: channel=%s user_id=%s entrant=%s new=%s",
            channel,
            user_id,
            entrant.id,
            created,
        )
        sent = await replier.send(
            {"user_id": int(user_id)},
            ENTRANT_WELCOME,
            keyboard=inline_keyboard(welcome_rows()),
        )
        return {
            "status": "ok" if sent else "error",
            "entrant_id": entrant.id,
            "created": created,
        }


class EntrantBotService(BotReplier):
    """Кнопки абитуриента. Профиль не нужен: нажать их может кто угодно."""

    async def handle_callback(
        self, user_id: int, payload: str, callback_id: str | None = None
    ) -> dict[str, Any]:
        parts = payload[len(ENTRANT_CALLBACK_PREFIX) :].split(":")
        action, args = parts[0], parts[1:]
        target = {"user_id": int(user_id)}
        try:
            if action == ACTION_LABS:
                await self._answer(callback_id, notification="")
                rows = [[link_button("🔗 Вся инфраструктура ИРИП", INFRASTRUCTURE_URL)]]
                await self.send(target, labs_message(), keyboard=inline_keyboard(rows))
                return {"status": "labs"}
            if action == ACTION_SOCIAL:
                await self._answer(callback_id, notification="")
                await self.send(target, UNAVAILABLE_MESSAGE)
                return {"status": "unavailable"}
            if action == ACTION_TEST:
                await self._answer(callback_id, notification="")
                text, rows = self._step1()
                await self.send(target, text, keyboard=inline_keyboard(rows))
                return {"status": "asked", "step": 1}
            if action == ACTION_STEP1:
                return await self._redraw(callback_id, *self._step1(), step=1)
            if action == ACTION_LEVEL:
                return await self._redraw(
                    callback_id, *self._step2(CareerAnswers(_level(args[0]))), step=2
                )
            if action == ACTION_DIRECTIONS:
                answers = CareerAnswers(_level(args[0]), _mask(args[1]))
                return await self._redraw(callback_id, *self._step2(answers), step=2)
            if action == ACTION_EXAMS:
                answers = CareerAnswers(LEVEL_BACHELOR, _mask(args[0]), _mask(args[1]))
                return await self._redraw(callback_id, *self._step3(answers), step=3)
            if action == ACTION_RESULT:
                answers = CareerAnswers(
                    _level(args[0]), _mask(args[1]), _mask(args[2])
                )
                return await self._result(target, callback_id, answers)
        except (IndexError, ValueError):
            pass
        logger.info("unknown entrant callback: %s", payload)
        await self._answer(callback_id, notification="")
        return {"status": "ignored"}

    async def _redraw(
        self,
        callback_id: str | None,
        text: str,
        rows: list[list[dict[str, Any]]],
        *,
        step: int,
    ) -> dict[str, Any]:
        # Шаги теста перерисовывают одно и то же сообщение: в ленте не копится
        # по сообщению на каждую галочку.
        await self._answer(
            callback_id,
            notification="",
            message=self._replace_with_keyboard(text, rows),
        )
        return {"status": "asked", "step": step}

    # -- шаги ---------------------------------------------------------------------------

    @staticmethod
    def _step1() -> tuple[str, list[list[dict[str, Any]]]]:
        rows = [
            [callback_button(LEVEL_LABELS[level], _payload(ACTION_LEVEL, level))]
            for level in (LEVEL_BACHELOR, LEVEL_MASTER)
        ]
        return "<b>Тест на профориентацию</b>\n\nШаг 1. Выберите форму обучения", rows

    @staticmethod
    def _step2(answers: CareerAnswers) -> tuple[str, list[list[dict[str, Any]]]]:
        level, mask = answers.level, answers.direction_mask
        buttons = [
            callback_button(
                _label(direction, bool(mask & (1 << index))),
                _payload(ACTION_DIRECTIONS, level, mask ^ (1 << index)),
            )
            for index, direction in enumerate(DIRECTIONS)
        ]
        # Экзамены отбирают программы только у бакалавриата — магистратуре третий
        # шаг не нужен, как и на стенде.
        next_payload = (
            _payload(ACTION_EXAMS, mask, 0)
            if level == LEVEL_BACHELOR
            else _payload(ACTION_RESULT, level, mask, 0)
        )
        next_label = NEXT_LABEL if level == LEVEL_BACHELOR else RESULT_LABEL
        rows = _pairs(buttons) + [
            [
                callback_button(BACK_LABEL, _payload(ACTION_STEP1)),
                callback_button(next_label, next_payload),
            ]
        ]
        text = (
            f"<b>Тест на профориентацию</b> · {LEVEL_LABELS[level]}\n\n"
            "Шаг 2. Выберите интересующее направление\n"
            "(одно или несколько)"
        )
        return text, rows

    @staticmethod
    def _step3(answers: CareerAnswers) -> tuple[str, list[list[dict[str, Any]]]]:
        dmask, emask = answers.direction_mask, answers.exam_mask
        buttons = [
            callback_button(
                _label(exam, bool(emask & (1 << index))),
                _payload(ACTION_EXAMS, dmask, emask ^ (1 << index)),
            )
            for index, exam in enumerate(answers.exam_options())
        ]
        rows = _pairs(buttons) + [
            [
                callback_button(BACK_LABEL, _payload(ACTION_DIRECTIONS, LEVEL_BACHELOR, dmask)),
                callback_button(
                    RESULT_LABEL, _payload(ACTION_RESULT, LEVEL_BACHELOR, dmask, emask)
                ),
            ]
        ]
        text = (
            f"<b>Тест на профориентацию</b> · {LEVEL_LABELS[LEVEL_BACHELOR]}\n\n"
            "Шаг 3. Выберите экзамены для поступления\n"
            "(несколько вариантов; можно пропустить)"
        )
        return text, rows

    async def _result(
        self,
        target: dict[str, Any],
        callback_id: str | None,
        answers: CareerAnswers,
    ) -> dict[str, Any]:
        # Сообщение с шагами превращается в итог ответов без кнопок, а программы
        # приходят отдельным сообщением: пролистав ленту, человек видит и то, и другое.
        await self._answer(
            callback_id,
            notification="",
            message=self._replace_and_clear_keyboard(self._answers_text(answers)),
        )
        found = answers.results()
        rows = [
            [
                callback_button("Пройти заново", _payload(ACTION_TEST)),
                link_button("Гид по специальностям", GUIDE_URL),
            ]
        ]
        await self.send(target, self._results_text(found), keyboard=inline_keyboard(rows))
        return {"status": "result", "programs": len(found)}

    @staticmethod
    def _answers_text(answers: CareerAnswers) -> str:
        lines = [
            f"Форма обучения: {LEVEL_LABELS[answers.level]}",
            f"Направления: {', '.join(answers.directions) or 'любые'}",
        ]
        if answers.level == LEVEL_BACHELOR:
            lines.append(f"Экзамены: {', '.join(answers.exams) or 'без ответа'}")
        body = html.escape("\n".join(lines), quote=False)
        return f"<b>Тест на профориентацию</b>\n\n{body}"

    @staticmethod
    def _results_text(found: list[dict[str, Any]]) -> str:
        if not found:
            return EMPTY_RESULT_MESSAGE
        text = f"<b>Подходящие программы: {len(found)}</b>\n"
        for index, program in enumerate(found):
            score = program.get("passing_score")
            line = (
                f'\n• <a href="{html.escape(program["url"])}">'
                f"{html.escape(program['name'], quote=False)}</a> — "
                f"{html.escape(program['code'], quote=False)}"
                + (f", проходной балл {score}" if score else "")
            )
            if len(text) + len(line) > _RESULT_TEXT_LIMIT:
                text += (
                    f"\n\n…и ещё {len(found) - index} — полный список в гиде "
                    "по специальностям"
                )
                break
            text += line
        return text


def _level(value: str) -> str:
    if value not in LEVEL_LABELS:
        raise ValueError(value)
    return value


def _mask(value: str) -> int:
    mask = int(value)
    if mask < 0 or mask >= 1 << 20:
        raise ValueError(value)
    return mask
