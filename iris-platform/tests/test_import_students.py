from __future__ import annotations

from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook

from scripts import import_students as target


def _save_book(path: Path, sheets: list[tuple[str, list[list[object]]]]) -> None:
    workbook = Workbook()
    for index, (title, rows) in enumerate(sheets):
        worksheet = workbook.active if index == 0 else workbook.create_sheet()
        worksheet.title = title
        for row in rows:
            worksheet.append(row)
    workbook.save(path)


def _empty_snapshot(**overrides) -> target.DbSnapshot:
    values = {
        "role_id": 7,
        "role_names": {7: "Студент"},
        "groups": {},
        "group_titles": {},
        "directions_by_prefix": {},
        "directions_by_code": {},
        "directions_by_name": {},
        "direction_names": {},
        "profiles_by_number": {},
        "profiles_by_email": {},
        "profiles_by_telegram": {},
        "profiles_by_name": {},
        "profile_names": {},
        "profile_fields": {},
        "profile_roles": {},
        "profile_contacts": {},
        "telegram_usernames": {},
    }
    values.update(overrides)
    return target.DbSnapshot(**values)


def test_new_namesakes_with_different_emails_remain_two_people() -> None:
    students = [
        target.SourceStudent(
            workbook="students.xlsx", sheet="Обучающиеся", row=row,
            full_name="Снегирев Дмитрий Сергеевич", group="РРБО-01-26",
            emails=(email,),
        )
        for row, email in (
            (2, "fomichev.d.s1@edu.mirea.ru"),
            (3, "fomichev.d.s@edu.mirea.ru"),
        )
    ]
    snapshot = _empty_snapshot(groups={"РРБО-01-26": (1, "РРБО-01-26")})
    plans, _ = target.build_plan(
        target.ParsedWorkbook(students=students, warnings=[]), snapshot,
        today=date(2026, 10, 3),
    )
    assert len(plans) == 2
    assert all(not plan.blocked and plan.profile_id is None for plan in plans)


def test_two_sheet_workbook_enriches_students_without_importing_persons_twice(
    tmp_path: Path,
) -> None:
    path = tmp_path / "masters.xlsx"
    _save_book(
        path,
        [
            (
                "Персоны",
                [
                    [
                        "ФИО",
                        "Дата рождения",
                        "Контактный телефон",
                        "Мобильный телефон",
                        "E-mail",
                    ],
                    [
                        "Иванов Иван Иванович",
                        "01.02.2003",
                        "+7 (900) 111-22-33",
                        "89002223344",
                        "IVAN@EXAMPLE.RU",
                    ],
                    [
                        "Лишний Человек",
                        "03.04.2003",
                        "+7 900 000-00-00",
                        "",
                        "extra@example.ru",
                    ],
                ],
            ),
            (
                "Обучающиеся",
                [
                    [
                        "ФИО",
                        "Дата рождения",
                        "Личный номер",
                        "Группа",
                        "Направление подготовки (специальность)",
                        "Вид затрат",
                    ],
                    [
                        "Иванов Иван Иванович",
                        "01.02.2003",
                        "26М0001",
                        "ЭНМО-01-26",
                        "11.04.04 Электроника",
                        "бюджет",
                    ],
                ],
            ),
        ],
    )

    parsed = target.parse_workbook(path)

    assert len(parsed.students) == 1
    student = parsed.students[0]
    assert student.personal_number == "26М0001"
    assert student.phones == ("+79001112233", "+79002223344")
    assert student.emails == ("ivan@example.ru",)
    assert student.funding_type == target.FUNDING_TYPE_BUDGET
    assert student.location == "masters.xlsx / Обучающиеся!2"


