from __future__ import annotations

import logging
from typing import Any

from src.bot.keyboards import callback_button, inline_keyboard
from src.services.bot_replies import BotReplier
from src.services.channels import CHANNEL_MAX, channel_label
from src.services.login_state import (
    CLAIM_TTL_SECONDS,
    STAGE_GROUP,
    STAGE_NAME,
    LoginStateStore,
)
from src.services.max_client import MaxClient
from src.services.student_survey_service import StudentSurveyService
from src.services.personal_statistics import personal_menu
from src.services.users_client import (
    AUDIENCE_STAFF,
    AUDIENCE_STUDENT,
    UsersClient,
    UsersServiceError,
)

logger = logging.getLogger(__name__)


LOGIN_CALLBACK_PREFIX = "login:"

# Кем человек назвался кнопкой в приветствии. Куратор-преподаватель и куратор-студент
# жмут одну и ту же «Куратор»: в системе у обоих есть роль сверх «Студента», поэтому
# ищутся они вместе — одним поиском по сотрудникам.
ROLE_CURATOR = "curator"
ROLE_STUDENT = "student"

_AUDIENCE_BY_ROLE = {ROLE_CURATOR: AUDIENCE_STAFF, ROLE_STUDENT: AUDIENCE_STUDENT}


# Первое, что видит пользователь после /start, — поэтому бот здесь и
# представляется: в MAX и Telegram имя бота видно не всегда.
_WELCOME = (
    "Здравствуйте! Бот ИРИС — это ассистент для взаимодействия с внутренней "
    "системой института, обеспечивающей удобную коммуникацию между преподавателями "
    "и студентами всех кафедр\n"
    "\n"
    "Сейчас запущена регистрация для кураторов и студентов. Кураторам-преподавателям "
    "и кураторам-студентам для успешной регистрации необходимо нажать на кнопку "
    "«Куратор», студентам — на кпопку «Студент»"
)

CURATOR_BUTTON_LABEL = "Куратор"
STUDENT_BUTTON_LABEL = "Студент"


# Отдельным сообщением после выбора кнопки: приветствие рассказывает о боте, а шаг
# диалога — что от человека нужно прямо сейчас. Тексты разные, потому что разное и
# обращение: к куратору на «вы», к поступившему — с поздравлением.
_CURATOR_PROMPT = (
    "Уважаемый куратор, для регистрации в системе необходимо ввести ваше полное ФИО "
    "(например: Иванов Иван Иванович)"
)

_STUDENT_PROMPT = (
    "Дорогой студент, поздравляем тебя с поступлением! Для успешной регистрации "
    "следующим сообщением необходимо ввести ФИО (например: Иванов Иван Иванович)"
)

_PROMPT_BY_ROLE = {ROLE_CURATOR: _CURATOR_PROMPT, ROLE_STUDENT: _STUDENT_PROMPT}


# Длинный ввод в сообщении об ошибке обрезаем: человек присылает боту и целые абзацы,
# а показать нужно то, что бот искал, а не весь текст обратно.
_TYPED_ECHO_LIMIT = 120


def _echo(typed: str) -> str:
    """Введённое человеком в том виде, в каком его не стыдно показать обратно."""
    text = " ".join((typed or "").split())
    if len(text) > _TYPED_ECHO_LIMIT:
        text = text[: _TYPED_ECHO_LIMIT - 1].rstrip() + "…"
    return text


def not_found_message(typed: str = "") -> str:
    """Сообщение о промахе поиска — с тем, что человек ввёл.

    Введённое повторяется намеренно: чаще всего ошибка видна с первого взгляда
    (лишний пробел, опечатка), а без эха человек перечитывает своё же сообщение.

    Остаётся только для ветки «Куратор»: сотрудники в базе есть все, и промах у них
    почти всегда опечатка. У студента промах означает другое — его просто не успели
    завести, — и там вместо этого текста предлагается заявка.
    """
    name = _echo(typed)
    return (
        f"Профиль «{name}» не найден — возможно, вы совершили опечатку. "
        "Пожалуйста, попробуйте ввести ваше полное имя заново!\n"
        "\n"
        "Если данные указаны верно, но возникает эта ошибка — для обращения к "
        "администратору введите команду /admin_help"
    )


# --- заявка на регистрацию -------------------------------------------------------------
#
# Не всех студентов (прежде всего магистров) успевают завести в системе, поэтому у них
# поиск по ФИО промахивается не по их вине. Разговор здесь не обрывается: человек
# подтверждает своё ФИО, называет учебную группу, и заявку разбирает администратор.

REQUEST_CONFIRM_BUTTON = "Да, это я"
REQUEST_EDIT_BUTTON = "Исправить"
GROUP_YES_BUTTON = "Да"
GROUP_RETRY_BUTTON = "Ввести заново"


def request_confirm_message(typed: str) -> str:
    """«Это вы?» под ФИО, которого в системе нет.

    Про отсутствие профиля говорим сразу и без тревоги: иначе подтверждение выглядит
    как признание ошибки, а человек всего лишь поступил недавно.
    """
    return (
        f"{_echo(typed)} — это вы?\n"
        "\n"
        "Такого профиля пока нет в системе — это нормально, если вы поступили "
        "недавно. Подтвердите ФИО, и мы отправим заявку на регистрацию "
        "администратору."
    )


GROUP_PROMPT = (
    "Напишите свою учебную группу одним сообщением — например: ИКБО-01-24"
)


def group_confirm_message(title: str) -> str:
    return f"Ваша группа — «{title}»?"


GROUP_PICK_MESSAGE = "Нашли несколько подходящих групп. Выберите свою:"


