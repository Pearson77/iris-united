from __future__ import annotations

from src.services.broadcast_policy import education_groups, group_reason, profile_reason, broadcast_subdivision_ids, group_subdivision_id

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from typing import Any
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    EDUCATION_LEVEL_BACHELOR,
    EDUCATION_LEVEL_MASTER,
    EDUCATION_LEVEL_SPECIALIST,
    EDUCATION_LEVEL_POSTGRADUATE,
    Direction,
    Profile,
    StudyGroup,
    Subdivision,
)
from src.permissions.catalog import (
    PERM_GROUPS_VIEW_CURATED,
    PERM_GROUPS_VIEW_GLOBAL,
    PERM_GROUPS_VIEW_UNIT,
    SCOPE_CURATED,
    SCOPE_GLOBAL,
    SCOPE_UNIT,
    closure,
    widest_scope,
)
from src.repositories.profile_repository import (
    ProfileRepository,
    full_name_matches,
)
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.group_curator_context import build_group_curator_contexts
from src.services.messenger_identity import max_profile_identity

# Ограничение защищает поиск от слишком больших вставок.
_LOOKUP_MAX_LINES = 300
# Более короткие строки не дают полезного результата поиска.
_LOOKUP_MIN_QUERY = 2
_IMPORT_MAX_ROWS = 1000
_IMPORT_MAX_COLUMNS = 50
_IMPORT_MAX_FILE_SIZE = 10 * 1024 * 1024

_FULL_NAME_HEADERS = {
    "фио",
    "ф и о",
    "фамилия имя отчество",
    "полное имя",
    "full name",
    "fullname",
}
_RESERVED_PLACEHOLDERS = {
    "full_name",
    "name",
    "short_name",
    "surname",
    "first_name",
    "patronymic",
    "max_user_id",
    "max_profile_link",
    "roles",
    "chat_link",
    "curator_chat_links",
    "cloud_folder",
    "teacher_curators",
    "student_curators",
    "group_students",
}

# Типы аудитории совпадают с контрактом sender-service.
TARGET_ALL_EMPLOYEES = "all_employees"
TARGET_ROLE = "role"
TARGET_PERSON = "person"
TARGET_ALL_STUDENTS = "all_students"
TARGET_DIRECTION = "direction"
TARGET_DEPARTMENT = "department"
TARGET_STUDY_GROUP = "study_group"
TARGET_COURSE = "course"

VALID_TARGET_TYPES = frozenset(
    {
        TARGET_ALL_EMPLOYEES,
        TARGET_ROLE,
        TARGET_PERSON,
        TARGET_ALL_STUDENTS,
        TARGET_DIRECTION,
        TARGET_DEPARTMENT,
        TARGET_STUDY_GROUP,
        TARGET_COURSE,
    }
)

# Курс и уровень образования кодируются в `target_id`: rank * 10 + course.
# Нулевой rank означает любой уровень; формат должен совпадать с AudiencePicker.
_COURSE_LEVEL_BY_RANK: dict[int, str] = {
    1: EDUCATION_LEVEL_BACHELOR,
    2: EDUCATION_LEVEL_MASTER,
    3: EDUCATION_LEVEL_SPECIALIST,
    4: EDUCATION_LEVEL_POSTGRADUATE,
}
_RANK_BY_COURSE_LEVEL: dict[str, int] = {
    level: rank for rank, level in _COURSE_LEVEL_BY_RANK.items()
}


def encode_course(course: int, education_level: str | None) -> int:
    """Кодирует курс и уровень образования в идентификатор аудитории."""
    rank = _RANK_BY_COURSE_LEVEL.get(education_level or "", 0)
    return rank * 10 + course


def decode_course(target_id: int) -> tuple[int, str | None]:
    """Декодирует идентификатор аудитории в курс и уровень образования."""
    rank, course = divmod(target_id, 10)
    return course, _COURSE_LEVEL_BY_RANK.get(rank)


# Подписи уровней совпадают с frontend/src/utils/course.ts: одна и та же цель
# рассылки не должна называться в отказе иначе, чем в конструкторе.
_COURSE_LEVEL_TITLES = {
    EDUCATION_LEVEL_BACHELOR: "Бакалавриат",
    EDUCATION_LEVEL_MASTER: "Магистратура",
    EDUCATION_LEVEL_SPECIALIST: "Специалитет",
    EDUCATION_LEVEL_POSTGRADUATE: "Аспирантура",
}


def course_title(target_id: int) -> str:
    """Человекочитаемое название цели «По курсу»: «Бакалавриат: 1 курс»."""
    course, education_level = decode_course(target_id)
    level = _COURSE_LEVEL_TITLES.get(education_level or "")
    return f"{level}: {course} курс" if level else f"{course} курс"


