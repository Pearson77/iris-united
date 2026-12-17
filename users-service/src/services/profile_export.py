"""Формирует XLSX-выгрузку профилей с учётом маски доступа."""

from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from typing import TYPE_CHECKING, Literal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.api.serialization import ProfileMask, profile_mask
from src.config import get_settings
from src.db.models import (
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
    Direction,
    Profile,
    StudyGroup,
)
from src.services.policy import ACT_VIEW, RES_GROUPS, AuthorizationContext

# Только для аннотаций: сборка файла не должна тянуть за собой сам сброс -- она
# работает и без него, а `credentials` для неё просто словарь значений.
if TYPE_CHECKING:
    from src.services.account_reset import IssuedCredentials

ProfileExportKind = Literal["employees", "students"]


@dataclass(frozen=True, slots=True)
class ExportField:
    key: str
    label: str


EMPLOYEE_EXPORT_FIELDS = (
    ExportField("id", "ID"),
    ExportField("surname", "Фамилия"),
    ExportField("first_name", "Имя"),
    ExportField("patronymic", "Отчество"),
    ExportField("full_name", "ФИО"),
    ExportField("roles", "Роли"),
    ExportField("subdivisions", "Подразделения"),
    ExportField("status", "Статус"),
    ExportField("login", "Логин"),
    ExportField("access_status", "Статус доступа"),
    ExportField("max_id", "MAX ID"),
    ExportField("tg_id", "Telegram ID"),
    ExportField("personal_folder_url", "Личная папка"),
    ExportField("curated_groups", "Курируемые группы"),
)

STUDENT_EXPORT_FIELDS = (
    ExportField("id", "ID"),
    ExportField("surname", "Фамилия"),
    ExportField("first_name", "Имя"),
    ExportField("patronymic", "Отчество"),
    ExportField("full_name", "ФИО"),
    ExportField("personal_number", "Личный номер"),
    ExportField("birth_date", "Дата рождения"),
    ExportField("study_group", "Учебная группа"),
    ExportField("direction", "Направление"),
    ExportField("study_profile", "Направленность (профиль)"),
    ExportField("subdivision", "Подразделение"),
    ExportField("course", "Курс"),
    ExportField("education_level", "Уровень образования"),
    ExportField("funding_type", "Вид затрат"),
    ExportField("status", "Статус"),
    ExportField("login", "Логин"),
    ExportField("access_status", "Статус доступа"),
    ExportField("max_id", "MAX ID"),
    ExportField("tg_id", "Telegram ID"),
)

EXPORT_FIELDS: dict[ProfileExportKind, tuple[ExportField, ...]] = {
    "employees": EMPLOYEE_EXPORT_FIELDS,
    "students": STUDENT_EXPORT_FIELDS,
}

# Идентификаторы человека в мессенджерах. Они не «ещё одна колонка справочника»:
# по ним пишут в личку от лица бота, поэтому выгружать их может только
# администратор. Раньше остальные получали колонку заглушек «Недоступно» —
# бессмысленный столбец, из-за которого поле выглядело доступным.
TECHNICAL_EXPORT_FIELDS: frozenset[str] = frozenset({"max_id", "tg_id"})

# Пароль намеренно не входит в `EXPORT_FIELDS`: тогда его нельзя запросить через
# `fields` -- роутер отвергает неизвестные ключи. Колонка появляется только
# вместе со сбросом паролей и только по решению сервера.
LOGIN_EXPORT_FIELD_KEY = "login"
PASSWORD_EXPORT_FIELD = ExportField("password", "Пароль")

# Что стоит в колонке пароля у того, кому его не меняли (сам администратор).
PASSWORD_NOT_RESET = "Не сброшен"

_EDUCATION_LEVEL_LABELS = {
    "bachelor": "Бакалавриат",
    "specialist": "Специалитет",
    "master": "Магистратура",
    "postgraduate": "Аспирантура",
}
_FUNDING_TYPE_LABELS = {
    "budget": "Бюджет",
    "contract": "По договору",
}
_PROTECTED_VALUE = "Недоступно"


def is_student_profile(profile: Profile) -> bool:
    """Повторяет разделение справочников: служебная роль сильнее роли студента."""
    has_staff_role = any(role.code != STUDENT_ROLE for role in profile.roles)
    if has_staff_role:
        return False
    return profile.study_group_id is not None or STUDENT_ROLE in profile.role_codes


