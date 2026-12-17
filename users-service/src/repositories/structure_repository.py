from __future__ import annotations

import re
import unicodedata
from typing import Collection

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from src.core.slugify import unique_slug
from src.db.models import (
    SUBDIVISION_TYPE_ADMINISTRATION,
    SUBDIVISION_TYPE_RANK,
    SUBDIVISION_TYPES,
    CuratorGroup,
    Direction,
    StudyGroup,
    Subdivision,
)


# Состав администрации института; slug первой записи — исторический.
ADMINISTRATION_SEED: tuple[tuple[str, str], ...] = (
    ("Администрация сайта", "administratsiya"),
    ("Директорат", "direktorat"),
    ("Учебный отдел", "uchebnyy-otdel"),
)

_GROUP_JUNK_RE = re.compile(r"[^0-9a-zа-яё]")


def compact_group_title(value: str) -> str:
    """Сжимает название группы до букв и цифр.

    «ИКБО-01-24», «икбо 01 24» и «ИКБО01-24» -- одна и та же группа, но `ilike` по
    сырому вводу их не свяжет: разделители человек ставит как придётся. Приводить
    строку в SQL нечем -- `regexp_replace` нет в sqlite, на котором идут тесты.
    """
    normalized = unicodedata.normalize("NFC", value or "").casefold().replace("ё", "е")
    return _GROUP_JUNK_RE.sub("", normalized)


class SubdivisionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> list[Subdivision]:
        # Администрация, кафедры, остальные — см. SUBDIVISION_TYPE_RANK.
        type_rank = case(SUBDIVISION_TYPE_RANK, value=Subdivision.type, else_=len(SUBDIVISION_TYPES))
        result = await self.session.execute(
            select(Subdivision).order_by(type_rank, Subdivision.name, Subdivision.id)
        )
        return list(result.scalars().all())

    async def get_by_id(self, subdivision_id: int) -> Subdivision | None:
        result = await self.session.execute(
            select(Subdivision).where(Subdivision.id == subdivision_id)
        )
        return result.scalar_one_or_none()

    async def get_by_ids(self, subdivision_ids: list[int]) -> list[Subdivision]:
        if not subdivision_ids:
            return []
        result = await self.session.execute(
            select(Subdivision).where(Subdivision.id.in_(set(subdivision_ids)))
        )
        return list(result.scalars().all())

    async def get_by_slug(self, slug: str) -> Subdivision | None:
        result = await self.session.execute(
            select(Subdivision).where(Subdivision.slug == slug)
        )
        return result.scalar_one_or_none()

    async def _slug_exists(self, slug: str, exclude_id: int | None = None) -> bool:
        query = select(Subdivision.id).where(Subdivision.slug == slug)
        if exclude_id is not None:
            query = query.where(Subdivision.id != exclude_id)
        return (await self.session.execute(query)).first() is not None

    async def make_slug(
        self, base: str, *, current: str | None = None, exclude_id: int | None = None
    ) -> str:
        return await unique_slug(
            base, lambda s: self._slug_exists(s, exclude_id), current=current
        )

    async def create(
        self, *, name: str, type: str, slug: str, short_name: str = ""
    ) -> Subdivision:
        subdivision = Subdivision(
            name=name, type=type, slug=slug, short_name=short_name
        )
        self.session.add(subdivision)
        await self.session.flush()
        return subdivision

    async def list_children(self, subdivision_id: int) -> list[Subdivision]:
        result = await self.session.execute(
            select(Subdivision)
            .where(Subdivision.parent_id == subdivision_id)
            .order_by(Subdivision.name, Subdivision.id)
        )
        return list(result.scalars().all())

    async def delete(self, subdivision: Subdivision) -> None:
        # Подчинённые поднимаются на верх иерархии. В Postgres то же делает
        # ON DELETE SET NULL, но ORM об этом не знает, а sqlite тестов FK не
        # соблюдает — поэтому явно.
        await self.session.execute(
            update(Subdivision)
            .where(Subdivision.parent_id == subdivision.id)
            .values(parent_id=None)
        )
        await self.session.delete(subdivision)

    async def ensure_seed(self) -> None:
        """Заводит администрацию на пустой базе.

        Сеет, только пока администрации нет вовсе: иначе переименованная или
        удалённая администратором запись возвращалась бы при каждом старте.
        Живую базу приводит к тому же составу миграция 0027.
        """
        existing = await self.session.execute(
            select(Subdivision.id)
            .where(Subdivision.type == SUBDIVISION_TYPE_ADMINISTRATION)
            .limit(1)
        )
        if existing.first() is not None:
            return
        for name, slug in ADMINISTRATION_SEED:
            self.session.add(
                Subdivision(
                    name=name, type=SUBDIVISION_TYPE_ADMINISTRATION, slug=slug
                )
            )
        await self.session.flush()


class DirectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, *, subdivision_id: int | None = None) -> list[Direction]:
        query = select(Direction).order_by(Direction.name, Direction.id)
        if subdivision_id is not None:
            query = query.where(Direction.subdivision_id == subdivision_id)
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def get_by_id(self, direction_id: int) -> Direction | None:
        result = await self.session.execute(
            select(Direction).where(Direction.id == direction_id)
        )
        return result.scalar_one_or_none()

    async def get_by_ids(self, direction_ids: Collection[int]) -> list[Direction]:
        """Направления по списку id; порядок не гарантирован."""
        if not direction_ids:
            return []
        result = await self.session.execute(
            select(Direction).where(Direction.id.in_(direction_ids))
        )
        return list(result.scalars().all())

    async def group_counts(self, direction_ids: Collection[int]) -> dict[int, int]:
        """Число учебных групп по направлениям; направления без групп не попадают."""
        if not direction_ids:
            return {}
        result = await self.session.execute(
            select(StudyGroup.direction_id, func.count(StudyGroup.id))
            .where(StudyGroup.direction_id.in_(direction_ids))
            .group_by(StudyGroup.direction_id)
        )
        return {direction_id: int(count) for direction_id, count in result.all()}

    async def _slug_exists(self, slug: str, exclude_id: int | None = None) -> bool:
        query = select(Direction.id).where(Direction.slug == slug)
        if exclude_id is not None:
            query = query.where(Direction.id != exclude_id)
        return (await self.session.execute(query)).first() is not None

    async def make_slug(
        self, base: str, *, current: str | None = None, exclude_id: int | None = None
    ) -> str:
        return await unique_slug(
            base, lambda s: self._slug_exists(s, exclude_id), current=current
        )

    async def create(
        self, *, name: str, code: str, group_prefix: str, slug: str, subdivision_id: int,
        catalog_profile_id: int | None = None,
    ) -> Direction:
        direction = Direction(
            name=name,
            code=code,
            catalog_profile_id=catalog_profile_id,
            group_prefix=group_prefix,
            slug=slug,
            subdivision_id=subdivision_id,
        )
        self.session.add(direction)
        await self.session.flush()
        return direction

    async def delete(self, direction: Direction) -> None:
        await self.session.delete(direction)


class StudyGroupRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _with_curators(self, query):

        return query.options(
            selectinload(StudyGroup.curator_links).joinedload(CuratorGroup.curator),
            joinedload(StudyGroup.headman),
        )

    def _list_conditions(
        self,
        *,
        direction_id: int | None,
        course: int | None,
        subdivision_ids: Collection[int] | None,
        group_ids: Collection[int] | None,
    ) -> list:
        """Условия списочного запроса, общие для выборки и подсчёта.

        `subdivision_ids`/`group_ids` — область доступа пользователя. Она
        считается здесь, а не в питоне после выборки: иначе limit/offset резали
        бы страницу до применения прав и отдавали неполные страницы и неверный
        total. `None` означает «не ограничивать», пустая коллекция — «ничего».
        """
        conditions = []
        if direction_id is not None:
            conditions.append(StudyGroup.direction_id == direction_id)
        if course is not None:
            conditions.append(StudyGroup.course == course)
        if subdivision_ids is None and group_ids is not None:
            conditions.append(StudyGroup.id.in_(group_ids))
        elif subdivision_ids is not None:
            allowed = func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).in_(subdivision_ids)
            if group_ids:
                allowed = or_(allowed, StudyGroup.id.in_(group_ids))
            conditions.append(allowed)
        return conditions

    async def list(
        self,
        *,
        direction_id: int | None = None,
        course: int | None = None,
        subdivision_ids: Collection[int] | None = None,
        group_ids: Collection[int] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[StudyGroup]:
        conditions = self._list_conditions(
            direction_id=direction_id,
            course=course,
            subdivision_ids=subdivision_ids,
            group_ids=group_ids,
        )
        query = select(StudyGroup).order_by(StudyGroup.title, StudyGroup.id)
        if subdivision_ids is not None:
            query = query.join(StudyGroup.direction)
        for condition in conditions:
            query = query.where(condition)
        if offset:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        result = await self.session.execute(self._with_curators(query))
        return list(result.scalars().unique().all())

    async def count(
        self,
        *,
        direction_id: int | None = None,
        course: int | None = None,
        subdivision_ids: Collection[int] | None = None,
        group_ids: Collection[int] | None = None,
    ) -> int:
        conditions = self._list_conditions(
            direction_id=direction_id,
            course=course,
            subdivision_ids=subdivision_ids,
            group_ids=group_ids,
        )
        query = select(func.count()).select_from(StudyGroup)
        if subdivision_ids is not None:
            query = query.join(StudyGroup.direction)
        for condition in conditions:
            query = query.where(condition)
        return int((await self.session.execute(query)).scalar_one())

    async def get_by_id(self, group_id: int) -> StudyGroup | None:
        query = self._with_curators(select(StudyGroup).where(StudyGroup.id == group_id))
        result = await self.session.execute(query)
        return result.scalars().unique().one_or_none()

    async def get_by_ids(self, group_ids: Collection[int]) -> list[StudyGroup]:
        """Группы по списку id вместе с кураторами; порядок не гарантирован."""
        if not group_ids:
            return []
        query = self._with_curators(
            select(StudyGroup).where(StudyGroup.id.in_(group_ids))
        )
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def search(self, query: str, *, limit: int = 20) -> list[StudyGroup]:
        like = f"%{query.strip()}%"
        result = await self.session.execute(
            select(StudyGroup)
            .where(StudyGroup.title.ilike(like))
            .order_by(StudyGroup.title, StudyGroup.id)
            .limit(limit)
        )
        return list(result.scalars().unique().all())

    async def search_loose(
        self, query: str, *, limit: int = 5
    ) -> tuple[list[StudyGroup], bool]:
        """Подбирает группу по тому, как её написал человек в мессенджере.

        Справочник -- сотни строк, поэтому выбираем его целиком и сравниваем в
        питоне: тем же приёмом `ProfileRepository._find_unbound_by_name` сопоставляет
        ФИО. Порядок совпадений от точного к слабому, чтобы одно-единственное
        совпадение действительно означало «это она».

        Второй элемент ответа -- «нашлось больше, чем показываем»: по вводу «ИК»
        подойдёт полкурса, и человека надо просить уточнить, а не заваливать
        кнопками.
        """
        needle = compact_group_title(query)
        if not needle:
            return [], False
        result = await self.session.execute(select(StudyGroup))
        groups = list(result.scalars().unique().all())
        exact: list[StudyGroup] = []
        prefix: list[StudyGroup] = []
        loose: list[StudyGroup] = []
        for group in groups:
            compact = compact_group_title(group.title)
            if compact == needle:
                exact.append(group)
            elif compact.startswith(needle):
                prefix.append(group)
            elif needle in compact:
                loose.append(group)
        # Точное совпадение отменяет остальные: иначе «ИКБО-01-24» тянуло бы за собой
        # «ИКБО-01-24м», и бот спрашивал бы выбор там, где выбора нет.
        matches = exact or [*prefix, *loose]
        matches.sort(key=lambda g: (g.title, g.id))
        return matches[:limit], len(matches) > limit

    async def _slug_exists(self, slug: str, exclude_id: int | None = None) -> bool:
        query = select(StudyGroup.id).where(StudyGroup.slug == slug)
        if exclude_id is not None:
            query = query.where(StudyGroup.id != exclude_id)
        return (await self.session.execute(query)).first() is not None

    async def make_slug(
        self, base: str, *, current: str | None = None, exclude_id: int | None = None
    ) -> str:
        return await unique_slug(
            base, lambda s: self._slug_exists(s, exclude_id), current=current
        )

    async def create(
        self,
        *,
        title: str,
        slug: str,
        direction_id: int,
        profile_id: int | None = None,
        course: int | None = None,
        education_level: str = "",
        max_chat_link: str = "",
        mailing_email: str = "",
        reference_notes: str = "",
    ) -> StudyGroup:
        group = StudyGroup(
            title=title,
            slug=slug,
            direction_id=direction_id,
            profile_id=profile_id,
            course=course,
            education_level=education_level,
            max_chat_link=max_chat_link,
            mailing_email=mailing_email,
            reference_notes=reference_notes,
        )
        self.session.add(group)
        await self.session.flush()
        return group

    async def delete(self, group: StudyGroup) -> None:
        await self.session.delete(group)

    async def set_curators(self, group: StudyGroup, profile_ids: list[int]) -> None:
        await self.session.execute(
            delete(CuratorGroup).where(CuratorGroup.study_group_id == group.id)
        )
        await self.session.flush()
        for profile_id in dict.fromkeys(profile_ids):
            self.session.add(
                CuratorGroup(profile_id=profile_id, study_group_id=group.id)
            )
        await self.session.flush()
        await self.session.refresh(group, attribute_names=["curator_links"])

    async def set_headman(self, group: StudyGroup, profile_id: int | None) -> None:
        group.headman_profile_id = profile_id
        await self.session.flush()
        await self.session.refresh(group, attribute_names=["headman"])

    async def student_count(self, group_id: int) -> int:
        """Возвращает число студентов в группе."""
        from src.db.models import Profile

        result = await self.session.execute(
            select(func.count(Profile.id)).where(Profile.study_group_id == group_id)
        )
        return int(result.scalar_one())

    async def student_counts(self, group_ids: Collection[int]) -> dict[int, int]:
        """Число студентов по группам; пустые группы в словарь не попадают."""
        from src.db.models import Profile

        if not group_ids:
            return {}
        result = await self.session.execute(
            select(Profile.study_group_id, func.count(Profile.id))
            .where(Profile.study_group_id.in_(group_ids))
            .group_by(Profile.study_group_id)
        )
        return {group_id: int(count) for group_id, count in result.all()}
