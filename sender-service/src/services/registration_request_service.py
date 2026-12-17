"""Заявки на регистрацию: их подаёт бот, а закрывает администратор.

Заявка появляется там, где поиск по ФИО промахнулся не по вине человека: студента
(чаще всего магистра) просто не успели завести в users-service. До решения она ничего
не создаёт — в этом и смысл: назвать чужое имя может кто угодно, а профиль появляется
только после того, как заявку посмотрел человек.

Профиль заводит users-service: там живут профили, роли и учебные группы. Сюда
возвращается только его номер, и дальше сервис доигрывает разговор в мессенджере —
пишет решение и запускает опрос поступивших, ровно как после обычной привязки.

Порядок в `approve` важен: решение фиксируется в базе до того, как боту уходит
сообщение. Профиль к этому моменту уже создан, и упавшая отправка не должна потерять
факт одобрения — недоставленное уведомление остаётся состоянием заявки, которое
администратор видит в списке и отправляет повторно.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import DEFAULT_PUBLIC_SITE_URL, normalize_public_site_url
from src.db.models import (
    REGISTRATION_REQUEST_APPROVED,
    REGISTRATION_REQUEST_CANCELLED,
    REGISTRATION_REQUEST_PENDING,
    REGISTRATION_REQUEST_REJECTED,
    REGISTRATION_RESOLUTION_ALREADY,
    REGISTRATION_RESOLUTION_CREATED,
    REGISTRATION_RESOLUTION_LINKED,
    RegistrationRequest,
    dialog_key_for_messenger,
    now_utc,
)
from src.repositories.dialog_repository import DialogRepository
from src.repositories.registration_request_repository import (
    RegistrationRequestRepository,
)
from src.services.admin_notifier import notify_admins
from src.services.channels import ChannelRegistry
from src.services.login_bot_service import (
    request_approved_message,
    request_rejected_message,
)
from src.services.users_client import UsersClient

logger = logging.getLogger(__name__)


# Раздел админ-панели, куда ведёт уведомление о новой заявке.
REQUESTS_PAGE_PATH = "/management/access/registration-requests"


class RequestAlreadyDecided(RuntimeError):
    """Заявку успели закрыть — обычно из соседней вкладки админки."""


class RequestRefused(RuntimeError):
    """users-service отказался заводить профиль; текст пригоден для показа."""

    def __init__(self, message: str, status: str, reason: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason


# Отказы users-service человеческим языком: администратор должен понять, что делать
# дальше, а не сверяться с кодом статуса.
_REFUSAL_MESSAGES: dict[str, str] = {
    "not_found": "Выбранный профиль не найден.",
    "invalid_group": "Выбранная учебная группа не найдена.",
    "ineligible": (
        "Профиль нельзя привязать: он не студенческий или отключён. "
        "Выберите другой профиль или заведите новый."
    ),
    "target_already_linked": (
        "У выбранного профиля уже привязан аккаунт этого мессенджера."
    ),
    "messenger_id_in_use": "Этот аккаунт мессенджера уже привязан к профилю.",
    "empty_name": "Укажите фамилию и имя.",
    "invalid_funding_type": "Неизвестный вид затрат.",
    "student_role_missing": "В системе нет роли «Студент» — обратитесь к разработчикам.",
}


def _refusal_message(status: str, reason: str) -> str:
    return (
        _REFUSAL_MESSAGES.get(reason)
        or _REFUSAL_MESSAGES.get(status)
        or "users-service отказался выполнить одобрение."
    )


def split_full_name(full_name: str) -> tuple[str, str, str]:
    """Разбирает ФИО по словам: фамилия, имя, отчество.

    Разбор делается один раз, при подаче: администратор правит готовые поля, а не
    пересобирает их в модалке. Лишние слова остаются в отчестве — двойные имена
    встречаются, и терять их хуже, чем показать длинное поле.
    """
    parts = " ".join((full_name or "").split()).split(" ")
    surname = parts[0] if parts and parts[0] else ""
    first_name = parts[1] if len(parts) > 1 else ""
    patronymic = " ".join(parts[2:]) if len(parts) > 2 else ""
    return surname, first_name, patronymic


class RegistrationRequestService:
    def __init__(
        self,
        session: AsyncSession,
        users_client: UsersClient,
        channels: ChannelRegistry,
        *,
        bot_factory: Callable[[str], Any] | None = None,
        site_url: str = DEFAULT_PUBLIC_SITE_URL,
    ) -> None:
        self.session = session
        self.repo = RegistrationRequestRepository(session)
        self.dialogs = DialogRepository(session)
        self.users_client = users_client
        self.channels = channels
        # Сборщик бота по каналу. Через него сервис отвечает человеку и запускает
        # опрос; передаётся снаружи, чтобы служебный слой не тянул зависимости API.
        self.bot_factory = bot_factory
        self.site_url = normalize_public_site_url(site_url)

    # -- сторона бота -------------------------------------------------------------------

    async def active_for(self, channel: str, user_id: int) -> RegistrationRequest | None:
        return await self.repo.active_for_messenger(channel, int(user_id))

    async def create(
        self,
        *,
        channel: str,
        user_id: int,
        full_name: str,
        group_query: str,
        study_group_id: int | None,
        study_group_title: str,
    ) -> RegistrationRequest:
        """Заводит заявку; при гонке двух сообщений отдаёт уже существующую."""
        existing = await self.active_for(channel, user_id)
        if existing is not None:
            return existing
        surname, first_name, patronymic = split_full_name(full_name)
        try:
            request = await self.repo.create(
                channel=channel,
                messenger_user_id=int(user_id),
                messenger_name=await self._messenger_name(channel, int(user_id)),
                claimed_full_name=" ".join((full_name or "").split()),
                surname=surname,
                first_name=first_name,
                patronymic=patronymic,
                group_query=group_query,
                study_group_id=study_group_id,
                study_group_title=study_group_title,
            )
            await self.session.commit()
        except IntegrityError:
            # Два сообщения подряд успели дойти до вставки. Частичный UNIQUE не дал
            # завести вторую -- перечитываем ту, что победила.
            await self.session.rollback()
            logger.info(
                "registration request lost a race on the active unique index: "
                "channel=%s user_id=%s",
                channel,
                user_id,
            )
            existing = await self.active_for(channel, user_id)
            if existing is None:
                raise
            return existing
        return request

    async def cancel_for_messenger(
        self, channel: str, user_id: int, reason: str
    ) -> RegistrationRequest | None:
        """Гасит заявку того, кто зарегистрировался другим путём."""
        request = await self.active_for(channel, int(user_id))
        if request is None:
            return None
        request.status = REGISTRATION_REQUEST_CANCELLED
        request.decided_at = now_utc()
        request.reject_reason = reason
        await self.session.commit()
        logger.info(
            "registration request cancelled: id=%s reason=%s", request.id, reason
        )
        return request

    async def _messenger_name(self, channel: str, user_id: int) -> str:
        """Подпись человека в мессенджере — из его же треда переписки.

        Отдельной пломбы для этого не нужно: тред у непривязанного собеседника уже
        заведён, и его `counterpart_name` — это ровно то имя, под которым он пишет.
        """
        try:
            dialog = await self.dialogs.get_by_key(
                dialog_key_for_messenger(channel, int(user_id))
            )
        except Exception:  # noqa: BLE001
            logger.warning("dialog lookup for a request failed", exc_info=True)
            return ""
        return str(getattr(dialog, "counterpart_name", "") or "")

    # -- сторона администратора ---------------------------------------------------------

    async def approve(
        self,
        request_id: int,
        *,
        actor_id: int | None,
        actor_name: str,
        profile_id: int | None = None,
        surname: str = "",
        first_name: str = "",
        patronymic: str = "",
        study_group_id: int | None = None,
        funding_type: str = "",
        personal_number: str = "",
    ) -> tuple[RegistrationRequest, bool]:
        """Одобряет заявку и возвращает её вместе с признаком «уведомление дошло»."""
        request = await self._lock_pending(request_id)

        final_surname = surname.strip() or request.surname
        final_first_name = first_name.strip() or request.first_name
        final_patronymic = patronymic.strip() or request.patronymic
        final_group_id = (
            study_group_id if study_group_id is not None else request.study_group_id
        )
        result = await self.users_client.registration_approve(
            {
                "request_id": request.id,
                "channel": request.channel,
                "user_id": request.messenger_user_id,
                "profile_id": profile_id,
                "surname": final_surname,
                "first_name": final_first_name,
                "patronymic": final_patronymic,
                "study_group_id": final_group_id,
                "funding_type": funding_type,
                "personal_number": personal_number,
                "actor_id": actor_id,
                "actor_name": actor_name,
            }
        )

        status = str(result.get("status") or "")
        holder_id = result.get("profile_id")
        if status == "conflict" and isinstance(holder_id, int):
            # Человек успел зарегистрироваться сам, пока заявка ждала решения.
            # Разбирать тут нечего: закрываем заявку и молчим — приветствие он уже
            # получил, и второе только сбило бы с толку.
            return await self._close_as_already_linked(
                request, holder_id, actor_id, actor_name, result
            )
        if status != "ok":
            raise RequestRefused(
                _refusal_message(status, str(result.get("reason") or "")),
                status,
                str(result.get("reason") or ""),
            )

        bound_profile_id = int(result["profile_id"])
        group_title = str(result.get("study_group_title") or "")
        request.status = REGISTRATION_REQUEST_APPROVED
        request.resolution = (
            REGISTRATION_RESOLUTION_CREATED
            if result.get("created")
            else REGISTRATION_RESOLUTION_LINKED
        )
        request.profile_id = bound_profile_id
        request.approved_full_name = str(
            (result.get("profile") or {}).get("full_name") or ""
        )
        request.approved_study_group_id = final_group_id
        request.approved_study_group_title = group_title
        self._stamp_decision(request, actor_id, actor_name)
        # Решение фиксируем до отправки: профиль уже создан, и упавшее сообщение не
        # должно превращать одобрение в «ничего не было».
        await self.session.commit()

        notified = await self._deliver_approved(request)
        await self.session.commit()
        return request, notified

    async def reject(
        self,
        request_id: int,
        *,
        actor_id: int | None,
        actor_name: str,
        reason: str = "",
    ) -> tuple[RegistrationRequest, bool]:
        request = await self._lock_pending(request_id)
        request.status = REGISTRATION_REQUEST_REJECTED
        request.reject_reason = reason.strip()
        self._stamp_decision(request, actor_id, actor_name)
        await self.session.commit()

        notified = await self._send_decision(
            request, request_rejected_message(request.reject_reason)
        )
        await self.session.commit()
        return request, notified

    async def notify(self, request_id: int) -> tuple[RegistrationRequest, bool]:
        """Повторяет недоставленное уведомление о решении."""
        request = await self.repo.get(request_id)
        if request is None:
            raise LookupError(request_id)
        if request.status == REGISTRATION_REQUEST_PENDING:
            raise RequestAlreadyDecided("Заявка ещё не рассмотрена")
        if request.status == REGISTRATION_REQUEST_APPROVED:
            notified = await self._deliver_approved(request)
        elif request.status == REGISTRATION_REQUEST_REJECTED:
            notified = await self._send_decision(
                request, request_rejected_message(request.reject_reason)
            )
        else:
            # Отменённая заявка -- та, где человек зарегистрировался сам. Сообщать
            # ему нечего.
            raise RequestAlreadyDecided("По этой заявке уведомление не отправляется")
        await self.session.commit()
        return request, notified

    async def _lock_pending(self, request_id: int) -> RegistrationRequest:
        request = await self.repo.lock(request_id)
        if request is None:
            raise LookupError(request_id)
        if not request.is_pending:
            raise RequestAlreadyDecided("Заявка уже рассмотрена")
        return request

    @staticmethod
    def _stamp_decision(
        request: RegistrationRequest, actor_id: int | None, actor_name: str
    ) -> None:
        request.decided_at = now_utc()
        request.decided_by_id = actor_id
        request.decided_by_name = actor_name

    async def _close_as_already_linked(
        self,
        request: RegistrationRequest,
        holder_id: int,
        actor_id: int | None,
        actor_name: str,
        result: dict[str, Any],
    ) -> tuple[RegistrationRequest, bool]:
        request.status = REGISTRATION_REQUEST_APPROVED
        request.resolution = REGISTRATION_RESOLUTION_ALREADY
        request.profile_id = holder_id
        request.approved_full_name = str(result.get("full_name") or "")
        self._stamp_decision(request, actor_id, actor_name)
        # Уведомление человеку не идёт, но и «не доставлено» здесь неправда: считаем
        # заявку закрытой без переписки.
        request.notified_at = now_utc()
        request.notify_error = ""
        await self.session.commit()
        logger.info(
            "registration request closed: the messenger account was already linked "
            "(request_id=%s profile_id=%s)",
            request.id,
            holder_id,
        )
        return request, True

    # -- переписка ----------------------------------------------------------------------

    async def _deliver_approved(self, request: RegistrationRequest) -> bool:
        """Пишет об одобрении и продолжает регистрацию опросом поступивших."""
        bot = self._bot(request.channel)
        text = request_approved_message(
            request.effective_full_name, request.effective_group_title
        )
        if bot is None or request.profile_id is None:
            return self._mark_notified(request, False, "канал недоступен")
        try:
            result = await bot.complete_registration(
                request.messenger_user_id, request.profile_id, text=text
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("approved request not delivered", exc_info=True)
            return self._mark_notified(request, False, str(exc)[:500])
        return self._mark_notified(request, result.get("status") == "ok", "")

    async def _send_decision(self, request: RegistrationRequest, text: str) -> bool:
        bot = self._bot(request.channel)
        if bot is None:
            return self._mark_notified(request, False, "канал недоступен")
        try:
            sent = await bot.send({"user_id": request.messenger_user_id}, text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("request decision not delivered", exc_info=True)
            return self._mark_notified(request, False, str(exc)[:500])
        return self._mark_notified(request, bool(sent), "")

    @staticmethod
    def _mark_notified(
        request: RegistrationRequest, delivered: bool, error: str
    ) -> bool:
        if delivered:
            request.notified_at = now_utc()
            request.notify_error = ""
            return True
        request.notify_error = error or "сообщение не доставлено"
        return False

    def _bot(self, channel: str) -> Any | None:
        if self.bot_factory is None:
            return None
        try:
            return self.bot_factory(channel)
        except Exception:  # noqa: BLE001
            logger.warning("login bot for channel=%s unavailable", channel, exc_info=True)
            return None

    async def notify_admins(self, request: RegistrationRequest) -> int:
        """Сообщает администраторам о новой заявке."""
        group = request.study_group_title or (
            f"«{request.group_query}» (не найдена в справочнике)"
            if request.group_query
            else "не указана"
        )
        text = "\n".join(
            [
                "🆕 Заявка на регистрацию студента",
                request.claimed_full_name,
                f"Группа: {group}",
                "",
                f"{self.site_url}{REQUESTS_PAGE_PATH}",
            ]
        )
        return await notify_admins(
            self.users_client,
            self.channels,
            text,
            context=f"registration request #{request.id}",
        )