# Как называется выбранный объект в отказе. Порог самого типа аудитории проверяет
# sender-service; здесь речь только о конкретном выборе внутри типа.
_TARGET_LABELS = {
    TARGET_STUDY_GROUP: "Учебная группа",
    TARGET_DIRECTION: "Направление",
    TARGET_DEPARTMENT: "Кафедра",
    TARGET_COURSE: "Курс",
    TARGET_PERSON: "Получатель",
}


@dataclass(slots=True)
class ActorScope:
    """Ограничивает аудиторию подразделениями и группами пользователя."""

    institute_wide: bool = False
    subdivision_ids: set[int] = field(default_factory=set)
    group_ids: set[int] = field(default_factory=set)

    @property
    def is_empty(self) -> bool:
        return (
            not self.institute_wide and not self.subdivision_ids and not self.group_ids
        )


DENY_ALL = ActorScope()


def build_actor_scope(actor: Profile | None, permissions: set[str]) -> ActorScope:
    """Формирует область аудитории по правам и связям пользователя."""
    if actor is None:
        return DENY_ALL
    effective = closure(set(permissions))
    scope = widest_scope(effective, "broadcasts", "create")
    if scope == SCOPE_GLOBAL:
        return ActorScope(institute_wide=True)
    if scope == SCOPE_UNIT:
        return ActorScope(subdivision_ids=set(broadcast_subdivision_ids(actor)))
    if scope == SCOPE_CURATED:
        return ActorScope(
            group_ids={link.study_group_id for link in actor.curator_links}
        )
    return DENY_ALL


def _profile_kind(profile: Profile) -> str:
    """Определяет тип профиля для отображения в поиске."""
    return "staff" if set(profile.role_codes) - {"student"} else "student"


# Права, дающие рассылки шире курируемых групп, — граница «зам. заведующего
# кафедрой и выше». Ниже неё (то есть у куратора с одним
# `broadcasts.create.curated`) три плейсхолдера не наполняются: роли и личная
# папка -- это данные карточки сотрудника, а чаты всех курируемых групп -- набор
# адресата, а не получателя. Конструктор их такому автору не показывает; здесь
# то же правило доводится до данных, чтобы вписанный руками плейсхолдер не
# обходил его.
_BROADCASTS_BEYOND_CURATED = frozenset(
    {
        "broadcasts.create.unit",
        "broadcasts.create.global",
        "system.admin",
    }
)


def restricts_placeholders(permissions: set[str] | None) -> bool:
    """Проверяет, что автор рассылки ограничен курируемыми группами."""
    return not (permissions or set()) & _BROADCASTS_BEYOND_CURATED


# Поимённый состав группы (`{group_students}`) отмерен отдельно от порога выше:
# это ровно та таблица, что и на карточке учебной группы, а её куратор-преподаватель
# и открывает, и выгружает файлом (`study_groups.list_group_students` под тем же
# `structure.groups.view.*`). Прятать в рассылке то, что человек видит соседней
# страницей, смысла нет -- граница здесь проходит по праву видеть учебные группы.
# Персональных полей состав не несёт: только ФИО и регистрация в MAX, поэтому
# запрет на просмотр личных данных этим не задевается.
_GROUP_ROSTER_VIEW = frozenset(
    {
        PERM_GROUPS_VIEW_CURATED,
        PERM_GROUPS_VIEW_UNIT,
        PERM_GROUPS_VIEW_GLOBAL,
    }
)


def restricts_group_students(permissions: set[str] | None) -> bool:
    """Проверяет, что автору рассылки не положен поимённый состав группы."""
    return not (permissions or set()) & _GROUP_ROSTER_VIEW


