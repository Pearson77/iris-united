"""Тексты личных уведомлений студенту: решение по достижению и ручное начисление.

За мероприятия и опрос уведомлений нет: их приходит много и разом, а баллы
студент и так увидит в разделе.
"""

from __future__ import annotations

from src.db.models import ACHIEVEMENT_APPROVED, Achievement, PointTransaction


def _points_word(value: int) -> str:
    value = abs(value)
    if value != int(value):
        return "балла"
    if value % 10 == 1 and value % 100 != 11:
        return "балл"
    if 2 <= value % 10 <= 4 and not 12 <= value % 100 <= 14:
        return "балла"
    return "баллов"


def points_text(value: int) -> str:
    return f"{value:g} {_points_word(value)}"


def _link(base_url: str, path: str) -> str:
    base = base_url.strip().rstrip("/")
    return f"\n{base}{path}" if base else ""


def achievement_review_text(achievement: Achievement, base_url: str) -> str:
    if achievement.status == ACHIEVEMENT_APPROVED:
        text = (
            f"Достижение «{achievement.title}» засчитано: "
            f"+{points_text(achievement.awarded_points or 0)}."
        )
    else:
        text = f"Достижение «{achievement.title}» отклонено."
    if achievement.review_comment:
        text += f"\nКомментарий: {achievement.review_comment}"
    return text + _link(base_url, f"/proactive/achievements/{achievement.id}")


def manual_award_text(row: PointTransaction, base_url: str) -> str:
    sign = "+" if row.points > 0 else "−"
    text = f"Инициативный студент: {sign}{points_text(abs(row.points))} — {row.title}."
    if row.comment:
        text += f"\nКомментарий: {row.comment}"
    return text + _link(base_url, "/proactive")
