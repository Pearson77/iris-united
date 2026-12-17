from __future__ import annotations

GENERAL_API_PREFIX = (
    "https://priem.mirea.ru/competitions_api?edu_level_id=2&edu_form_id=1"
)
ENTRANTS_API_PREFIX = "https://priem.mirea.ru/competitions_api/entrants"
HTML_FALLBACK_PREFIX = "https://priem.mirea.ru/accepted-entrants-list/competition"


def general_api_url(edu_level: int | None, edu_form_id: int = 1) -> str:
    """Общая competitions_api-страница для заданного уровня образования.

    Бакалавриат — edu_level_id=2 (совпадает с GENERAL_API_PREFIX), магистратура —
    edu_level_id=5. Нужна для расчёта плана/целевых/«ВСЕГО» по всем конкурсам
    программы: у каждого уровня своя страница, поэтому URL строится по edu_level
    источника, а не жёстко по бакалавриату."""
    return f"https://priem.mirea.ru/competitions_api?edu_level_id={edu_level or 2}&edu_form_id={edu_form_id}"
