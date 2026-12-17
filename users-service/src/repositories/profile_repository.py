from __future__ import annotations

import difflib
import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, asc, delete, desc, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    CHANNEL_MAX,
    STUDENT_ROLE,
    Contact,
    BroadcastEnrollment,
    Direction,
    Profile,
    ProfileAlias,
    ProfileContact,
    ProfileRole,
    ProfileSubdivision,
    Role,
    StudyGroup,
    profile_channel_column,
)

logger = logging.getLogger(__name__)

try:  # pragma: no cover
    from rapidfuzz.distance import Indel as _Indel
except ImportError:  # pragma: no cover
    _Indel = None


_INVISIBLE_RE = re.compile("[\u200b-\u200f\u2060\ufeff]")


_DASH_RE = re.compile("[‐-―−⁃]")
_APOSTROPHE_RE = re.compile("[‘’ʼ′`]")


_JUNK_RE = re.compile(r"[^\w\s.'-]", re.UNICODE)


_STRAY_DOT_RE = re.compile(r"(?<=\w\w)\.")


_INITIAL_RE = re.compile(r"(?:^|\s)\w\.")


def normalize_full_name(value: str) -> str:
    text = unicodedata.normalize("NFC", value or "")
    text = _INVISIBLE_RE.sub("", text)
    text = _DASH_RE.sub("-", text)
    text = _APOSTROPHE_RE.sub("'", text)

    text = _JUNK_RE.sub(" ", text)

    text = _STRAY_DOT_RE.sub(" ", text)
    text = " ".join(text.split()).strip(" -'.")

    return text.casefold().replace("ё", "е")


def _is_abbreviated_name(normalized: str) -> bool:
    return _INITIAL_RE.search(normalized) is not None


def _initials_key(normalized: str) -> tuple[str, str] | None:
    parts = normalized.split()
    if len(parts) < 2:
        return None
    rest = " ".join(parts[1:]).replace(".", " ")
    letters = "".join(chunk[0] for chunk in rest.split() if chunk)
    if not letters:
        return None
    return parts[0], letters


def full_name_matches(stored: str, typed: str) -> bool:
    left, right = normalize_full_name(stored), normalize_full_name(typed)
    if not left or not right:
        return False
    if left == right:
        return True
    left_abbreviated = _is_abbreviated_name(left)
    right_abbreviated = _is_abbreviated_name(right)
    if not left_abbreviated and not right_abbreviated:
        left_parts, right_parts = left.split(), right.split()
        # В старых профилях отчество могло отсутствовать. При регистрации человек
        # вправе ввести полное ФИО, но обратное сокращение неоднозначно и не допускается.
        return len(left_parts) == 2 and len(right_parts) == 3 and (
            left_parts == right_parts[:2]
        )
    if left_abbreviated == right_abbreviated:
        return False
    left_key, right_key = _initials_key(left), _initials_key(right)
    if left_key is None or left_key != right_key:
        return False
    return len(left_key[1]) >= 2


# --- fuzzy ("с опечатками") matching -------------------------------------------------
#


# «Иванов Иван Иванович» / «Иванов Игорь Ильич» (0.63) and / «Иванова Инна Ивановна»

# above 0.94.
FUZZY_THRESHOLD = 0.85


_FUZZY_MIN_LENGTH = 8


FUZZY_LIMIT = 5


def _similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if _Indel is not None:
        return float(_Indel.normalized_similarity(left, right))
    return difflib.SequenceMatcher(None, left, right).ratio()


def _sorted_tokens(normalized: str) -> str:
    return " ".join(sorted(normalized.split()))


def _initials_similarity(left: str, right: str) -> float:
    if _is_abbreviated_name(left) == _is_abbreviated_name(right):
        return 0.0
    left_key, right_key = _initials_key(left), _initials_key(right)
    if left_key is None or right_key is None:
        return 0.0
    if left_key[1] != right_key[1] or len(left_key[1]) < 2:
        return 0.0
    return _similarity(left_key[0], right_key[0])