def profile_matches_export_kind(profile: Profile, kind: ProfileExportKind) -> bool:
    if kind == "employees":
        return not is_student_profile(profile)
    if profile.broadcast_education_allowed is True and profile.broadcast_enrollments:
        return True
    if 'staff_member' in profile.role_codes:
        return profile.study_group_id is not None or STUDENT_ROLE in profile.role_codes
    return is_student_profile(profile)


def _account_status(profile: Profile, mask: ProfileMask) -> str:
    if not mask.account:
        return _PROTECTED_VALUE
    if profile.account is None:
        return "Нет учётной записи"
    return "Доступ разрешён" if profile.account.is_active else "Доступ заблокирован"


def _curated_groups(profile: Profile, context: AuthorizationContext) -> str:
    """Возвращает только те курируемые группы, которые доступны экспортирующему."""
    titles = (
        link.study_group.title
        for link in profile.curator_links
        if context.allows_group(
            link.study_group.direction.subdivision_id,
            link.study_group_id,
            RES_GROUPS,
            ACT_VIEW,
        )
    )
    return ", ".join(sorted(titles))


def _profile_values(
    profile: Profile, mask: ProfileMask, context: AuthorizationContext
) -> dict[str, str | int]:
    group = profile.study_group
    direction = group.direction if group is not None else None
    personal = mask.contacts and not get_settings().hide_personal_fields

    return {
        "id": profile.id,
        "surname": profile.surname,
        "first_name": profile.first_name,
        "patronymic": profile.patronymic,
        "full_name": profile.full_name,
        "roles": ", ".join(role.name for role in profile.roles)
        if mask.account
        else _PROTECTED_VALUE,
        "subdivisions": ", ".join(item.name for item in profile.subdivisions),
        "status": "Активен" if profile.is_active else "Отключён",
        "login": (
            profile.account.username
            if mask.account and profile.account is not None
            else "" if mask.account else _PROTECTED_VALUE
        ),
        "access_status": _account_status(profile, mask),
        # Строка обязательна: Excel не должен переводить 64-битный ID в научную
        # нотацию и терять младшие разряды.
        "max_id": (
            str(profile.max_user_id or "") if mask.technical else _PROTECTED_VALUE
        ),
        "tg_id": (
            str(profile.telegram_user_id or "")
            if mask.technical
            else _PROTECTED_VALUE
        ),
        "personal_folder_url": (
            profile.personal_folder_url if mask.account else _PROTECTED_VALUE
        ),
        "curated_groups": _curated_groups(profile, context),
        "personal_number": profile.personal_number if personal else "",
        "birth_date": (
            profile.birth_date.strftime("%d.%m.%Y")
            if personal and profile.birth_date is not None
            else ""
        ),
        "study_group": group.title if group is not None else "",
        "direction": direction.catalog_profile.direction.name if direction is not None and direction.catalog_profile else (direction.name if direction is not None else ""),
        "study_profile": group.direction_profile.name if group is not None and group.direction_profile else (direction.name if direction is not None else ""),
        "subdivision": (
            direction.subdivision.name
            if direction is not None and direction.subdivision is not None
            else ""
        ),
        "course": group.course if group is not None and group.course is not None else "",
        "education_level": (
            _EDUCATION_LEVEL_LABELS.get(group.education_level, group.education_level)
            if group is not None
            else ""
        ),
        "funding_type": (
            _FUNDING_TYPE_LABELS.get(profile.funding_type, profile.funding_type)
            if mask.contacts
            else _PROTECTED_VALUE
        ),
    }