def test_flat_workbook_reads_ticket_course_multiple_emails_and_telegram(
    tmp_path: Path,
) -> None:
    path = tmp_path / "students.xlsx"
    _save_book(
        path,
        [
            (
                "Студенты",
                [
                    [
                        "Полное ФИО",
                        "Фамилия",
                        "Имя",
                        "Отчество",
                        "Номер билета",
                        "Группа студента",
                        "Курс",
                        "Направление",
                        "UserID в ТГ",
                        "UserName в ТГ",
                        "Телефон",
                        "Личная почта",
                        "Рабочая почта",
                    ],
                    [
                        "Петров Пётр Петрович",
                        "Петров",
                        "Пётр",
                        "Петрович",
                        "25Б0001",
                        "ЭЭБО-01-25",
                        2,
                        "11.03.04 Электроника и наноэлектроника",
                        874557781,
                        "petrov",
                        "89001112233",
                        "p@example.ru",
                        "p@edu.mirea.ru",
                    ],
                ],
            )
        ],
    )

    student = target.parse_workbook(path).students[0]

    assert (student.surname, student.first_name, student.patronymic) == (
        "Петров",
        "Пётр",
        "Петрович",
    )
    assert student.personal_number == "25Б0001"
    assert student.course == 2
    assert student.emails == ("p@example.ru", "p@edu.mirea.ru")
    assert student.telegram_user_id == 874557781
    assert student.telegram_username == "petrov"
    assert student.contacts[target.CONTACT_TYPE_TELEGRAM] == ("https://t.me/petrov",)


def test_plan_uses_combined_direction_code_and_explicit_course() -> None:
    source = target.SourceStudent(
        workbook="students.xlsx",
        sheet="Студенты",
        row=2,
        full_name="Петров Пётр Петрович",
        surname="Петров",
        first_name="Пётр",
        patronymic="Петрович",
        personal_number="25Б0001",
        group="ЭЭБО-01-25",
        course=2,
        direction_name="11.03.04 Электроника и наноэлектроника",
        telegram_user_id=874557781,
        telegram_username="petrov",
    )
    snapshot = _empty_snapshot(
        directions_by_code={"11.03.04": [12]},
        direction_names={12: "Электроника и наноэлектроника"},
    )

    plans, groups = target.build_plan(
        target.ParsedWorkbook([source], []), snapshot, today=date(2026, 8, 28)
    )

    assert plans[0].matched_by == target.MATCH_NEW
    assert plans[0].telegram_after == "874557781"
    assert groups["ЭЭБО-01-25"].course == 2
    assert groups["ЭЭБО-01-25"].education_level == target.EDUCATION_LEVEL_BACHELOR


def test_plan_blocks_conflicting_personal_number_and_telegram_holders() -> None:
    source = target.SourceStudent(
        workbook="students.xlsx",
        sheet="Студенты",
        row=2,
        full_name="Петров Пётр Петрович",
        personal_number="25Б0001",
        telegram_user_id=874557781,
    )
    snapshot = _empty_snapshot(
        profiles_by_number={"25Б0001": [10]},
        profiles_by_telegram={874557781: [20]},
    )

    plans, _groups = target.build_plan(
        target.ParsedWorkbook([source], []), snapshot, today=date(2026, 8, 28)
    )

    assert plans[0].blocked is True
    assert "личный номер указывает на профиль #10" in plans[0].problems[0]


def test_current_year_group_is_first_course_before_september() -> None:
    assert target.course_from_title("ТДМО-01-26", date(2026, 8, 28)) == 1


def test_repeat_plan_is_idempotent_for_profile_contacts_group_and_telegram() -> None:
    source = target.SourceStudent(
        workbook="students.xlsx",
        sheet="Студенты",
        row=2,
        full_name="Петров Пётр Петрович",
        surname="Петров",
        first_name="Пётр",
        patronymic="Петрович",
        birth_date=date(2005, 1, 2),
        personal_number="25Б0001",
        group="ЭЭБО-01-25",
        funding_type=target.FUNDING_TYPE_BUDGET,
        phones=("+79001112233",),
        emails=("p@example.ru", "p@edu.mirea.ru"),
        telegram_user_id=874557781,
        telegram_username="petrov",
    )
    snapshot = _empty_snapshot(
        groups={"ЭЭБО-01-25": (5, "ЭЭБО-01-25")},
        group_titles={5: "ЭЭБО-01-25"},
        profiles_by_number={"25Б0001": [10]},
        profiles_by_email={"p@example.ru": [10], "p@edu.mirea.ru": [10]},
        profiles_by_telegram={874557781: [10]},
        profiles_by_name={target.normalize_name(source.full_name): [10]},
        profile_names={10: source.full_name},
        profile_fields={
            10: (
                source.birth_date,
                source.personal_number,
                source.funding_type,
                5,
                source.telegram_user_id,
            )
        },
        profile_roles={10: {7}},
        profile_contacts={
            10: [
                (1, target.CONTACT_TYPE_PHONE, "+79001112233"),
                (2, target.CONTACT_TYPE_EMAIL, "p@example.ru"),
                (3, target.CONTACT_TYPE_EMAIL, "p@edu.mirea.ru"),
                (4, target.CONTACT_TYPE_TELEGRAM, "https://t.me/petrov"),
            ]
        },
        telegram_usernames={874557781: "petrov"},
    )

    plans, groups = target.build_plan(
        target.ParsedWorkbook([source], []), snapshot, today=date(2026, 8, 28)
    )

    assert groups == {}
    assert plans[0].matched_by == target.MATCH_NUMBER
    assert plans[0].touched is False