def full_name_similarity(stored: str, typed: str) -> float:
    left, right = normalize_full_name(stored), normalize_full_name(typed)
    if len(left) < _FUZZY_MIN_LENGTH or len(right) < _FUZZY_MIN_LENGTH:
        return 0.0
    return max(
        _similarity(left, right),
        _similarity(_sorted_tokens(left), _sorted_tokens(right)),
        _initials_similarity(left, right),
    )


def rank_by_similarity(profiles: list[Profile], typed: str) -> list[Profile]:
    scored = [
        (full_name_similarity(profile.full_name, typed), profile)
        for profile in profiles
    ]
    matches = [pair for pair in scored if pair[0] >= FUZZY_THRESHOLD]
    matches.sort(key=lambda pair: (-pair[0], pair[1].full_name, pair[1].id))
    return [profile for _score, profile in matches[:FUZZY_LIMIT]]


KIND_STAFF = "staff"
KIND_STUDENT = "student"

SORT_FULL_NAME = "full_name"
SORT_POSITION = "position"
SORT_GROUP = "group"


@dataclass(slots=True)
class ProfilePage:
    """Одна страница справочника и размер всей выборки под теми же условиями."""

    items: list[Profile]
    total: int


@dataclass(slots=True)
class ProfileQuery:
    """Условия выборки справочника — одни и те же для страницы и для выгрузки.

    Собирается из query-параметров запроса и области доступа вызывающего, а
    превращается в SQL ровно один раз (`_apply_conditions`). Благодаря этому
    «выгрузить всё, что нашёл фильтр» и «показать страницу 3» гарантированно
    отбирают одни и те же строки: расхождение здесь означало бы, что человек
    выгружает не то, что видит.
    """

    # None — без ограничения по области; список — только эти подразделения.
    scope_subdivision_ids: list[int] | None = None
    # Фильтры справочника. None — без отбора; список — подходит любое из
    # значений (множественный выбор в фильтрах таблицы).
    role_codes: list[str] | None = None
    subdivision_ids: list[int] | None = None
    study_group_ids: list[int] | None = None
    direction_ids: list[int] | None = None
    funding_types: list[str] | None = None
    kind: str | None = None
    # Учебные группы, которые курирует сам вызывающий. Список берётся из его
    # контекста доступа, а не из запроса: иначе «мои студенты» превращались бы в
    # «студенты любых групп, чьи id я подставил».
    curated_group_ids: list[int] | None = None
    search: str = ""
    sort: str = SORT_FULL_NAME
    descending: bool = False
    # Свой профиль виден человеку всегда, даже вне области доступа: иначе он
    # исчезал бы из собственного справочника. Раньше это делалось дописыванием
    # строки после запроса, но при пагинации такая строка ломала бы и `total`,
    # и границы страниц, поэтому условие уехало в сам `WHERE`.
    always_include_profile_id: int | None = None


class ProfileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Справочник: единый построитель условий -----------------------------

    @staticmethod
    def _kind_condition(kind: str):
        """Разделяет «сотрудников» и «обучающихся» так же, как это делал фронтенд.

        Служебная роль — любая, кроме `student`. Человек с ней остаётся в
        справочнике сотрудников, даже если у него есть учебная группа: студент
        бота, которого позже сделали куратором, — это сотрудник.
        """
        staff_role = (
            select(ProfileRole.id)
            .join(Role, Role.id == ProfileRole.role_id)
            .where(ProfileRole.profile_id == Profile.id)
            .where(Role.code != STUDENT_ROLE)
            .correlate(Profile)
            .exists()
        )
        if kind == KIND_STAFF:
            return staff_role
        student_role = (
            select(ProfileRole.id)
            .join(Role, Role.id == ProfileRole.role_id)
            .where(ProfileRole.profile_id == Profile.id)
            .where(Role.code == STUDENT_ROLE)
            .correlate(Profile)
            .exists()
        )
        imported_staff = (select(ProfileRole.id).join(Role, Role.id == ProfileRole.role_id)
            .where(ProfileRole.profile_id == Profile.id, Role.code == 'staff_member').correlate(Profile).exists())
        return or_(
            and_(Profile.broadcast_education_allowed.is_(True),
                 select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id == Profile.id).correlate(Profile).exists()),
            and_(or_(~staff_role, imported_staff), or_(Profile.study_group_id.is_not(None), student_role)),
        )

    @staticmethod
    def _current_group_condition(condition):
        verified = select(BroadcastEnrollment.profile_id).join(
            StudyGroup, StudyGroup.id == BroadcastEnrollment.study_group_id
        ).where(BroadcastEnrollment.profile_id == Profile.id, condition).correlate(Profile).exists()
        legacy = select(StudyGroup.id).where(StudyGroup.id == Profile.study_group_id, condition).correlate(Profile).exists()
        return or_(and_(Profile.broadcast_education_allowed.is_(True), verified),
                   and_(Profile.broadcast_education_allowed.is_not(True), legacy))

    @staticmethod
    def _scope_condition(subdivision_ids: list[int]):
        """Ограничивает выборку подразделениями: сотрудник — связью, студент — направлением группы."""
        staff_exists = (
            select(ProfileSubdivision.id)
            .where(ProfileSubdivision.profile_id == Profile.id)
            .where(ProfileSubdivision.subdivision_id.in_(subdivision_ids))
            .correlate(Profile)
            .exists()
        )
        student_exists = (
            select(StudyGroup.id)
            .join(Direction, Direction.id == StudyGroup.direction_id)
            .where(StudyGroup.id == Profile.study_group_id)
            .where(func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).in_(subdivision_ids))
            .correlate(Profile)
            .exists()
        )
        verified = (
            select(BroadcastEnrollment.profile_id)
            .join(StudyGroup, StudyGroup.id == BroadcastEnrollment.study_group_id)
            .join(Direction, Direction.id == StudyGroup.direction_id)
            .where(BroadcastEnrollment.profile_id == Profile.id,
                   func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).in_(subdivision_ids))
            .correlate(Profile).exists()
        )
        return or_(staff_exists, and_(Profile.broadcast_education_allowed.is_(True), verified),
                   and_(Profile.broadcast_education_allowed.is_not(True), student_exists))

    @classmethod
    def _conditions(cls, query: ProfileQuery) -> list[Any]:
        """Собирает список условий `WHERE` — общий для страницы, счётчика и выгрузки."""
        conditions: list[Any] = [~select(ProfileAlias.profile_id).where(ProfileAlias.profile_id == Profile.id).correlate(Profile).exists()]

        if query.role_codes is not None:
            conditions.append(
                select(ProfileRole.id)
                .join(Role, Role.id == ProfileRole.role_id)
                .where(ProfileRole.profile_id == Profile.id)
                .where(Role.code.in_(query.role_codes))
                .correlate(Profile)
                .exists()
            )
        if query.subdivision_ids is not None:
            conditions.append(cls._scope_condition(query.subdivision_ids))
        if query.study_group_ids is not None:
            conditions.append(cls._current_group_condition(StudyGroup.id.in_(query.study_group_ids)))
        if query.direction_ids is not None:
            conditions.append(
                cls._current_group_condition(StudyGroup.direction_id.in_(query.direction_ids))
            )
        if query.curated_group_ids is not None:
            # Пустой список не совпадает ни с чем — у куратора без групп «мои
            # студенты» пусты, и это верный ответ, а не отсутствие фильтра.
            conditions.append(cls._current_group_condition(StudyGroup.id.in_(query.curated_group_ids)))
        if query.funding_types is not None:
            conditions.append(Profile.funding_type.in_(query.funding_types))
        if query.kind:
            conditions.append(cls._kind_condition(query.kind))
        search = query.search.strip()
        if search:
            # ILIKE по ФИО. Поиск здесь намеренно простой и предсказуемый: умное
            # сопоставление с инициалами и опечатками живёт в `search_by_name` и
            # обслуживает подбор получателей, а не листание справочника.
            conditions.append(Profile.full_name.ilike(f"%{search}%"))

        restriction = and_(*conditions) if conditions else true()
        if query.scope_subdivision_ids is not None:
            restriction = and_(
                restriction, cls._scope_condition(query.scope_subdivision_ids)
            )
        if query.always_include_profile_id is not None:
            # Свой профиль обходит область доступа, но НЕ фильтры: иначе он
            # всплывал бы в результатах поиска по чужой фамилии.
            own = Profile.id == query.always_include_profile_id
            if conditions:
                own = and_(own, *conditions)
            restriction = or_(restriction, own)
        return [restriction]

    @staticmethod
    def _order_by(query: ProfileQuery) -> list[Any]:
        """Порядок строк. Сортировка обязана быть полной, иначе страницы «плывут».

        `id` в хвосте — не украшение: без него строки с одинаковым ключом
        сортировки могут попасть на две страницы сразу или не попасть ни на одну.
        """
        direction = desc if query.descending else asc
        if query.sort == SORT_POSITION:
            # Ранг роли берётся подзапросом, а не JOIN'ом: у человека несколько
            # ролей, и JOIN размножил бы его строку.
            level = (
                select(func.max(Role.level))
                .join(ProfileRole, ProfileRole.role_id == Role.id)
                .where(ProfileRole.profile_id == Profile.id)
                .scalar_subquery()
            )
            # По должности — от высшей к низшей: `asc` здесь означает «сначала
            # руководство», как и в прежней сортировке на клиенте.
            head = desc(func.coalesce(level, 0)) if not query.descending else asc(
                func.coalesce(level, 0)
            )
            return [head, direction(Profile.full_name), Profile.id]
        if query.sort == SORT_GROUP:
            title = (
                select(StudyGroup.title)
                .where(StudyGroup.id == Profile.study_group_id)
                .scalar_subquery()
            )
            return [direction(title), direction(Profile.full_name), Profile.id]
        return [direction(Profile.full_name), Profile.id]

    async def page(
        self, query: ProfileQuery, *, limit: int | None = None, offset: int = 0
    ) -> ProfilePage:
        """Одна страница справочника: `LIMIT`/`OFFSET` и `COUNT` считает база.

        Без `limit` отдаётся вся выборка — на этом держатся внутренние вызовы и
        выгрузка, которым страница не нужна.
        """
        conditions = self._conditions(query)
        total = await self.session.scalar(
            select(func.count()).select_from(Profile).where(*conditions)
        )
        rows = select(Profile).where(*conditions).order_by(*self._order_by(query))
        if limit is not None:
            rows = rows.limit(limit).offset(max(0, offset))
        result = await self.session.execute(rows)
        return ProfilePage(
            items=list(result.scalars().unique().all()), total=int(total or 0)
        )

    async def filter_facets(
        self, query: ProfileQuery
    ) -> tuple[list[tuple[str, str]], list[int]]:
        """Роли и подразделения, встречающиеся в области доступа вызывающего.

        Питает выпадающие фильтры справочника. Считается по всей выборке, а не
        по текущей странице: фильтр обязан предлагать всё, до чего человек
        дотягивается, иначе он сужает сам себя.
        """
        # Отбор оформлен подзапросом идентификаторов, а не JOIN'ом к `Profile`.
        # Условия внутри — коррелирующие EXISTS по `Profile` и `ProfileRole`;
        # затащи мы эти же таблицы в FROM внешнего запроса, SQLAlchemy
        # скоррелировал бы их наружу и у подзапроса не осталось бы FROM вовсе.
        matching = select(Profile.id).where(*self._conditions(query)).scalar_subquery()
        roles = await self.session.execute(
            select(Role.code, Role.name)
            .join(ProfileRole, ProfileRole.role_id == Role.id)
            .where(ProfileRole.profile_id.in_(matching))
            .distinct()
            .order_by(Role.name)
        )
        subdivisions = await self.session.execute(
            select(ProfileSubdivision.subdivision_id)
            .where(ProfileSubdivision.profile_id.in_(matching))
            .distinct()
        )
        return (
            [(code, name) for code, name in roles.all()],
            sorted({int(row[0]) for row in subdivisions.all()}),
        )

    async def list(self) -> list[Profile]:
        result = await self.session.execute(
            select(Profile).order_by(Profile.full_name, Profile.id)
        )
        return list(result.scalars().all())

    async def list_filtered(
        self,
        *,
        role_code: str | None = None,
        subdivision_ids: list[int] | None = None,
        study_group_id: int | None = None,
    ) -> list[Profile]:
        query = select(Profile)
        if role_code is not None:
            query = (
                query.join(ProfileRole, ProfileRole.profile_id == Profile.id)
                .join(Role, Role.id == ProfileRole.role_id)
                .where(Role.code == role_code)
            )
        if subdivision_ids is not None:
            query = query.join(
                ProfileSubdivision, ProfileSubdivision.profile_id == Profile.id
            ).where(ProfileSubdivision.subdivision_id.in_(subdivision_ids))
        if study_group_id is not None:
            query = query.where(Profile.study_group_id == study_group_id)
        query = query.order_by(Profile.full_name, Profile.id)
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def list_scoped(
        self,
        subdivision_ids: list[int],
        *,
        role_code: str | None = None,
        study_group_id: int | None = None,
    ) -> list[Profile]:
        ids = list(subdivision_ids)
        if not ids:
            return []
        staff_exists = (
            select(ProfileSubdivision.id)
            .where(ProfileSubdivision.profile_id == Profile.id)
            .where(ProfileSubdivision.subdivision_id.in_(ids))
            .exists()
        )
        student_exists = (
            select(StudyGroup.id)
            .join(Direction, Direction.id == StudyGroup.direction_id)
            .where(StudyGroup.id == Profile.study_group_id)
            .where(Direction.subdivision_id.in_(ids))
            .exists()
        )
        query = select(Profile).where(or_(staff_exists, student_exists))
        if role_code is not None:
            role_exists = (
                select(ProfileRole.id)
                .join(Role, Role.id == ProfileRole.role_id)
                .where(ProfileRole.profile_id == Profile.id)
                .where(Role.code == role_code)
                .exists()
            )
            query = query.where(role_exists)
        if study_group_id is not None:
            query = query.where(Profile.study_group_id == study_group_id)
        query = query.order_by(Profile.full_name, Profile.id)
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def get_by_id(self, profile_id: int) -> Profile | None:
        result = await self.session.execute(
            select(Profile).where(Profile.id == profile_id)
        )
        return result.scalar_one_or_none()

    async def lock_by_id(self, profile_id: int) -> bool:
        result = await self.session.execute(
            select(Profile.id).where(Profile.id == profile_id).with_for_update()
        )
        return result.scalar_one_or_none() is not None

    async def get_by_max_user_id(self, max_user_id: int) -> Profile | None:
        result = await self.session.execute(
            select(Profile).where(Profile.max_user_id == max_user_id)
        )
        return result.scalar_one_or_none()

    async def get_by_telegram_user_id(self, telegram_user_id: int) -> Profile | None:
        result = await self.session.execute(
            select(Profile).where(Profile.telegram_user_id == telegram_user_id)
        )
        return result.scalar_one_or_none()

    async def get_by_channel_user_id(
        self, channel: str, user_id: int
    ) -> Profile | None:
        column = getattr(Profile, profile_channel_column(channel))
        result = await self.session.execute(select(Profile).where(column == user_id))
        return result.scalar_one_or_none()

    async def get_by_ids(self, profile_ids: list[int]) -> list[Profile]:
        if not profile_ids:
            return []
        result = await self.session.execute(
            select(Profile).where(Profile.id.in_(profile_ids))
        )
        return list(result.scalars().all())

    async def search_by_name(self, query: str, *, limit: int = 20) -> list[Profile]:
        like = f"%{query.strip()}%"
        result = await self.session.execute(
            select(Profile)
            .where(Profile.full_name.ilike(like))
            .order_by(Profile.full_name, Profile.id)
            .limit(limit)
        )
        return list(result.scalars().unique().all())

    async def _find_unbound_by_name(
        self, full_name: str, *, channel: str, role_filter: Any
    ) -> list[Profile]:
        """Ищет непривязанный профиль по введённому ФИО среди указанных ролей."""
        normalized = normalize_full_name(full_name)
        if not normalized:
            return []
        column = getattr(Profile, profile_channel_column(channel))
        query = (
            select(Profile)
            .join(ProfileRole, ProfileRole.profile_id == Profile.id)
            .join(Role, Role.id == ProfileRole.role_id)
            .where(column.is_(None))
            .where(role_filter)
            .order_by(Profile.full_name, Profile.id)
        )
        result = await self.session.execute(query)
        profiles = list(result.scalars().unique().all())
        exact = [p for p in profiles if full_name_matches(p.full_name, full_name)]
        if exact:
            return exact
        fuzzy = rank_by_similarity(profiles, full_name)
        if fuzzy:
            logger.info(
                "login search matched %s profile(s) fuzzily: channel=%s query=%r",
                len(fuzzy),
                channel,
                (full_name or "")[:200],
            )
        return fuzzy

    async def find_unbound_staff_by_name(
        self, full_name: str, *, channel: str = CHANNEL_MAX
    ) -> list[Profile]:
        return await self._find_unbound_by_name(
            full_name, channel=channel, role_filter=Role.code != STUDENT_ROLE
        )

    async def find_unbound_students_by_name(
        self, full_name: str, *, channel: str = CHANNEL_MAX
    ) -> list[Profile]:
        """Ищет поступившего по ФИО: у него роль только «Студент».

        Отдельный поиск, а не расширение `find_unbound_staff_by_name`: в одной выборке
        полный тёзка-сотрудник и студент были бы неразличимы, а кнопка в приветствии уже
        сказала, кем человек себя считает.
        """
        return await self._find_unbound_by_name(
            full_name, channel=channel, role_filter=Role.code == STUDENT_ROLE
        )

    async def list_staff(self) -> list[Profile]:
        query = (
            select(Profile)
            .join(ProfileRole, ProfileRole.profile_id == Profile.id)
            .join(Role, Role.id == ProfileRole.role_id)
            .where(Role.code != STUDENT_ROLE)
            .order_by(Profile.full_name, Profile.id)
        )
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def list_by_role_ids(self, role_ids: list[int]) -> list[Profile]:
        if not role_ids:
            return []
        query = (
            select(Profile)
            .join(ProfileRole, ProfileRole.profile_id == Profile.id)
            .where(ProfileRole.role_id.in_(role_ids))
            .order_by(Profile.full_name, Profile.id)
        )
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def list_students_by_groups(self, group_ids: list[int]) -> list[Profile]:
        if not group_ids:
            return []
        query = (
            select(Profile)
            .where(Profile.study_group_id.in_(group_ids))
            .order_by(Profile.full_name, Profile.id)
        )
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def list_students_by_directions(
        self, direction_ids: list[int]
    ) -> list[Profile]:
        if not direction_ids:
            return []
        query = (
            select(Profile)
            .join(StudyGroup, StudyGroup.id == Profile.study_group_id)
            .where(StudyGroup.direction_id.in_(direction_ids))
            .order_by(Profile.full_name, Profile.id)
        )
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def list_students_by_course(
        self,
        course: int,
        education_level: str | None = None,
        *,
        subdivision_ids: list[int] | None = None,
    ) -> list[Profile]:
        query = (
            select(Profile)
            .join(StudyGroup, StudyGroup.id == Profile.study_group_id)
            .where(StudyGroup.course == course)
            .order_by(Profile.full_name, Profile.id)
        )
        if education_level:
            query = query.where(StudyGroup.education_level == education_level)
        if subdivision_ids is not None:
            query = query.join(
                Direction, Direction.id == StudyGroup.direction_id
            ).where(func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).in_(subdivision_ids))
        result = await self.session.execute(query)
        return list(result.scalars().unique().all())

    async def create(self, **kwargs: Any) -> Profile:
        profile = Profile(**kwargs)
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def delete(self, profile: Profile) -> None:
        await self.session.delete(profile)

    async def set_roles(self, profile: Profile, role_ids: list[int]) -> None:
        await self.session.execute(
            delete(ProfileRole).where(ProfileRole.profile_id == profile.id)
        )
        await self.session.flush()
        unique_role_ids = dict.fromkeys(role_ids)
        for role_id in unique_role_ids:
            self.session.add(ProfileRole(profile_id=profile.id, role_id=role_id))
        await self.session.flush()
        await self.session.refresh(profile, attribute_names=["role_links"])

    async def add_subdivision(self, profile: Profile, subdivision_id: int) -> bool:
        """Добавляет подразделение профилю и сообщает, была ли создана связь."""
        if subdivision_id in profile.subdivision_ids:
            return False
        self.session.add(
            ProfileSubdivision(profile_id=profile.id, subdivision_id=subdivision_id)
        )
        await self.session.flush()
        await self.session.refresh(profile, attribute_names=["subdivision_links"])
        return True

    async def remove_subdivision(self, profile: Profile, subdivision_id: int) -> bool:
        if subdivision_id not in profile.subdivision_ids:
            return False
        await self.session.execute(
            delete(ProfileSubdivision)
            .where(ProfileSubdivision.profile_id == profile.id)
            .where(ProfileSubdivision.subdivision_id == subdivision_id)
        )
        await self.session.flush()
        await self.session.refresh(profile, attribute_names=["subdivision_links"])
        return True

    async def staff_counts_by_subdivision(self) -> dict[int, int]:
        """Число сотрудников в каждом подразделении.

        «Сотрудник» — как в справочнике (`_kind_condition`), поэтому число на
        карте совпадает с вкладкой «Сотрудники подразделения».
        """
        result = await self.session.execute(
            select(
                ProfileSubdivision.subdivision_id,
                func.count(func.distinct(ProfileSubdivision.profile_id)),
            )
            .join(Profile, Profile.id == ProfileSubdivision.profile_id)
            .where(self._kind_condition(KIND_STAFF))
            .group_by(ProfileSubdivision.subdivision_id)
        )
        return {int(sub_id): int(count) for sub_id, count in result.all()}

    async def set_subdivisions(
        self, profile: Profile, subdivision_ids: list[int]
    ) -> None:
        await self.session.execute(
            delete(ProfileSubdivision).where(
                ProfileSubdivision.profile_id == profile.id
            )
        )
        await self.session.flush()
        for subdivision_id in dict.fromkeys(subdivision_ids):
            self.session.add(
                ProfileSubdivision(profile_id=profile.id, subdivision_id=subdivision_id)
            )
        await self.session.flush()
        await self.session.refresh(profile, attribute_names=["subdivision_links"])

    async def set_study_group(
        self, profile: Profile, study_group_id: int | None
    ) -> None:
        profile.study_group_id = study_group_id
        await self.session.flush()
        await self.session.refresh(profile, attribute_names=["study_group"])

    async def set_contacts(
        self, profile: Profile, contacts: list[tuple[str, str]]
    ) -> None:
        result = await self.session.execute(
            select(ProfileContact.contact_id).where(
                ProfileContact.profile_id == profile.id
            )
        )
        old_contact_ids = [row[0] for row in result.all()]
        await self.session.execute(
            delete(ProfileContact).where(ProfileContact.profile_id == profile.id)
        )
        if old_contact_ids:
            await self.session.execute(
                delete(Contact).where(Contact.id.in_(old_contact_ids))
            )
        await self.session.flush()
        for contact_type, value in contacts:
            contact = Contact(type=contact_type, value=value)
            self.session.add(contact)
            await self.session.flush()
            self.session.add(
                ProfileContact(profile_id=profile.id, contact_id=contact.id)
            )
        await self.session.flush()
        await self.session.refresh(profile, attribute_names=["contact_links"])