def _build_xlsx(
    *,
    sheet_title: str,
    headers: list[str],
    rows: list[list[str | int]],
    file_name: str,
) -> dict[str, str]:
    """Собирает лист с шапкой-фильтром и отдаёт `DownloadPayload` для frontend."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"

    sheet.append(headers)
    header_fill = PatternFill("solid", fgColor="4F46E5")
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")

    for row in rows:
        sheet.append(row)

    # Внешние ссылки (сейчас это личные папки) должны открываться из Excel, а не
    # оставаться обычным текстом. Схемы ограничены http(s), как и при сохранении
    # ссылки в профиле.
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith(
                ("https://", "http://")
            ):
                cell.hyperlink = cell.value
                cell.style = "Hyperlink"

    for index, header in enumerate(headers, start=1):
        values = [header]
        values.extend(str(row[index - 1]) for row in rows)
        width = min(max(len(value) for value in values) + 2, 60)
        sheet.column_dimensions[get_column_letter(index)].width = max(width, 10)

    output = BytesIO()
    workbook.save(output)
    return {
        "file_name": file_name,
        "format": "xlsx",
        "content_base64": b64encode(output.getvalue()).decode("ascii"),
    }


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M")


def _credential_values(
    profile: Profile,
    credentials: dict[int, IssuedCredentials],
    values: dict[str, str | int],
) -> dict[str, str | int]:
    """Подменяет логин выданным и добавляет пароль.

    Логин берётся из результата сброса, а не из `profile.account`: у только что
    созданной учётной записи связь в загруженном профиле ещё не заполнена.
    """
    issued = credentials.get(profile.id)
    if issued is None:
        # Профиль пропущен (это сам администратор) -- логин остаётся прежним.
        return {"password": PASSWORD_NOT_RESET}
    return {"login": issued.username, "password": issued.password}


def build_profile_export(
    profiles: list[Profile],
    fields: list[str],
    context: AuthorizationContext,
    kind: ProfileExportKind,
    credentials: dict[int, IssuedCredentials] | None = None,
) -> dict[str, str]:
    """Возвращает совместимый с frontend `DownloadPayload` XLSX-файл.

    `credentials` -- результат сброса паролей. Когда он передан, к выбранным
    колонкам принудительно добавляются логин и пароль: файл с паролями без
    логинов бесполезен, а забыть отметить «Логин» галочкой легко.
    """
    field_map = {item.key: item for item in EXPORT_FIELDS[kind]}
    if credentials is not None:
        field_map[PASSWORD_EXPORT_FIELD.key] = PASSWORD_EXPORT_FIELD
        fields = [field for field in fields if field != PASSWORD_EXPORT_FIELD.key]
        if LOGIN_EXPORT_FIELD_KEY not in fields:
            fields = [*fields, LOGIN_EXPORT_FIELD_KEY]
        # Пароль -- всегда последняя колонка, сразу за логином.
        fields = [*fields, PASSWORD_EXPORT_FIELD.key]

    rows: list[list[str | int]] = []
    for profile in profiles:
        values = _profile_values(profile, profile_mask(context, profile), context)
        if credentials is not None:
            values.update(_credential_values(profile, credentials, values))
        rows.append([values[field] for field in fields])

    return _build_xlsx(
        sheet_title="Сотрудники" if kind == "employees" else "Студенты",
        headers=[field_map[field].label for field in fields],
        rows=rows,
        file_name=f"{kind}_{_timestamp()}.xlsx",
    )


# Состав группы: № по порядку, ФИО и вид затрат — и одинаковые для всех строк
# группа, направление, кафедра, курс. Последние четыре дублируются в каждой
# строке намеренно: выгрузку сводят с такими же выгрузками других групп, и без
# них строки нельзя различить.
ROSTER_EXPORT_HEADERS = (
    "№",
    "ФИО",
    "Вид затрат",
    "Учебная группа",
    "Направление",
    "Профиль",
    "Кафедра",
    "Курс",
)


def build_study_group_roster_export(
    group: StudyGroup, students: list[Profile]
) -> dict[str, str]:
    """XLSX со списком учебной группы. Маски профилей здесь нет намеренно:
    состав группы закрыт правами на саму группу, как и её карточка."""
    direction = group.direction
    subdivision = direction.subdivision if direction is not None else None
    group_columns: list[str | int] = [
        group.title,
        direction.catalog_profile.direction.name if direction is not None and direction.catalog_profile else (direction.name if direction is not None else ""),
        group.direction_profile.name if group.direction_profile else (direction.name if direction is not None else ""),
        subdivision.name if subdivision is not None else "",
        group.course if group.course is not None else "",
    ]
    rows: list[list[str | int]] = [
        [
            index,
            student.full_name,
            _FUNDING_TYPE_LABELS.get(student.funding_type, student.funding_type),
            *group_columns,
        ]
        for index, student in enumerate(students, start=1)
    ]
    return _build_xlsx(
        sheet_title="Состав группы",
        headers=list(ROSTER_EXPORT_HEADERS),
        rows=rows,
        file_name=f"{group.slug or group.id}_{_timestamp()}.xlsx",
    )


# Перечень групп и перечень направлений выгружаются в том порядке и составе,
# который пользователь видит в таблице: фильтры и сортировка живут во
# фронтенде, сервер лишь собирает строки и отсекает то, что вне области доступа.
STUDY_GROUPS_EXPORT_HEADERS = (
    "№",
    "Группа",
    "Уровень образования",
    "Курс",
    "Шифр направления",
    "Направление",
    "Профиль",
    "Кафедра",
    "Кураторы",
    "Кураторы-студенты",
    "Староста",
    "Студентов",
    "Чат в MAX",
    "Почта для рассылки",
    "Сведения из источников",
)

DIRECTIONS_EXPORT_HEADERS = (
    "№",
    "Шифр",
    "Направление",
    "Профиль",
    "Кафедра",
    "Префикс групп",
    "Учебных групп",
)


def _curator_names(group: StudyGroup, *, students: bool) -> str:
    """Кураторы одного вида через запятую: преподаватели и студенты — разные
    колонки, как и разные поля в карточке группы."""
    return ", ".join(
        link.curator.full_name
        for link in group.curator_links
        if (STUDENT_CURATOR_ROLE in link.curator.role_codes) == students
    )


def build_study_groups_export(
    groups: list[StudyGroup], student_counts: dict[int, int]
) -> dict[str, str]:
    """XLSX с перечнем учебных групп в переданном порядке."""
    rows: list[list[str | int]] = []
    for index, group in enumerate(groups, start=1):
        direction = group.direction
        subdivision = direction.subdivision if direction is not None else None
        rows.append(
            [
                index,
                group.title,
                _EDUCATION_LEVEL_LABELS.get(group.education_level, ""),
                group.course if group.course is not None else "",
                direction.code if direction is not None else "",
                direction.catalog_profile.direction.name if direction is not None and direction.catalog_profile else (direction.name if direction is not None else ""),
                group.direction_profile.name if group.direction_profile else (direction.name if direction is not None else ""),
                subdivision.name if subdivision is not None else "",
                _curator_names(group, students=False),
                _curator_names(group, students=True),
                group.headman.full_name if group.headman is not None else "",
                student_counts.get(group.id, 0),
                group.max_chat_link or "",
                group.mailing_email or "",
                group.reference_notes or "",
            ]
        )
    return _build_xlsx(
        sheet_title="Учебные группы",
        headers=list(STUDY_GROUPS_EXPORT_HEADERS),
        rows=rows,
        file_name=f"study_groups_{_timestamp()}.xlsx",
    )


def build_directions_export(
    directions: list[Direction], group_counts: dict[int, int]
) -> dict[str, str]:
    """XLSX с перечнем направлений подготовки в переданном порядке."""
    rows: list[list[str | int]] = [
        [
            index,
            direction.code,
            direction.catalog_profile.direction.name if direction.catalog_profile else direction.name,
            direction.name,
            direction.subdivision.name if direction.subdivision is not None else "",
            direction.group_prefix,
            group_counts.get(direction.id, 0),
        ]
        for index, direction in enumerate(directions, start=1)
    ]
    return _build_xlsx(
        sheet_title="Направления",
        headers=list(DIRECTIONS_EXPORT_HEADERS),
        rows=rows,
        file_name=f"directions_{_timestamp()}.xlsx",
    )


def build_direction_summary_export(directions: list[Direction]) -> dict[str, str]:
    """Одна строка на направление, без строк закреплённых профилей."""
    grouped: dict[str, dict] = {}
    for direction in directions:
        name = direction.catalog_profile.direction.name if direction.catalog_profile else direction.name
        key = direction.code or name
        row = grouped.setdefault(key, {"code": direction.code, "name": name, "prefixes": []})
        prefix = direction.group_prefix.strip()
        if prefix and prefix not in row["prefixes"]:
            row["prefixes"].append(prefix)
    return _build_xlsx(
        sheet_title="Направления", headers=["№", "Шифр направления", "Название направления", "Префиксы групп"],
        rows=[[index, row["code"], row["name"], ", ".join(row["prefixes"])]
              for index, row in enumerate(grouped.values(), start=1)],
        file_name=f"directions_summary_{_timestamp()}.xlsx",
    )
