from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import ProfileSurveyAnswer


class SurveyRepository:
    """Ответы студентов на опрос поступивших."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_profile(self, profile_id: int) -> list[ProfileSurveyAnswer]:
        result = await self.session.execute(
            select(ProfileSurveyAnswer)
            .where(ProfileSurveyAnswer.profile_id == profile_id)
            .order_by(ProfileSurveyAnswer.question_id)
        )
        return list(result.scalars().all())

    async def get(self, profile_id: int, question_id: str) -> ProfileSurveyAnswer | None:
        result = await self.session.execute(
            select(ProfileSurveyAnswer).where(
                ProfileSurveyAnswer.profile_id == profile_id,
                ProfileSurveyAnswer.question_id == question_id,
            )
        )
        return result.scalar_one_or_none()

    async def answered_ids(self, profile_id: int) -> set[str]:
        result = await self.session.execute(
            select(ProfileSurveyAnswer.question_id).where(
                ProfileSurveyAnswer.profile_id == profile_id
            )
        )
        return set(result.scalars().all())

    async def upsert(
        self,
        profile_id: int,
        question_id: str,
        *,
        option_ids: list[str] | None = None,
        text_answer: str = "",
        skipped: bool = False,
    ) -> ProfileSurveyAnswer:
        """Записывает ответ, переписывая прежний.

        Переписываем, а не добавляем строку: человек может вернуться к вопросу
        (например, после перезапуска бота), и второй ответ на тот же вопрос — это
        исправление, а не ещё одно мнение.
        """
        answer = await self.get(profile_id, question_id)
        if answer is None:
            answer = ProfileSurveyAnswer(
                profile_id=profile_id, question_id=question_id
            )
            self.session.add(answer)
        answer.option_ids = list(option_ids or [])
        answer.text_answer = text_answer or ""
        answer.skipped = bool(skipped)
        await self.session.flush()
        return answer