def group_unknown_message(typed: str) -> str:
    """Группу не узнали — но это не повод не пустить человека дальше."""
    return (
        f"Такой группы в справочнике нет: «{_echo(typed)}»\n"
        "\n"
        "Можно оставить как есть — тогда группу уточнит администратор — или ввести "
        "название заново."
    )


def group_keep_button(typed: str) -> str:
    return _clip_label(f"Оставить «{_echo(typed)}»")


def group_too_many_message(typed: str) -> str:
    return (
        f"По запросу «{_echo(typed)}» нашлось слишком много групп. "
        "Уточните название — например: ИКБО-01-24"
    )


def _named(full_name: str, group: str) -> str:
    """Строка «кто и откуда» — общая для всех сообщений о заявке."""
    name = _echo(full_name)
    return f"{name}, группа {group}" if group else name


def request_created_message(full_name: str, group: str) -> str:
    return (
        "✅ Заявка отправлена администратору.\n"
        "\n"
        f"{_named(full_name, group)}.\n"
        "Мы напишем сюда, как только её рассмотрят."
    )


def request_pending_message(full_name: str, group: str) -> str:
    return (
        "Ваша заявка на регистрацию уже отправлена администратору — ожидайте "
        "ответа.\n"
        "\n"
        f"{_named(full_name, group)}.\n"
        "Если в заявке ошибка, вызовите администратора командой /admin_help"
    )


def request_approved_message(full_name: str, group: str) -> str:
    """Одобрение. Имя и группу называем намеренно: администратор мог их поправить."""
    return (
        "✅ Ваша заявка одобрена, вы зарегистрированы в системе.\n"
        "\n"
        f"{_named(full_name, group)}."
    )


def request_rejected_message(reason: str = "") -> str:
    lines = ["К сожалению, заявка на регистрацию отклонена."]
    if reason.strip():
        # Блок появляется только с текстом: «Причина:» без причины звучит грубее
        # молчания.
        lines.append(f"Причина: {reason.strip()}")
    lines += [
        "",
        "Если это ошибка — введите /start и попробуйте ещё раз или вызовите "
        "администратора командой /admin_help",
    ]
    return "\n".join(lines)


# Черновик заявки живёт в кэше и истекает: заявки в этот момент ещё нет, и
# восстанавливать шаг неоткуда — честнее вернуть человека к началу.
CLAIM_EXPIRED_MESSAGE = (
    "Регистрация прервалась — слишком много времени прошло между сообщениями.\n"
    "Начнём заново."
)

ORPHAN_MESSAGE = (
    "Не понял сообщение. Для регистрации введите /start, для вызова "
    "администратора — /admin_help"
)


RATE_LIMITED_MESSAGE = (
    "Слишком много попыток ввода ФИО\n"
    "Пожалуйста, попробуйте позже или обратитесь к администратору"
)


# --- регистрация по одноразовой ссылке ------------------------------------------------
#
# Ссылку выдаёт администратор в интерфейсе, человек открывает её и попадает на
# `/start` с токеном. Профиль в токене уже назван, поэтому ни приветствия с выбором
# роли, ни ввода ФИО здесь нет — бот сразу привязывает аккаунт.
#
# Причина отказа человеку важна: «ссылка устарела» и «ссылка уже использована» ведут
# к разным действиям — в первом случае нужна новая ссылка, во втором, скорее всего,
# ничего не нужно. Поэтому текст свой на каждый статус, а не один общий.

_INVITE_FAILURE_MESSAGES: dict[str, str] = {
    "expired": "Срок действия ссылки истёк.",
    "used": "Ссылка уже использована.",
    "revoked": "Ссылка отозвана.",
    "not_found": "Ссылка недействительна.",
    "conflict": (
        "По этой ссылке зарегистрироваться не получилось: профиль или ваш аккаунт "
        "уже привязаны."
    ),
    "ineligible": "Профиль из ссылки сейчас недоступен для регистрации.",
    "error": (
        "Не удалось проверить ссылку из-за временной ошибки сервиса. "
        "Попробуйте открыть её ещё раз чуть позже."
    ),
}

_INVITE_FALLBACK_HINT = (
    "\n\nПопросите администратора выдать новую ссылку или зарегистрируйтесь обычным "
    "способом — ниже."
)


def invite_failure_message(status: str) -> str:
    """Что показать человеку, у которого ссылка не сработала."""
    reason = _INVITE_FAILURE_MESSAGES.get(status, _INVITE_FAILURE_MESSAGES["not_found"])
    return f"{reason}{_INVITE_FALLBACK_HINT}"


def invite_bound_message(full_name: str) -> str:
    """Подтверждение регистрации по ссылке — с именем профиля, к которому привязали.

    Имя здесь не украшение: по ссылке человек не выбирал себя из списка и иначе не
    узнал бы, что попал не в свой профиль.
    """
    name = " ".join((full_name or "").split())
    return f"✅ Вы зарегистрированы как {name}." if name else "✅ Вы зарегистрированы."

_BUTTON_LABEL_LIMIT = 64


def _clip_label(label: str) -> str:
    """Обрезает подпись кнопки: у мессенджеров она ограничена, и длинная не влезает."""
    if len(label) > _BUTTON_LABEL_LIMIT:
        return label[: _BUTTON_LABEL_LIMIT - 1].rstrip() + "…"
    return label


def already_registered_message(full_name: str = "") -> str:
    text = "Вы уже зарегистрированы в системе"
    return f"{text} как {full_name}." if full_name else f"{text}."


def _given_name(profile: dict[str, Any]) -> str:
    """Собирает «Имя Отчество» для обращения к человеку."""
    parts = [
        str(profile.get("first_name") or "").strip(),
        str(profile.get("patronymic") or "").strip(),
    ]
    name = " ".join(part for part in parts if part)
    if name:
        return name
    # У профилей, заведённых одной строкой ФИО, отдельных полей имени нет:
    # берём второе и третье слово, первое — фамилия.
    return " ".join(str(profile.get("full_name") or "").split()[1:3])