def _recipient(
    profile: Profile,
    group_curator_context: list[dict[str, Any]] | None = None,
    *,
    restricted: bool = False,
    students_restricted: bool = False,
    education_group=None,
    student_audience=False,
) -> dict:
    max_identity = max_profile_identity(profile)
    # The caller passes the selected, in-scope enrollment. Explicit None must
    # remain empty for a staff recipient whose student enrollment is elsewhere.
    return {
        "profile_id": profile.id,
        "broadcast_student_audience": student_audience,
        "max_user_id": profile.max_user_id,
        "max_display_name": max_identity[1] if max_identity else "",
        "telegram_user_id": profile.telegram_user_id,
        "full_name": profile.full_name,
        "surname": profile.surname,
        "first_name": profile.first_name,
        "patronymic": profile.patronymic,
        # Пусто у автора-куратора: см. `restricts_placeholders`. Шаблонизатор
        # sender-service подставляет на месте пустого значения пустую строку, а
        # не имя переменной, поэтому текст сообщения от этого не ломается.
        "roles": [] if restricted else [role.name for role in profile.roles],
        # Тип нужен sender-service для ссылки на карточку сотрудника или студента.
        "kind": _profile_kind(profile),
        # Учебная группа получателя: по ней sender-service решает, у каких групп
        # аудитории есть чат, и заменяет личные сообщения одним сообщением в чат.
        # У сотрудников она пустая -- их рассылка всегда достаёт лично.
        "study_group_id": education_group.id if education_group else None,
        # Ссылка-приглашение в чат группы: из неё sender-service собирает
        # плейсхолдер `{chat_link}`. У сотрудника и у студента без группы пуста --
        # плейсхолдер тогда останется в тексте видимым, как и любая другая
        # переменная без значения.
        "study_group_chat_link": (
            education_group.max_chat_link if education_group else ""
        ),
        # Ссылки-приглашения в чаты всех курируемых групп: из них sender-service
        # собирает плейсхолдер `{curator_chat_links}`. Связь `curator_groups` одна
        # и у куратора-преподавателя, и у куратора-студента, поэтому список
        # одинаково полон для обоих. Группы без ссылки пропускаются — строка с
        # названием и без адреса получателю бесполезна.
        "curator_chat_links": []
        if restricted
        else [
            {"title": link.study_group.title, "link": link.study_group.max_chat_link}
            for link in sorted(
                profile.curator_links, key=lambda item: item.study_group.title
            )
            if link.study_group.max_chat_link
        ],
        # Личная папка сотрудника во внешнем облаке — плейсхолдер `{cloud_folder}`.
        "personal_folder_url": "" if restricted else profile.personal_folder_url,
        # Контекст группы даёт `{teacher_curators}`, `{student_curators}` и
        # `{group_students}`. Состав группы отмерен своим правом
        # (`restricts_group_students`), а не порогом рассылок: куратору-преподавателю
        # он открыт — ту же таблицу он видит на карточке группы. Копия, а не правка
        # на месте: один и тот же контекст группы разделяют все её получатели.
        # `students_restricted` отличает отказ по правам от действительно пустой
        # группы: без пометки sender-service подставил бы в текст «Нет активных
        # студентов» вместо того, чтобы промолчать.
        "group_curator_context": [
            {**context, "students": [], "students_restricted": True}
            if students_restricted
            else context
            for context in (group_curator_context or [])
        ],
    }