def test_report_writes_multiple_contacts_and_telegram_columns(tmp_path: Path) -> None:
    source = target.SourceStudent(
        workbook="students.xlsx",
        sheet="Студенты",
        row=2,
        full_name="Петров Пётр Петрович",
    )
    plan = target.StudentPlan(
        source=source,
        contact_changes=[
            (
                target.CONTACT_TYPE_EMAIL,
                ("old@example.ru",),
                ("a@example.ru", "b@example.ru"),
            )
        ],
        telegram_before="",
        telegram_after="874557781",
        telegram_username_after="petrov",
    )
    report = tmp_path / "report.xlsx"

    target.write_report(report, [plan], {}, [], applied=False)

    workbook = load_workbook(report, read_only=True, data_only=True)
    rows = list(workbook["Студенты"].iter_rows(values_only=True))
    headers = list(rows[0])
    values = dict(zip(headers, rows[1], strict=True))
    assert values["Почта: станет"] == "a@example.ru, b@example.ru"
    assert values["Telegram ID: станет"] == "874557781"
    assert values["Telegram username: станет"] == "petrov"
    workbook.close()


INSTITUTE_HEADER = [
    "№",
    "ФИО",
    "Тип УЛ",
    "Личный\nномер",
    "Состояние",
    "Курс",
    "Группа",
    "Направление подготовки (специальность)",
    "Выпускающее подр.",
]
IP_DEPARTMENT = "Кафедра индустриального программирования (Кафедра)"
IST = "09.03.02 Информационные системы и технологии"


def test_institute_roster_reads_state_course_direction_and_department(
    tmp_path: Path,
) -> None:
    path = tmp_path / "institute.xlsx"
    _save_book(
        path,
        [
            (
                "Лист1",
                [
                    INSTITUTE_HEADER,
                    [91, "Веселов Алексей Витальевич", "Паспорт РФ", "24Т0562",
                     "активный", "3", "ЭФБО-07-24", IST, IP_DEPARTMENT],
                    [92, "Отчисленный Пётр Иванович", "Паспорт РФ", "23Т0001",
                     "отчислен", "4", "ЭФБО-04-23", IST, IP_DEPARTMENT],
                ],
            )
        ],
    )

    parsed = target.parse_workbook(path)

    assert parsed.warnings == []
    first, second = parsed.students
    assert first.personal_number == "24Т0562"
    assert first.course == 3
    assert first.group == "ЭФБО-07-24"
    assert first.direction_name == IST
    assert first.direction_code == ""
    assert first.state == "активный"
    assert first.subdivision == IP_DEPARTMENT
    assert second.state == "отчислен"


def _roster_student(**overrides) -> target.SourceStudent:
    values = {
        "workbook": "institute.xlsx",
        "sheet": "Лист1",
        "row": 2,
        "full_name": "Веселов Алексей Витальевич",
        "personal_number": "24Т0562",  # кириллическая «Т»
        "group": "ЭФБО-07-24",
        "course": 3,
        "direction_name": IST,
        "state": "активный",
        "subdivision": IP_DEPARTMENT,
    }
    values.update(overrides)
    return target.SourceStudent(**values)


def test_plan_matches_personal_number_regardless_of_latin_letter() -> None:
    snapshot = _empty_snapshot(
        # В БД номер записан с латинской «T».
        profiles_by_number={target.personal_number_key("24T0562"): [10]},
        profile_names={10: "Веселов Алексей Витальевич"},
        profile_fields={10: (None, "24T0562", "", None, None)},
        profile_roles={10: {7}},
    )

    plans, _groups = target.build_plan(
        target.ParsedWorkbook([_roster_student()], []), snapshot, today=date(2026, 9, 28)
    )

    assert plans[0].profile_id == 10
    assert plans[0].matched_by == target.MATCH_NUMBER
    assert plans[0].grant_role is False
    # Книга — источник истины: номер приводится к её написанию.
    assert plans[0].field_changes == [("Личный номер", "24T0562", "24Т0562")]


