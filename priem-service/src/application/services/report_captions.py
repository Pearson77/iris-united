"""Единый текст подписей к MAX-отчётам (обновление сайта и ручная выгрузка).

Оба сценария шлют по два PNG (бюджет + платное) с одинаковым телом сообщения,
отличается только заголовок: "Обновление сайта ПК от ..." против "Выгрузка от ...".
"""

from __future__ import annotations

from datetime import datetime

# Куда ведут ссылки в тексте MAX-уведомления.
STATS_BASE_URL = "https://irip24.ru"
BUDGET_STATS_URL = f"{STATS_BASE_URL}/stats/daily"
PAID_STATS_URL = f"{STATS_BASE_URL}/stats/paid"
MASTER_BUDGET_STATS_URL = f"{STATS_BASE_URL}/stats/master/daily"
MASTER_PAID_STATS_URL = f"{STATS_BASE_URL}/stats/master/paid"
COMPARISON_STATS_URL = f"{STATS_BASE_URL}/stats/comparison"
PAID_COMPARISON_STATS_URL = f"{STATS_BASE_URL}/stats/comparison?scope=paid"
SITE_PK_URL = "https://priem.mirea.ru/accepted-entrants-list"

# Перечень доступных команд бота — печатается под каждой выгрузкой (см. build_caption),
# чтобы получатель видел, что ещё можно запросить.
COMMANDS_HELP = (
    "Команды:"
    "\n/bak — Статистика по бакалавриату (бюджет)"
    "\n/plat — Статистика по бакалавриату (платное)"
    "\n/mag — Магистратура (бюджет)"
    "\n/magplat — Магистратура (платное)"
    "\n/last — Сравнение с прошлыми годами НА БЮДЖЕТ"
    "\n/lastp — Сравнение с прошлыми годами НА ПЛАТНОЕ"
    "\n/full — Все выгрузки сразу (4 PNG)"
)

_MONTHS_RU = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


def stats_url_for_scope(scope: str, edu_level: int = 2) -> str:
    """Формирует ссылку на статистику выбранной области."""
    if int(edu_level or 2) == 5:
        return MASTER_PAID_STATS_URL if scope == "paid" else MASTER_BUDGET_STATS_URL
    return PAID_STATS_URL if scope == "paid" else BUDGET_STATS_URL


def comparison_url_for_scope(scope: str) -> str:
    """Формирует ссылку на сравнение выбранной области."""
    return PAID_COMPARISON_STATS_URL if scope == "paid" else COMPARISON_STATS_URL


def format_report_time(value: object) -> str | None:
    """datetime или ISO-строка -> человекочитаемое "04 июля в 14:30" (локальное время)."""
    if not value:
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    local = moment.astimezone()
    return f"{local.day:02d} {_MONTHS_RU[local.month]} в {local:%H:%M}"


def build_caption(head: str, updated_at_text: str | None, source_url: str) -> str:
    """head="Обновление сайта ПК"/"Выгрузка"; остальное тело сообщения одинаковое."""
    title = f"{head} от {updated_at_text}" if updated_at_text else head
    return (
        f"{title}"
        f"\n\nДанные взяты отсюда: {source_url}"
        f"\n\nСайт ПК: {SITE_PK_URL}"
        f"\n\n{COMMANDS_HELP}"
    )