class AudienceService:
    """Преобразует описание аудитории рассылки в конкретные профили."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.profiles = ProfileRepository(session)
        self.study_groups = StudyGroupRepository(session)
        self._all_profiles = None
        self._profiles_by_education_group = None
        self._preferred_groups = {}
        self._selected_education_groups = {}

    @staticmethod
    def _spreadsheet_value(value: Any, number_format: str = "") -> str:
        if value is None:
            return ""
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if re.fullmatch(r"0+", number_format or ""):
                return str(int(value)).zfill(len(number_format))
            if isinstance(value, float) and value.is_integer():
                return str(int(value))
        return str(value).strip()

    @staticmethod
    def _placeholder_key(header: str, used: set[str]) -> str:
        key = re.sub(r"[^\w]+", "_", header.casefold(), flags=re.UNICODE).strip("_")
        if not key:
            key = "column"
        if key[0].isdigit():
            key = f"column_{key}"
        if key in _RESERVED_PLACEHOLDERS:
            key = f"custom_{key}"
        base = key
        suffix = 2
        while key in used:
            key = f"{base}_{suffix}"
            suffix += 1
        used.add(key)
        return key

    @staticmethod
    def _full_name_column(headers: list[str]) -> int:
        normalized = [
            " ".join(value.casefold().replace("ё", "е").split()) for value in headers
        ]
        for index, value in enumerate(normalized):
            if value in _FULL_NAME_HEADERS or value.replace(" ", "") == "фио":
                return index
        for index, value in enumerate(normalized):
            if "фио" in value or ("фамили" in value and "им" in value):
                return index
        raise ValueError(
            "В таблице не найден столбец ФИО. Назовите его «ФИО» или «Фамилия Имя Отчество»."
        )

    async def import_spreadsheet(
        self,
        content: bytes,
        filename: str,
        scope: ActorScope,
    ) -> dict:
        """Сопоставляет строки XLSX с доступными профилями и готовит переменные."""
        if not filename.casefold().endswith((".xlsx", ".xlsm")):
            raise ValueError("Поддерживаются файлы Excel в формате .xlsx")
        if not content:
            raise ValueError("Загружен пустой файл")
        if len(content) > _IMPORT_MAX_FILE_SIZE:
            raise ValueError("Размер Excel-файла не должен превышать 10 МБ")
        try:
            with ZipFile(BytesIO(content)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                    raise ValueError("Распакованный Excel-файл слишком большой")
            workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        except ValueError:
            raise
        except (BadZipFile, InvalidFileException, OSError, KeyError) as exc:
            raise ValueError("Не удалось прочитать Excel-файл") from exc

        worksheet = workbook.active
        rows = worksheet.iter_rows()
        header_values: tuple[Any, ...] | None = None
        header_row_number = 0
        for header_row_number, values in enumerate(rows, start=1):
            if any(
                self._spreadsheet_value(cell.value, cell.number_format)
                for cell in values
            ):
                header_values = values
                break
        if header_values is None:
            raise ValueError("В Excel-файле нет табличных данных")

        last_column = max(
            (
                index
                for index, cell in enumerate(header_values)
                if self._spreadsheet_value(cell.value, cell.number_format)
            ),
            default=-1,
        )
        if last_column < 0:
            raise ValueError("В Excel-файле нет заголовков столбцов")
        if last_column + 1 > _IMPORT_MAX_COLUMNS:
            raise ValueError(f"В таблице должно быть не более {_IMPORT_MAX_COLUMNS} столбцов")

        headers = [
            self._spreadsheet_value(cell.value, cell.number_format)
            or f"Столбец {index + 1}"
            for index, cell in enumerate(header_values[: last_column + 1])
        ]
        full_name_index = self._full_name_column(headers)
        used_keys: set[str] = set()
        columns: list[dict[str, str]] = []
        keys_by_index: dict[int, str] = {}
        for index, header in enumerate(headers):
            if index == full_name_index:
                continue
            key = self._placeholder_key(header, used_keys)
            keys_by_index[index] = key
            columns.append({"header": header, "key": key})

        profiles = self._filter_profiles(await self.profiles.list(), scope)
        result_rows: list[dict[str, Any]] = []
        seen_profiles: set[int] = set()
        for offset, values in enumerate(rows, start=1):
            row_number = header_row_number + offset
            if offset > _IMPORT_MAX_ROWS + 100:
                raise ValueError(f"В таблице должно быть не более {_IMPORT_MAX_ROWS} строк данных")
            cells = [
                self._spreadsheet_value(
                    values[index].value if index < len(values) else None,
                    values[index].number_format if index < len(values) else "",
                )
                for index in range(len(headers))
            ]
            if not any(cells):
                continue
            if len(result_rows) >= _IMPORT_MAX_ROWS:
                raise ValueError(
                    f"В таблице должно быть не более {_IMPORT_MAX_ROWS} строк данных"
                )
            source_name = cells[full_name_index]
            custom_values = {key: cells[index] for index, key in keys_by_index.items()}
            matches = [
                profile
                for profile in profiles
                if source_name and full_name_matches(profile.full_name, source_name)
            ]
            row: dict[str, Any] = {
                "row_number": row_number,
                "source_name": source_name,
                "values": custom_values,
                "candidates": [],
            }
            if len(matches) == 1:
                profile = matches[0]
                row["profile"] = {
                    "id": profile.id,
                    "full_name": profile.full_name,
                    "kind": _profile_kind(profile),
                    "max_user_id": profile.max_user_id,
                    "telegram_user_id": profile.telegram_user_id,
                }
                if profile.id in seen_profiles:
                    row["status"] = "duplicate"
                else:
                    row["status"] = "matched"
                    seen_profiles.add(profile.id)
            elif len(matches) > 1:
                row["status"] = "ambiguous"
                row["candidates"] = [
                    {"id": profile.id, "full_name": profile.full_name}
                    for profile in matches[:10]
                ]
            else:
                row["status"] = "unmatched"
            result_rows.append(row)

        summary = {
            status: sum(row["status"] == status for row in result_rows)
            for status in ("matched", "unmatched", "ambiguous", "duplicate")
        }
        summary["total"] = len(result_rows)
        return {
            "filename": filename,
            "full_name_column": headers[full_name_index],
            "columns": columns,
            "rows": result_rows,
            "summary": summary,
        }

    async def _subdivision_ids_for_directions(
        self, direction_ids: list[int]
    ) -> dict[int, int]:
        if not direction_ids:
            return {}
        groups = await self.study_groups.list()
        result = {}
        for group in groups:
            if group.direction_id in direction_ids and not group_reason(group):
                result.setdefault(group.direction_id, set()).add(group_subdivision_id(group))
        return result

    async def _subdivision_ids_for_groups(self, group_ids: list[int]) -> dict[int, int]:
        if not group_ids:
            return {}
        rows = await self.session.execute(
            select(StudyGroup.id, func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).label("subdivision_id"))
            .join(Direction, Direction.id == StudyGroup.direction_id)
            .where(StudyGroup.id.in_(group_ids))
        )
        return {row.id: row.subdivision_id for row in rows}

    async def _resolve_item(
        self, target_type: str, ids: list[int], codes: list[str], scope: ActorScope
    ) -> list[Profile]:
        resolver = {
            TARGET_ALL_EMPLOYEES: self._resolve_all_employees,
            TARGET_ALL_STUDENTS: self._resolve_all_students,
            TARGET_PERSON: self._resolve_people,
            TARGET_ROLE: self._resolve_roles,
            TARGET_DEPARTMENT: self._resolve_departments,
            TARGET_DIRECTION: self._resolve_directions,
            TARGET_STUDY_GROUP: self._resolve_study_groups,
            TARGET_COURSE: self._resolve_courses,
        }.get(target_type)
        return await resolver(ids, codes, scope) if resolver is not None else []

    async def _resolve_all_employees(
        self, _ids: list[int], _codes: list[str], scope: ActorScope
    ) -> list[Profile]:
        return self._filter_profiles(await self.profiles.list_staff(), scope)

    async def _resolve_all_students(
        self, _ids: list[int], _codes: list[str], scope: ActorScope
    ) -> list[Profile]:
        return [p for p in self._filter_profiles(await self._broadcast_profiles(), scope)
                if not profile_reason(p, student_audience=True)]

    async def _resolve_people(
        self, ids: list[int], _codes: list[str], scope: ActorScope
    ) -> list[Profile]:
        return self._filter_profiles(await self.profiles.get_by_ids(ids), scope)

    async def _resolve_roles(
        self, ids: list[int], codes: list[str], scope: ActorScope
    ) -> list[Profile]:
        if ids:
            matched = await self.profiles.list_by_role_ids(ids)
        else:
            matched = []
            for code in codes:
                matched.extend(await self.profiles.list_filtered(role_code=code))
        return self._filter_profiles(matched, scope)

    async def allowed_ids(
        self, target_type: str, ids: list[int], scope: ActorScope
    ) -> list[int]:
        """Оставляет из выбранных объектов те, что входят в зону доступа автора.

        Один и тот же ответ используют и разрешение аудитории, и проверка
        присланного клиентом выбора: иначе фильтр и проверка разъезжаются, и
        рассылка молча уходит не туда, куда её отправили, либо не уходит вовсе.
        """
        if scope.institute_wide:
            return list(ids)
        if not ids:
            return []
        if target_type == TARGET_DEPARTMENT:
            return [sid for sid in ids if sid in scope.subdivision_ids]
        if target_type == TARGET_DIRECTION:
            by_direction = await self._subdivision_ids_for_directions(ids)
            return [
                direction_id
                for direction_id in ids
                if by_direction.get(direction_id, set()) & scope.subdivision_ids
            ]
        if target_type == TARGET_STUDY_GROUP:
            by_group = await self._subdivision_ids_for_groups(ids)
            # Кафедра и кураторство складываются, а не исключают друг друга: у
            # руководителя кафедры, курирующего группу на соседней, доступны обе.
            # Тем же правилом живёт `_group_in_scope` в поиске по названию.
            return [
                group_id
                for group_id in ids
                if by_group.get(group_id) in scope.subdivision_ids
                or group_id in scope.group_ids
            ]
        if target_type == TARGET_COURSE:
            # Курс — это срез кафедры или всего института. Куратору он не
            # принадлежит ни целиком, ни частью: его набор — свои группы.
            return list(ids) if scope.subdivision_ids else []
        return list(ids)

    async def _broadcast_profiles(self):
        if self._all_profiles is None:
            self._all_profiles = await self.profiles.list()
        return self._all_profiles

    async def _education_profiles(self, predicate, scope, *, candidates=None):
        selected = []
        profiles = await self._broadcast_profiles() if candidates is None else candidates
        for profile in self._filter_profiles(profiles, scope):
            if profile_reason(profile, student_audience=True):
                continue
            matching = [g for g in education_groups(profile) if predicate(g) and self._group_in_scope(g, scope)]
            if matching:
                self._preferred_groups.setdefault(profile.id, matching[0])
                self._selected_education_groups.setdefault(profile.id, set()).update(g.id for g in matching)
                selected.append(profile)
        return selected

    async def _resolve_departments(self, ids, _codes, scope):
        wanted = set(await self.allowed_ids(TARGET_DEPARTMENT, ids, scope))
        if not wanted:
            return []
        students = await self._education_profiles(
            lambda g: group_subdivision_id(g) in wanted, scope)
        staff = [p for p in self._filter_profiles(await self.profiles.list_scoped(list(wanted)), scope)
                 if set(p.role_codes) - {"student", "student_curator"}]
        return students + staff

    async def _resolve_directions(self, ids, _codes, scope):
        wanted = set(await self.allowed_ids(TARGET_DIRECTION, ids, scope))
        return await self._education_profiles(lambda g: g.direction_id in wanted, scope)

    async def _resolve_study_groups(self, ids, _codes, scope):
        wanted = set(await self.allowed_ids(TARGET_STUDY_GROUP, ids, scope))
        if not wanted:
            return []
        # Email targets may contain one item per selected chat. Index the
        # current enrollments once instead of rescanning the entire institute
        # for each group. The existing policy/scope checks still run below.
        if self._profiles_by_education_group is None:
            self._profiles_by_education_group = {}
            for profile in await self._broadcast_profiles():
                for group in education_groups(profile):
                    self._profiles_by_education_group.setdefault(group.id, []).append(profile)
        candidates = {p.id: p for gid in wanted for p in self._profiles_by_education_group.get(gid, [])}
        return await self._education_profiles(lambda g: g.id in wanted, scope, candidates=list(candidates.values()))

    async def _resolve_courses(self, ids, _codes, scope):
        wanted = {decode_course(v) for v in await self.allowed_ids(TARGET_COURSE, ids, scope)}
        return await self._education_profiles(
            lambda g: any(g.course == course and (level is None or g.education_level == level) for course, level in wanted) and self._group_in_scope(g, scope), scope)

    async def _titles_by_id(self, target_type: str, ids: list[int]) -> dict[int, str]:
        """Названия выбранных объектов — для внятного отказа вместо голых id."""
        if not ids:
            return {}
        if target_type == TARGET_STUDY_GROUP:
            rows = await self.session.execute(
                select(StudyGroup.id, StudyGroup.title).where(StudyGroup.id.in_(ids))
            )
            return {row.id: row.title for row in rows}
        if target_type == TARGET_DIRECTION:
            rows = await self.session.execute(
                select(Direction.id, Direction.name).where(Direction.id.in_(ids))
            )
            return {row.id: row.name for row in rows}
        if target_type == TARGET_DEPARTMENT:
            rows = await self.session.execute(
                select(Subdivision.id, Subdivision.name).where(Subdivision.id.in_(ids))
            )
            return {row.id: row.name for row in rows}
        if target_type == TARGET_PERSON:
            # Имя недоступного человека в отказе не называется: иначе перебором
            # идентификаторов можно было бы читать ФИО за пределами своей зоны.
            return {p.id: f"№{p.id}" for p in await self.profiles.get_by_ids(ids)}
        if target_type == TARGET_COURSE:
            # У курса нет своей записи в справочнике: подпись собирается из кода.
            return {
                target_id: course_title(target_id)
                for target_id in ids
                if decode_course(target_id)[0] > 0
            }
        return {}

    async def scope_violations(self, items: list[dict], scope: ActorScope) -> list[str]:
        """Перечисляет выбранные объекты аудитории вне зоны доступа автора.

        Разрешение аудитории такой выбор молча отбрасывает — так рассылка не
        уходит чужим людям, но автор об этом не узнаёт: он видит выбранную
        группу и ноль получателей. Проверка нужна, чтобы отказ был явным, и
        чтобы присланные мимо интерфейса идентификаторы не проходили вовсе.
        """
        rejected: list[str] = []
        for item in items:
            target_type = item.get("type", "")
            if target_type not in VALID_TARGET_TYPES:
                continue
            ids = [int(v) for v in item.get("ids", [])]
            if not ids:
                continue
            # Роль и «все студенты/сотрудники» не адресуют конкретный объект:
            # людей по ним режет область доступа при разрешении аудитории.
            if target_type in (TARGET_ROLE, TARGET_ALL_EMPLOYEES, TARGET_ALL_STUDENTS):
                continue
            titles = await self._titles_by_id(target_type, ids)
            if target_type == TARGET_PERSON:
                found = {p.id: p for p in await self.profiles.get_by_ids(ids)}
                outside = [
                    target_id
                    for target_id in ids
                    if target_id in found
                    and not self._profile_in_scope(found[target_id], scope)
                ]
            else:
                allowed = set(await self.allowed_ids(target_type, ids, scope))
                # Несуществующий объект не нарушение области, а просто никто:
                # иначе правка старой рассылки падала бы из-за удалённой группы.
                outside = [
                    target_id
                    for target_id in ids
                    if target_id in titles and target_id not in allowed
                ]
            label = _TARGET_LABELS.get(target_type, "Аудитория")
            rejected.extend(
                f"{label} {titles[target_id]}"
                if target_type == TARGET_PERSON
                else f"{label} «{titles[target_id]}»"
                for target_id in dict.fromkeys(outside)
            )
        return rejected

    async def options(self, scope: ActorScope) -> dict:
        """Отдаёт справочники аудитории, суженные до зоны доступа автора.

        Конструктор рассылки берёт варианты отсюда, а не из общей структуры:
        право видеть справочник кафедр и групп шире права рассылать по ним, и
        куратору предлагался весь институт.
        """
        if scope.is_empty:
            return {"study_groups": [], "directions": [], "departments": [], "courses": []}
        groups = await self.study_groups.list(
            subdivision_ids=None if scope.institute_wide else scope.subdivision_ids,
            group_ids=None if scope.institute_wide else scope.group_ids,
        )
        study_groups: list[dict] = []
        for group in groups:
            if group_reason(group):
                continue
            direction = group.direction
            subdivision_id = group_subdivision_id(group)
            study_groups.append(
                {
                    "id": group.id,
                    "title": group.title,
                    "course": group.course,
                    "education_level": group.education_level,
                    "direction_id": group.direction_id,
                    "subdivision_id": subdivision_id,
                }
            )
        # Кафедры и направления — это уже не «мои группы», а целые срезы: их
        # предлагаем только по подразделениям области, курируемые группы сюда
        # ничего не добавляют (порог типа в sender-service тот же).
        allowed_subdivisions = (
            set() if scope.institute_wide else set(scope.subdivision_ids)
        )
        directions = await DirectionRepository(self.session).list()
        direction_departments = {}
        for group in study_groups:
            direction_departments.setdefault(group["direction_id"], set()).add(group["subdivision_id"])
        subdivisions = await SubdivisionRepository(self.session).list()
        if not scope.institute_wide:
            directions = [
                d for d in directions if direction_departments.get(d.id, set()) & allowed_subdivisions
            ]
            subdivisions = [s for s in subdivisions if s.id in allowed_subdivisions]
        return {
            "study_groups": study_groups,
            "directions": [
                {
                    "id": d.id,
                    "name": d.name,
                    "subdivision_id": d.subdivision_id,
                    "subdivision_ids": sorted(direction_departments.get(d.id, set()) - {None}),
                }
                for d in directions
            ],
            "departments": [
                {"id": s.id, "name": s.name, "short_name": s.short_name, "type": s.type, "mailing_email": s.mailing_email}
                for s in subdivisions
            ],
            # Курс доступен только с кафедры и выше: куратору предлагать нечего.
            "courses": sorted(
                {
                    encode_course(group["course"], group["education_level"])
                    for group in study_groups
                    if group["course"] and (scope.institute_wide or scope.subdivision_ids)
                }
            ),
        }

    async def resolve(
        self,
        items: list[dict],
        scope: ActorScope,
        *,
        restricted: bool = False,
        students_restricted: bool = False,
    ) -> dict:
        self._preferred_groups = {}
        self._selected_education_groups = {}
        if scope.is_empty:
            return {
                "recipients": [],
                "summary": {"total": 0, "deliverable": 0, "undeliverable": 0},
            }
        by_id: dict[int, Profile] = {}
        student_context = {}
        for item in items:
            target_type = item.get("type", "")
            if target_type not in VALID_TARGET_TYPES:
                continue
            ids = [int(v) for v in item.get("ids", [])]
            codes = [str(v) for v in item.get("codes", [])]
            selected_codes = set(codes)
            if target_type == TARGET_ROLE and ids:
                from src.db.models import Role
                selected_codes = set(await self.session.scalars(select(Role.code).where(Role.id.in_(ids))))
            only_students = target_type in {TARGET_ALL_STUDENTS, TARGET_STUDY_GROUP, TARGET_DIRECTION, TARGET_COURSE} or (
                target_type == TARGET_ROLE and bool(selected_codes) and selected_codes <= {"student", "student_curator"})
            for profile in self._filter_profiles(await self._resolve_item(target_type, ids, codes, scope), scope):
                educational = only_students or (target_type == TARGET_DEPARTMENT and not (
                    set(profile.role_codes) - {"student", "student_curator"} and set(profile.subdivision_ids) & set(ids)))
                if educational and profile_reason(profile, student_audience=True):
                    continue
                student_context[profile.id] = student_context.get(profile.id, True) and educational
                by_id.setdefault(profile.id, profile)

        profiles = sorted(by_id.values(), key=lambda p: (p.full_name, p.id))
        group_ids_by_profile: dict[int, list[int]] = {}
        all_group_ids: set[int] = set()
        for profile in profiles:
            relevant_ids = {int(link.study_group_id) for link in profile.curator_links}
            # У куратора-студента собственная группа не должна пропадать из-за
            # наличия курируемых: плейсхолдер строится из полного группового
            # контекста получателя.
            relevant_ids.update(g.id for g in education_groups(profile))
            relevant = sorted(relevant_ids)
            group_ids_by_profile[profile.id] = relevant
            all_group_ids.update(relevant)
        contexts = await build_group_curator_contexts(self.session, all_group_ids, broadcast_only=True)
        recipients = [
            _recipient(
                profile,
                [
                    contexts[group_id]
                    for group_id in group_ids_by_profile[profile.id]
                    if group_id in contexts
                ],
                restricted=restricted,
                students_restricted=students_restricted,
                education_group=self._preferred_groups.get(profile.id) or next((g for g in education_groups(profile) if self._group_in_scope(g, scope)), None),
                student_audience=student_context.get(profile.id, False),
            )
            for profile in profiles
        ]
        for recipient, profile in zip(recipients, profiles):
            recipient["study_group_ids"] = sorted(self._selected_education_groups.get(profile.id, {
                g.id for g in education_groups(profile) if self._group_in_scope(g, scope)
            }))
        deliverable = sum(
            1
            for r in recipients
            if r["max_user_id"] is not None or r["telegram_user_id"] is not None
        )
        return {
            "recipients": recipients,
            "summary": {
                "total": len(recipients),
                "deliverable": deliverable,
                "undeliverable": len(recipients) - deliverable,
            },
        }

    @staticmethod
    def _group_in_scope(group: StudyGroup, scope: ActorScope) -> bool:
        if scope.institute_wide:
            return True
        subdivision_id = group_subdivision_id(group)
        if subdivision_id is not None and subdivision_id in scope.subdivision_ids:
            return True
        return group.id in scope.group_ids

    @staticmethod
    def _profile_in_scope(profile: Profile, scope: ActorScope) -> bool:
        if scope.institute_wide:
            return True

        if scope.subdivision_ids and (
            broadcast_subdivision_ids(profile) & scope.subdivision_ids
        ):
            return True

        return any(AudienceService._group_in_scope(g, scope) for g in education_groups(profile))

    @classmethod
    def _filter_profiles(
        cls, profiles: list[Profile], scope: ActorScope
    ) -> list[Profile]:
        return [p for p in profiles if not profile_reason(p) and cls._profile_in_scope(p, scope)]

    async def lookup(
        self,
        queries: list[str],
        scope: ActorScope,
        *,
        profile_ids: list[int] | None = None,
    ) -> dict:
        groups_by_id: dict[int, StudyGroup] = {}
        people_by_id: dict[int, Profile] = {}
        unmatched: list[str] = []

        # Переход в диалог из карточки уже знает точный id получателя. Разрешаем его
        # через тот же контур аудитории, что и поиск по ФИО: так клиент получает
        # привязки MAX/TG, но не может обойти область доступной ему рассылки.
        selected_ids = list(dict.fromkeys(profile_ids or []))[:_LOOKUP_MAX_LINES]
        selected_profiles = await self.profiles.get_by_ids(selected_ids)
        people_by_id.update(
            (profile.id, profile)
            for profile in selected_profiles
            if not profile_reason(profile) and self._profile_in_scope(profile, scope)
        )

        for raw in queries[:_LOOKUP_MAX_LINES]:
            line = raw.strip()
            if not line:
                continue
            if len(line) < _LOOKUP_MIN_QUERY:
                unmatched.append(line)
                continue

            group_matches = [
                g
                for g in await self.study_groups.search(line)
                if not group_reason(g) and self._group_in_scope(g, scope)
            ]
            if group_matches:
                for group in group_matches:
                    groups_by_id[group.id] = group
                continue

            people_matches = [
                p
                for p in await self.profiles.search_by_name(line)
                if not profile_reason(p) and self._profile_in_scope(p, scope)
            ]
            if people_matches:
                for profile in people_matches:
                    people_by_id[profile.id] = profile
                continue

            unmatched.append(line)

        groups = [
            {"id": g.id, "title": g.title}
            for g in sorted(groups_by_id.values(), key=lambda g: (g.title, g.id))
        ]
        people = [
            {
                "id": p.id,
                "full_name": p.full_name,
                "kind": _profile_kind(p),
                "max_user_id": p.max_user_id,
                "telegram_user_id": p.telegram_user_id,
            }
            for p in sorted(people_by_id.values(), key=lambda p: (p.full_name, p.id))
        ]
        return {"groups": groups, "people": people, "unmatched": unmatched}