def test_plan_picks_direction_by_department_when_code_is_shared() -> None:
    snapshot = _empty_snapshot(
        directions_by_code={"09.03.02": [21, 22]},
        directions_by_prefix={"ЭФБО": [21, 22]},
        direction_names={21: "ИСТ (КИП)", 22: "ИСТ (другая кафедра)"},
        direction_subdivisions={21: 5, 22: 6},
        subdivisions_by_name={
            target.normalize_subdivision("Кафедра индустриального программирования"): [5]
        },
    )

    plans, groups = target.build_plan(
        target.ParsedWorkbook([_roster_student()], []), snapshot, today=date(2026, 9, 28)
    )

    assert plans[0].group_create == "ЭФБО-07-24"
    assert groups["ЭФБО-07-24"].direction_id == 21
    assert groups["ЭФБО-07-24"].course == 3


def test_plan_reports_shared_code_without_department() -> None:
    snapshot = _empty_snapshot(
        directions_by_code={"09.03.02": [21, 22]},
        direction_subdivisions={21: 5, 22: 6},
    )

    plans, groups = target.build_plan(
        target.ParsedWorkbook([_roster_student(subdivision="")], []),
        snapshot,
        today=date(2026, 9, 28),
    )

    assert groups == {}
    assert "код 09.03.02 у нескольких направлений" in plans[0].problems[0]


def test_inactive_rows_are_skipped_and_existing_students_missing_from_book_listed() -> None:
    snapshot = _empty_snapshot(
        groups={"ЭФБО-04-23": (3, "ЭФБО-04-23")},
        group_titles={3: "ЭФБО-04-23"},
        profiles_by_number={target.personal_number_key("23Т0001"): [10]},
        profile_names={10: "Отчисленный Пётр Иванович", 11: "Забытый Иван Иванович"},
        profile_fields={
            10: (None, "23Т0001", "", 3, None),
            11: (None, "22Т0002", "", 3, None),
        },
        profile_roles={10: {7}, 11: {7}},
    )
    inactive = _roster_student(
        full_name="Отчисленный Пётр Иванович",
        personal_number="23Т0001",
        group="ЭФБО-04-23",
        state="отчислен",
    )

    plans, _groups = target.build_plan(
        target.ParsedWorkbook([inactive], []), snapshot, today=date(2026, 9, 28)
    )

    assert plans[0].blocked is True
    assert plans[0].matched_by == target.MATCH_INACTIVE
    assert plans[0].touched is False
    assert "профиль #10" in plans[0].problems[0]
    assert target.students_missing_from_book(plans, snapshot) == [
        (11, "Забытый Иван Иванович", "22Т0002", "ЭФБО-04-23")
    ]


def _curator_snapshot(roles: set[int]) -> target.DbSnapshot:
    return _empty_snapshot(
        role_names={7: "Студент", 8: "Куратор-студент", 9: "Сотрудник"},
        student_like_role_ids={8},
        groups={"ЭФБО-07-24": (3, "ЭФБО-07-24")},
        group_titles={3: "ЭФБО-07-24"},
        profiles_by_name={target.normalize_name("Веселов Алексей Витальевич"): [10]},
        profile_names={10: "Веселов Алексей Витальевич"},
        profile_fields={10: (None, "", "", None, None)},
        profile_roles={10: roles},
    )


def test_name_only_match_with_student_curator_grants_role_and_group() -> None:
    plans, _groups = target.build_plan(
        target.ParsedWorkbook([_roster_student()], []),
        _curator_snapshot({8}),
        today=date(2026, 9, 28),
    )

    plan = plans[0]
    assert plan.blocked is False
    assert plan.profile_id == 10
    assert plan.matched_by == target.MATCH_NAME
    assert plan.grant_role is True
    assert plan.group_changed and plan.group_after == "ЭФБО-07-24"
    assert ("Личный номер", "", "24Т0562") in plan.field_changes
    assert "куратор-студент" in plan.problems[0]


def test_name_only_match_with_curator_who_is_also_staff_stays_blocked() -> None:
    plans, _groups = target.build_plan(
        target.ParsedWorkbook([_roster_student()], []),
        _curator_snapshot({8, 9}),
        today=date(2026, 9, 28),
    )

    assert plans[0].blocked is True
    assert "Сотрудник" in plans[0].problems[0]
    assert "Куратор-студент" not in plans[0].problems[0]