def registered_message(profile: dict[str, Any]) -> str:
    """Приветствие после успешной регистрации со ссылкой на личную папку."""
    name = _given_name(profile)
    lines = [
        f"Добро пожаловать, {name}! 👋" if name else "Добро пожаловать! 👋",
        "Вы успешно зарегистрированы. В конце августа вам будет выдан доступ "
        "к сайту платформы.",
    ]
    folder_url = str(profile.get("personal_folder_url") or "").strip()
    if folder_url:
        # Папка заполнена не у всех сотрудников; без ссылки блок просто опускаем,
        # чтобы не обещать «вот ссылка» и не показывать пустоту.
        lines += ["", "Ссылка на вашу личную папку:", folder_url]
    return "\n".join(lines)


def parse_login_payload(payload: str) -> tuple[str, int | str | None] | None:
    """Разбирает payload кнопки регистрации.

    Аргумент у действий разный: у `confirm`/`pick` это номер профиля, у `grp` — номер
    учебной группы, у `role` — нажатая кнопка приветствия. Её в число не приводим:
    там его никогда и не было. У остальных действий аргумента нет вовсе —
    подтверждённое ФИО и введённое название группы в 64 байта payload не влезают и
    живут в состоянии разговора.
    """
    if not payload.startswith(LOGIN_CALLBACK_PREFIX):
        return None
    parts = payload[len(LOGIN_CALLBACK_PREFIX) :].split(":")
    action = parts[0]
    if action == "role" and len(parts) == 2:
        return action, parts[1]
    if action in ("confirm", "pick", "grp") and len(parts) == 2:
        try:
            return action, int(parts[1])
        except ValueError:
            return action, None
    return action, None


class LoginBotService(BotReplier):

    def __init__(
        self,
        max_client: MaxClient,
        users_client: UsersClient,
        login_state: LoginStateStore,
        channel: str = CHANNEL_MAX,
        dialog_service: Any | None = None,
        registration_requests: Any | None = None,
    ) -> None:
        super().__init__(max_client, channel=channel, dialog_service=dialog_service)
        self.users_client = users_client
        self.login_state = login_state
        # Заявки нужны только студенческой ветке. `None` — сборка без сессии БД
        # (например, в тестах старого сценария): тогда промах поиска ведёт себя
        # ровно как прежде, а не падает.
        self.requests = registration_requests
        # Опрос начинается там же, где заканчивается регистрация студента, и живёт на
        # тех же зависимостях — поэтому собирается здесь, а не приходит извне.
        self.survey = StudentSurveyService(
            max_client,
            users_client,
            login_state,
            channel=channel,
            dialog_service=dialog_service,
        )

    async def handle_start(
        self, user_id: int | None, target: dict[str, Any], payload: str = ""
    ) -> dict[str, Any]:
        if user_id is None or not target.get("user_id"):
            logger.info(
                "registration start ignored outside a private chat: user_id=%s target=%s",
                user_id,
                target,
            )
            return {"status": "ignored"}
        bound = await self.bound_profile(int(user_id))
        if bound is not None:
            # Токен у уже привязанного аккаунта не гасим: он бы сгорел впустую, а
            # человеку всё равно нечего регистрировать. Ссылка останется живой для
            # того, кому её и выдавали.
            await self.login_state.clear(int(user_id), self.channel)
            await self._cancel_request(int(user_id), "зарегистрировался самостоятельно")
            return await self._greet_registered(int(user_id), bound)
        token = (payload or "").strip()
        if token:
            result = await self._redeem_invite(int(user_id), token)
            if result is not None:
                return result
        # Ссылку проверяем раньше заявки: прямое действие администратора важнее
        # ожидания в очереди, а сгоревшая ссылка просто вернёт человека сюда.
        pending = await self._active_request(int(user_id))
        if pending is not None:
            await self.send(
                {"user_id": int(user_id)},
                request_pending_message(
                    pending.effective_full_name, pending.effective_group_title
                ),
            )
            return {"status": "request_pending", "request_id": pending.id}
        if await self.login_state.is_rate_limited(int(user_id), self.channel):
            logger.warning(
                "registration start rate-limited: channel=%s user_id=%s",
                self.channel,
                user_id,
            )

            await self.login_state.clear(int(user_id), self.channel)
            await self.send({"user_id": int(user_id)}, RATE_LIMITED_MESSAGE)
            return {"status": "rate_limited"}

        await self.login_state.clear_pending(int(user_id), self.channel)

        # Ввод ФИО начинается не здесь, а с нажатия кнопки: пока человек не сказал,
        # кто он, непонятно, среди кого его искать и как к нему обращаться.
        if not await self.send(
            {"user_id": int(user_id)}, _WELCOME, keyboard=self._role_keyboard()
        ):
            return {"status": "error"}
        return {"status": "ok"}

    async def _redeem_invite(self, user_id: int, token: str) -> dict[str, Any] | None:
        """Пробует зарегистрировать по одноразовой ссылке.

        `None` означает «не вышло, продолжайте обычной регистрацией»: причина уже
        отправлена человеку, а следом ему покажут приветствие с выбором роли. Так
        сломанная ссылка не оставляет собеседника в тупике.
        """
        try:
            result = await self.users_client.login_redeem_invite(
                token, int(user_id), channel=self.channel
            )
        except UsersServiceError:
            logger.warning("invite redeem failed", exc_info=True)
            result = {"status": "error"}

        status = str(result.get("status") or "")
        profile_id = result.get("profile_id")
        if status != "ok" or not isinstance(profile_id, int):
            logger.info(
                "registration invite refused (%s): channel=%s user_id=%s",
                status or "error",
                self.channel,
                user_id,
            )
            await self.send({"user_id": int(user_id)}, invite_failure_message(status))
            return None

        await self.login_state.clear(int(user_id), self.channel)
        await self.login_state.reset_attempts(int(user_id), self.channel)
        await self._cancel_request(int(user_id), "зарегистрирован по ссылке")
        await self._merge_dialog_after_bind(int(user_id), int(profile_id))
        logger.info(
            "invite redeem ok: channel=%s user_id=%s profile_id=%s",
            self.channel,
            user_id,
            profile_id,
        )

        profile = result.get("profile") or {}
        if result.get("is_student"):
            # Поступившему — короткое подтверждение и сразу опрос: приветствие
            # сотрудника обещало бы доступ к сайту и личную папку, которых у него нет.
            await self.send(
                {"user_id": int(user_id)},
                invite_bound_message(str(profile.get("full_name") or "")),
            )
            await self.survey.start(int(user_id), int(profile_id))
            return {"status": "ok", "profile_id": profile_id, "survey": True}

        await self.send({"user_id": int(user_id)}, registered_message(profile))
        return {"status": "ok", "profile_id": profile_id}

    async def is_awaiting(self, user_id: int) -> bool:
        return await self.login_state.is_awaiting(int(user_id), self.channel)

    async def handle_inbound_text(self, user_id: int, text: str) -> dict[str, Any]:
        """Раздаёт входящее сообщение по стадии разговора.

        Флаг ожидания один на всю регистрацию и о шагах внутри неё ничего не знает,
        поэтому решает стадия: иначе название учебной группы ушло бы в поиск по ФИО.
        """
        stage = await self.login_state.get_stage(int(user_id), self.channel)
        if stage == STAGE_GROUP:
            return await self.handle_inbound_group(int(user_id), text)
        return await self.handle_inbound_name(int(user_id), text)

    async def handle_orphan_text(self, user_id: int) -> dict[str, Any]:
        """Отвечает тому, чей разговор бот уже не помнит.

        Состояние регистрации живёт в кэше и истекает, а заявки в этот момент может
        ещё не быть — восстановить шаг тогда неоткуда. Молчать нельзя: человек
        остался в разговоре, который бот забыл.
        """
        if await self.bound_profile(int(user_id)) is not None:
            # Зарегистрированный пишет боту как человеку: эту переписку ведёт
            # сотрудник на сайте, и автоответ здесь только мешал бы.
            return {"status": "ignored"}
        pending = await self._active_request(int(user_id))
        if pending is not None:
            await self.send(
                {"user_id": int(user_id)},
                request_pending_message(
                    pending.effective_full_name, pending.effective_group_title
                ),
            )
            return {"status": "request_pending", "request_id": pending.id}
        if await self._awaiting_admin(int(user_id)):
            # Человек вызвал администратора и рассказывает, что у него не вышло.
            # Отвечать ему «не понял сообщение» на каждую реплику -- худшее, что
            # можно сделать: ответить должен сотрудник, и он это уже видит.
            return {"status": "ignored"}
        attempts = await self.login_state.register_attempt(int(user_id), self.channel)
        if attempts > self.login_state.attempt_limit:
            # Отвечать одно и то же на каждое сообщение — тот же спам, что и молчать.
            return {"status": "rate_limited"}
        await self.send({"user_id": int(user_id)}, ORPHAN_MESSAGE)
        return {"status": "orphan"}

    async def handle_inbound_name(self, user_id: int, text: str) -> dict[str, Any]:
        target = {"user_id": int(user_id)}
        name = (text or "").strip()

        role = await self.login_state.get_role(int(user_id), self.channel)
        if role not in _AUDIENCE_BY_ROLE:
            # Кнопку не нажимали или её выбор успел истечь. Спрашивать «кто вы» после
            # уже введённого ФИО поздно — возвращаемся к приветствию, а не к ошибке:
            # «профиль не найден» здесь соврало бы, искать-то было негде.
            logger.info(
                "ФИО received without a chosen role: channel=%s user_id=%s",
                self.channel,
                user_id,
            )
            await self.login_state.clear(int(user_id), self.channel)
            await self.send(target, _WELCOME, keyboard=self._role_keyboard())
            return {"status": "role_required"}

        attempts = await self.login_state.register_attempt(int(user_id), self.channel)
        if attempts > self.login_state.attempt_limit:
            logger.warning(
                "login ФИО attempts exhausted: channel=%s user_id=%s attempts=%s",
                self.channel,
                user_id,
                attempts,
            )
            await self.login_state.clear(int(user_id), self.channel)
            await self.send(target, RATE_LIMITED_MESSAGE)
            return {"status": "rate_limited"}

        try:
            candidates = await self.users_client.login_search(
                name, channel=self.channel, audience=_AUDIENCE_BY_ROLE[role]
            )
        except UsersServiceError:
            logger.warning("login_search failed", exc_info=True)
            await self.send(target, not_found_message(name))
            return {"status": "error"}

        if not candidates:
            if role == ROLE_STUDENT and self.requests is not None:
                # Магистров и поздние зачисления в базу часто не успевают завести.
                # Для них промах — не опечатка, а отсутствие данных, и предлагать
                # «введите ещё раз» значит отправить человека по кругу.
                return await self._offer_request(target, int(user_id), name)
            await self.login_state.set_awaiting(int(user_id), self.channel)
            await self.send(target, not_found_message(name))
            return {"status": "not_found"}

        await self.login_state.set_pending(
            int(user_id), [c["profile_id"] for c in candidates], self.channel
        )
        await self.login_state.set_awaiting(int(user_id), self.channel)
        if len(candidates) == 1:
            await self._send_confirmation(target, candidates[0])
            return {"status": "confirm"}

        await self._send_pick_list(target, candidates)
        return {"status": "pick"}

    async def handle_callback(
        self, user_id: int, payload: str, callback_id: str | None = None
    ) -> dict[str, Any]:
        parsed = parse_login_payload(payload)
        if parsed is None:
            return {"status": "ignored"}
        action, argument = parsed

        if action == "role":
            return await self._handle_role(user_id, argument, callback_id)

        if action == "cancel":
            # После «Отмена» человек вводит ФИО заново, поэтому и текст здесь тот же,
            # что при выборе роли, а не сообщение об ошибке. Черновик заявки при этом
            # забываем, а выбранную роль оставляем: её человек уже назвал.
            await self.login_state.clear_claim(int(user_id), self.channel)
            await self.login_state.set_awaiting(int(user_id), self.channel)
            await self._answer(
                callback_id,
                message=self._replace_and_clear_keyboard(
                    await self._prompt_for(user_id)
                ),
            )
            return {"status": "cancelled"}

        if action == "req":
            return await self._handle_request_confirm(user_id, callback_id)

        if action == "grp":
            # Аргумент здесь — номер учебной группы, поэтому разбираем его до общей
            # ветки: ниже такое же целое означает уже номер профиля.
            group_id = argument if isinstance(argument, int) else None
            return await self._handle_group_choice(user_id, group_id, callback_id)

        if action == "grpraw":
            return await self._handle_group_raw(user_id, callback_id)

        if action == "grpno":
            return await self._handle_group_retry(user_id, callback_id)

        profile_id = argument if isinstance(argument, int) else None

        if action == "pick":
            return await self._handle_pick(user_id, profile_id, callback_id)

        if action == "confirm":
            return await self._handle_confirm(user_id, profile_id, callback_id)

        logger.info("unknown login action: %s", action)
        await self._answer(
            callback_id, message=self._replace_and_clear_keyboard(not_found_message())
        )
        return {"status": "ignored"}

    # -- helpers ---------------------------------------------------------------------

    @staticmethod
    def _role_keyboard() -> list[Any]:
        return inline_keyboard(
            [
                [
                    callback_button(
                        CURATOR_BUTTON_LABEL,
                        f"{LOGIN_CALLBACK_PREFIX}role:{ROLE_CURATOR}",
                    ),
                    callback_button(
                        STUDENT_BUTTON_LABEL,
                        f"{LOGIN_CALLBACK_PREFIX}role:{ROLE_STUDENT}",
                    ),
                ]
            ]
        )

    async def _greet_registered(
        self, user_id: int, bound: dict[str, Any]
    ) -> dict[str, Any]:
        """Что сказать тому, кто уже привязан: студента возвращаем в опрос.

        Незаконченный опрос — единственная причина, по которой `/start` у
        зарегистрированного человека делает что-то, кроме напоминания. Место в
        опросе знает users-service, поэтому перезапуск бота его не теряет.
        """
        profile_id = bound.get("profile_id")
        if bound.get("is_student") and isinstance(profile_id, int):
            resumed = await self.survey.resume(user_id, int(profile_id))
            if resumed.get("status") == "asked":
                return {
                    "status": "survey",
                    "profile_id": profile_id,
                    "question_id": resumed.get("question_id"),
                }
        await self.send(
            {"user_id": user_id},
            already_registered_message(str(bound.get("full_name") or "")),
            keyboard=personal_menu(channel=self.channel),
        )
        return {"status": "already_registered", "profile_id": profile_id}

    async def _handle_role(
        self, user_id: int, role: Any, callback_id: str | None
    ) -> dict[str, Any]:
        if role not in _PROMPT_BY_ROLE:
            logger.info("unknown registration role: %r", role)
            await self._answer(callback_id, notification="")
            return {"status": "ignored"}
        bound = await self.bound_profile(int(user_id))
        if bound is not None:
            # Кнопку нажали в старом приветствии: человек успел зарегистрироваться.
            await self._answer(callback_id, notification="")
            return await self._greet_registered(int(user_id), bound)

        await self.login_state.set_role(int(user_id), str(role), self.channel)
        # Клавиатуру снимаем: приветствие своё отработало, а живые кнопки под ним
        # потом сбивают — по ним возвращаются, уже введя имя.
        await self._answer(
            callback_id,
            notification="",
            message=self._replace_and_clear_keyboard(_WELCOME),
        )
        if not await self.send({"user_id": int(user_id)}, _PROMPT_BY_ROLE[str(role)]):
            return {"status": "error"}
        await self.login_state.set_stage(int(user_id), STAGE_NAME, self.channel)
        await self.login_state.set_awaiting(int(user_id), self.channel)
        return {"status": "ok", "role": role}

    async def _role_of(self, user_id: int) -> str:
        role = await self.login_state.get_role(int(user_id), self.channel)
        return role if role in _AUDIENCE_BY_ROLE else ROLE_CURATOR

    async def _audience(self, user_id: int) -> str:
        return _AUDIENCE_BY_ROLE[await self._role_of(user_id)]

    async def _prompt_for(self, user_id: int) -> str:
        return _PROMPT_BY_ROLE[await self._role_of(user_id)]

    async def bound_profile(self, user_id: int) -> dict[str, Any] | None:
        try:
            return await self.users_client.get_profile_by_messenger(
                int(user_id), channel=self.channel
            )
        except Exception:  # noqa: BLE001
            logger.warning("registration: messenger lookup failed", exc_info=True)
            return None

    async def _awaiting_admin(self, user_id: int) -> bool:
        if self.dialog_service is None:
            return False
        try:
            return await self.dialog_service.awaiting_admin(self.channel, int(user_id))
        except Exception:  # noqa: BLE001
            logger.warning("admin help flag lookup failed", exc_info=True)
            return False

    async def _merge_dialog_after_bind(self, user_id: int, profile_id: int) -> None:
        """Обновляет профильный снимок неизменного треда аккаунта."""
        if self.dialog_service is None:
            return
        try:
            await self.dialog_service.merge_after_bind(
                profile_id=profile_id, channel=self.channel, user_id=int(user_id)
            )
        except Exception:  # noqa: BLE001
            logger.warning("dialog merge after bind failed", exc_info=True)

    async def _reject(self, callback_id: str | None) -> None:
        await self._answer(
            callback_id, message=self._replace_and_clear_keyboard(not_found_message())
        )

    async def _is_offered(self, user_id: int, profile_id: int) -> bool:
        if await self.login_state.is_pending(
            int(user_id), int(profile_id), self.channel
        ):
            return True
        logger.warning(
            "login callback for a profile that was never offered: channel=%s user_id=%s profile_id=%s",
            self.channel,
            user_id,
            profile_id,
        )
        return False

    async def _handle_pick(
        self, user_id: int, profile_id: int | None, callback_id: str | None
    ) -> dict[str, Any]:
        if profile_id is None or not await self._is_offered(user_id, profile_id):
            await self._reject(callback_id)
            return {"status": "not_found"}
        try:
            candidate = await self.users_client.login_get_candidate(
                profile_id,
                channel=self.channel,
                audience=await self._audience(user_id),
            )
        except UsersServiceError:
            logger.warning("login_get_candidate failed", exc_info=True)
            candidate = None
        if candidate is None:
            await self._reject(callback_id)
            return {"status": "not_found"}

        await self._answer(callback_id, notification="")
        await self._send_confirmation({"user_id": int(user_id)}, candidate)
        return {"status": "confirm"}

    async def _handle_confirm(
        self, user_id: int, profile_id: int | None, callback_id: str | None
    ) -> dict[str, Any]:
        if profile_id is None or not await self._is_offered(user_id, profile_id):
            await self._reject(callback_id)
            return {"status": "not_found"}
        audience = await self._audience(user_id)
        try:
            bound = await self.users_client.login_bind(
                profile_id, int(user_id), channel=self.channel, audience=audience
            )
        except UsersServiceError:
            logger.warning("login_bind failed", exc_info=True)
            bound = {"status": "error"}
        status = str(bound.get("status") or "")
        if status != "ok":
            await self._reject(callback_id)
            logger.warning(
                "login bind refused (%s): channel=%s user_id=%s profile_id=%s",
                status,
                self.channel,
                user_id,
                profile_id,
            )
            return {"status": status or "error"}

        await self.login_state.clear(int(user_id), self.channel)
        await self.login_state.reset_attempts(int(user_id), self.channel)
        await self._answer(
            callback_id,
            notification="Готово",
            message=self._replace_and_clear_keyboard(
                f"✅ Ваш аккаунт {channel_label(self.channel)} успешно привязан "
                f"к профилю {self._profile_kind(audience)}."
            ),
        )
        await self._merge_dialog_after_bind(int(user_id), int(profile_id))
        logger.info("login bind ok: user_id=%s profile_id=%s", user_id, profile_id)

        if audience == AUDIENCE_STUDENT:
            # Поступившему вместо «добро пожаловать» сразу опрос: приветствие
            # сотрудника обещало бы доступ к сайту и личную папку, которых у
            # студента пока нет.
            await self.survey.start(int(user_id), int(profile_id))
            return {"status": "ok", "profile_id": profile_id, "survey": True}

        await self.send(
            {"user_id": int(user_id)},
            registered_message(bound.get("profile") or {}),
        )
        return {"status": "ok", "profile_id": profile_id}

    # -- заявка на регистрацию ----------------------------------------------------------
    #
    # Шаги: подтвердить ненайденное ФИО -> назвать учебную группу -> заявка. Всё, что
    # человек назвал до её создания, лежит в состоянии разговора: в payload кнопки ни
    # ФИО, ни название группы не влезают.

    async def _active_request(self, user_id: int) -> Any | None:
        """Открытая заявка этого аккаунта, если сервис заявок вообще подключён."""
        if self.requests is None:
            return None
        try:
            return await self.requests.active_for(self.channel, int(user_id))
        except Exception:  # noqa: BLE001
            logger.warning("registration request lookup failed", exc_info=True)
            return None

    async def _cancel_request(self, user_id: int, reason: str) -> None:
        """Гасит висящую заявку того, кто зарегистрировался другим путём.

        Иначе администратор разбирал бы уже решённое, а человек получил бы второе
        «вы зарегистрированы» — на этот раз неожиданное.
        """
        if self.requests is None:
            return
        try:
            await self.requests.cancel_for_messenger(
                self.channel, int(user_id), reason
            )
        except Exception:  # noqa: BLE001
            logger.warning("stale registration request not cancelled", exc_info=True)

    async def _offer_request(
        self, target: dict[str, Any], user_id: int, name: str
    ) -> dict[str, Any]:
        """Предлагает подтвердить ФИО, которого в системе нет."""
        await self.login_state.set_claim(int(user_id), name, self.channel)
        await self.login_state.set_stage(int(user_id), STAGE_NAME, self.channel)
        await self.login_state.set_awaiting(int(user_id), self.channel)
        keyboard = inline_keyboard(
            [
                [
                    callback_button(
                        REQUEST_CONFIRM_BUTTON, f"{LOGIN_CALLBACK_PREFIX}req"
                    ),
                    callback_button(
                        REQUEST_EDIT_BUTTON, f"{LOGIN_CALLBACK_PREFIX}cancel"
                    ),
                ]
            ]
        )
        logger.info(
            "registration request offered: channel=%s user_id=%s", self.channel, user_id
        )
        await self.send(target, request_confirm_message(name), keyboard=keyboard)
        return {"status": "request_offer"}

    async def _handle_request_confirm(
        self, user_id: int, callback_id: str | None
    ) -> dict[str, Any]:
        claim = await self.login_state.get_claim(int(user_id), self.channel)
        if not claim:
            return await self._restart_after_expiry(user_id, callback_id)
        pending = await self._active_request(user_id)
        if pending is not None:
            await self._answer(
                callback_id,
                notification="",
                message=self._replace_and_clear_keyboard(
                    request_pending_message(
                        pending.effective_full_name, pending.effective_group_title
                    )
                ),
            )
            return {"status": "request_pending", "request_id": pending.id}
        await self.login_state.set_stage(int(user_id), STAGE_GROUP, self.channel)
        # Ожидание живёт столько же, сколько черновик: иначе флаг погаснет раньше
        # собранных данных, и введённая группа уйдёт в поиск по ФИО.
        await self.login_state.set_awaiting(
            int(user_id), self.channel, ttl=CLAIM_TTL_SECONDS
        )
        await self._answer(
            callback_id,
            notification="",
            message=self._replace_and_clear_keyboard(f"{_echo(claim)} — это вы: да"),
        )
        await self.send({"user_id": int(user_id)}, GROUP_PROMPT)
        return {"status": "group"}

    async def handle_inbound_group(self, user_id: int, text: str) -> dict[str, Any]:
        """Принимает название учебной группы и подбирает её по справочнику."""
        target = {"user_id": int(user_id)}
        query = " ".join((text or "").split())
        if not await self.login_state.get_claim(int(user_id), self.channel):
            return await self._restart_after_expiry(user_id, None)
        if not query:
            await self.send(target, GROUP_PROMPT)
            return {"status": "group"}

        attempts = await self.login_state.register_attempt(int(user_id), self.channel)
        if attempts > self.login_state.attempt_limit:
            logger.warning(
                "registration group attempts exhausted: channel=%s user_id=%s",
                self.channel,
                user_id,
            )
            # Заявки ещё нет, поэтому удалять нечего: теряется только черновик.
            await self.login_state.clear(int(user_id), self.channel)
            await self.send(target, RATE_LIMITED_MESSAGE)
            return {"status": "rate_limited"}

        await self.login_state.set_group_query(int(user_id), query, self.channel)
        found = await self.users_client.search_study_groups(query)
        items = list(found.get("items") or [])

        if found.get("truncated"):
            await self.send(target, group_too_many_message(query))
            return {"status": "group_many"}

        if not items:
            await self.login_state.set_group_pending(int(user_id), [], self.channel)
            await self.send(
                target,
                group_unknown_message(query),
                keyboard=inline_keyboard(
                    [
                        [
                            callback_button(
                                group_keep_button(query),
                                f"{LOGIN_CALLBACK_PREFIX}grpraw",
                            )
                        ],
                        [
                            callback_button(
                                GROUP_RETRY_BUTTON, f"{LOGIN_CALLBACK_PREFIX}grpno"
                            )
                        ],
                    ]
                ),
            )
            return {"status": "group_unknown"}

        await self.login_state.set_group_pending(
            int(user_id), [int(item["id"]) for item in items], self.channel
        )
        if len(items) == 1:
            await self.send(
                target,
                group_confirm_message(str(items[0]["title"])),
                keyboard=inline_keyboard(
                    [
                        [
                            callback_button(
                                GROUP_YES_BUTTON,
                                f"{LOGIN_CALLBACK_PREFIX}grp:{items[0]['id']}",
                            ),
                            callback_button(
                                GROUP_RETRY_BUTTON, f"{LOGIN_CALLBACK_PREFIX}grpno"
                            ),
                        ]
                    ]
                ),
            )
            return {"status": "group_confirm"}

        rows = [
            [
                callback_button(
                    _clip_label(str(item["title"])),
                    f"{LOGIN_CALLBACK_PREFIX}grp:{item['id']}",
                )
            ]
            for item in items
        ]
        rows.append(
            [callback_button(GROUP_RETRY_BUTTON, f"{LOGIN_CALLBACK_PREFIX}grpno")]
        )
        await self.send(target, GROUP_PICK_MESSAGE, keyboard=inline_keyboard(rows))
        return {"status": "group_pick"}

    async def _handle_group_choice(
        self, user_id: int, group_id: int | None, callback_id: str | None
    ) -> dict[str, Any]:
        if group_id is None or not await self.login_state.is_group_pending(
            int(user_id), int(group_id), self.channel
        ):
            # Ту же защиту, что и у профилей, группа получает не зря: иначе кнопкой
            # можно было бы назвать любой идентификатор из чужого справочника.
            logger.warning(
                "group callback for a group that was never offered: "
                "channel=%s user_id=%s group_id=%s",
                self.channel,
                user_id,
                group_id,
            )
            return await self._handle_group_retry(user_id, callback_id)
        titles = await self.users_client.get_study_groups([int(group_id)])
        title = str((titles.get(int(group_id)) or {}).get("title") or "")
        return await self._submit_request(
            user_id,
            callback_id,
            study_group_id=int(group_id),
            study_group_title=title,
        )

    async def _handle_group_raw(
        self, user_id: int, callback_id: str | None
    ) -> dict[str, Any]:
        """Оставляет введённое как есть: группу разберёт администратор."""
        return await self._submit_request(
            user_id, callback_id, study_group_id=None, study_group_title=""
        )

    async def _handle_group_retry(
        self, user_id: int, callback_id: str | None
    ) -> dict[str, Any]:
        if not await self.login_state.get_claim(int(user_id), self.channel):
            return await self._restart_after_expiry(user_id, callback_id)
        await self.login_state.clear_group_pending(int(user_id), self.channel)
        await self.login_state.set_stage(int(user_id), STAGE_GROUP, self.channel)
        await self.login_state.set_awaiting(
            int(user_id), self.channel, ttl=CLAIM_TTL_SECONDS
        )
        await self._answer(
            callback_id,
            notification="",
            message=self._replace_and_clear_keyboard(GROUP_PROMPT),
        )
        return {"status": "group"}

    async def _submit_request(
        self,
        user_id: int,
        callback_id: str | None,
        *,
        study_group_id: int | None,
        study_group_title: str,
    ) -> dict[str, Any]:
        claim = await self.login_state.get_claim(int(user_id), self.channel)
        if not claim or self.requests is None:
            return await self._restart_after_expiry(user_id, callback_id)
        query = await self.login_state.get_group_query(int(user_id), self.channel)
        try:
            request = await self.requests.create(
                channel=self.channel,
                user_id=int(user_id),
                full_name=claim,
                group_query=query,
                study_group_id=study_group_id,
                study_group_title=study_group_title,
            )
        except Exception:  # noqa: BLE001
            logger.warning("registration request not created", exc_info=True)
            await self._answer(
                callback_id, notification="Не удалось отправить заявку"
            )
            return {"status": "error"}

        await self.login_state.clear(int(user_id), self.channel)
        await self.login_state.reset_attempts(int(user_id), self.channel)
        shown = study_group_title or query
        await self._answer(
            callback_id,
            notification="Готово",
            message=self._replace_and_clear_keyboard(
                f"Учебная группа: {shown}" if shown else "Учебная группа не указана"
            ),
        )
        await self.send(
            {"user_id": int(user_id)}, request_created_message(claim, shown)
        )
        logger.info(
            "registration request created: channel=%s user_id=%s request_id=%s",
            self.channel,
            user_id,
            request.id,
        )
        # Уведомление администраторов не влияет на судьбу заявки: она уже сохранена,
        # и потерять её из-за молчащего мессенджера было бы хуже всего.
        try:
            await self.requests.notify_admins(request)
        except Exception:  # noqa: BLE001
            logger.warning("admins not notified about a new request", exc_info=True)
        return {"status": "request_created", "request_id": request.id}

    async def _restart_after_expiry(
        self, user_id: int, callback_id: str | None
    ) -> dict[str, Any]:
        """Возвращает к началу того, чей черновик заявки истёк.

        Заявки ещё нет, восстановить шаг неоткуда — честнее сказать об этом и показать
        приветствие, чем молча ждать сообщения, которое некуда положить.
        """
        await self.login_state.clear(int(user_id), self.channel)
        if callback_id is not None:
            await self._answer(
                callback_id,
                notification="",
                message=self._replace_and_clear_keyboard(CLAIM_EXPIRED_MESSAGE),
            )
        else:
            await self.send({"user_id": int(user_id)}, CLAIM_EXPIRED_MESSAGE)
        await self.send(
            {"user_id": int(user_id)}, _WELCOME, keyboard=self._role_keyboard()
        )
        return {"status": "expired"}

    async def complete_registration(
        self, user_id: int, profile_id: int, *, text: str
    ) -> dict[str, Any]:
        """Досылает решение по заявке и продолжает так же, как обычная привязка.

        Отдельный вход в тот же хвост, что у `_handle_confirm`: слить тред и начать
        опрос надо ровно так же, различается только повод.
        """
        await self.login_state.clear(int(user_id), self.channel)
        await self.login_state.reset_attempts(int(user_id), self.channel)
        sent = await self.send({"user_id": int(user_id)}, text)
        await self._merge_dialog_after_bind(int(user_id), int(profile_id))
        await self.survey.start(int(user_id), int(profile_id))
        return {"status": "ok" if sent else "error", "profile_id": profile_id}

    @staticmethod
    def _profile_kind(audience: str) -> str:
        return "студента" if audience == AUDIENCE_STUDENT else "сотрудника"

    async def _send_confirmation(
        self, target: dict[str, Any], candidate: dict[str, Any]
    ) -> None:
        groups = candidate.get("curated_groups") or []
        # У студента курируемых групп нет, и строка «Курируемые группы: —» ему только
        # мешает: показываем её тем, кому она о чём-то говорит.
        lines = [str(candidate.get("full_name", ""))]
        if groups:
            lines.append(f"Курируемые группы: {', '.join(groups)}")
        lines += ["", "Это вы?"]
        keyboard = inline_keyboard(
            [
                [
                    callback_button(
                        "Подтвердить",
                        f"{LOGIN_CALLBACK_PREFIX}confirm:{candidate['profile_id']}",
                    ),
                    callback_button("Отмена", f"{LOGIN_CALLBACK_PREFIX}cancel"),
                ]
            ]
        )
        await self.send(target, "\n".join(lines), keyboard=keyboard)

    async def _send_pick_list(
        self, target: dict[str, Any], candidates: list[dict[str, Any]]
    ) -> None:
        rows = [
            [
                callback_button(
                    self._pick_label(c),
                    f"{LOGIN_CALLBACK_PREFIX}pick:{c['profile_id']}",
                )
            ]
            for c in candidates
        ]
        await self.send(
            target,
            "Найдено несколько профилей. Выберите свой:",
            keyboard=inline_keyboard(rows),
        )

    @staticmethod
    def _pick_label(candidate: dict[str, Any]) -> str:
        label = str(candidate.get("full_name", ""))
        subdivisions = candidate.get("subdivisions") or []
        groups = candidate.get("curated_groups") or []
        detail = subdivisions[0] if subdivisions else ", ".join(groups)
        if detail:
            label = f"{label} ({detail})"
        return _clip_label(label)
