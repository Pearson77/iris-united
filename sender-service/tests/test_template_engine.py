import pytest

from src.services.template_engine import TemplateEngine


class TestTemplateEngine:
    def test_render_simple(self):
        result = TemplateEngine.render(
            "Hello {name}", first_name="Ivan", patronymic="Ivanovich"
        )
        assert result == "Hello Ivan Ivanovich"

    def test_render_missing_profile_variable_as_empty_string(self):
        result = TemplateEngine.render("Hello {name}", surname="Petrov")
        assert result == "Hello "

    def test_missing_placeholder_keeps_an_empty_line(self):
        result = TemplateEngine.render("До\n{chat_link}\nПосле")
        assert result == "До\n\nПосле"

    def test_render_name_is_first_and_patronymic(self):
        result = TemplateEngine.render(
            "{name}",
            full_name="Petrov Ivan Ivanovich",
            surname="Petrov",
            first_name="Ivan",
            patronymic="Ivanovich",
        )
        assert result == "Ivan Ivanovich"

    def test_render_short_name(self):
        result = TemplateEngine.render(
            "{short_name}",
            surname="Ivanov",
            first_name="Ivan",
            patronymic="Ivanovich",
        )
        assert result == "Ivanov I.I."

    def test_render_short_name_without_patronymic(self):
        result = TemplateEngine.render(
            "{short_name}",
            surname="Ivanov",
            first_name="Ivan",
        )
        assert result == "Ivanov I."

    def test_render_with_all_vars(self):
        result = TemplateEngine.render(
            "{full_name} ({roles})",
            full_name="Ivan Ivanov",
            roles="Operator",
        )
        assert result == "Ivan Ivanov (Operator)"

    def test_render_chat_link(self):
        result = TemplateEngine.render(
            "Чат группы: {chat_link}",
            chat_link="https://max.ru/join/abc",
        )
        assert result == "Чат группы: https://max.ru/join/abc"

    def test_render_missing_chat_link_as_empty_string(self):
        assert TemplateEngine.render("{chat_link}") == ""

    def test_custom_variable_cannot_override_chat_link(self):
        result = TemplateEngine.render(
            "{chat_link}",
            chat_link="https://max.ru/join/abc",
            custom_variables={"chat_link": "https://evil.example/join"},
        )

        assert result == "https://max.ru/join/abc"

    def test_a_broken_template_is_sent_as_plain_text(self):
        """Незакрытая скобка — это текст со скобкой, а не повод уронить рассылку."""
        assert TemplateEngine.render("Скидка 50% {") == "Скидка 50% {"
        assert TemplateEngine.render("Занято {} мест") == "Занято {} мест"

    def test_variables_are_reusable_across_several_strings(self):
        """Текст, подписи кнопок и адреса считаются по одному набору значений."""
        variables = TemplateEngine.variables(
            first_name="Иван", chat_link="https://max.ru/join/abc"
        )
        assert TemplateEngine.apply("Привет, {first_name}!", variables) == "Привет, Иван!"
        assert TemplateEngine.apply("{chat_link}", variables) == "https://max.ru/join/abc"

    def test_resolve_roles(self):
        assert TemplateEngine.resolve_roles(["Op", "Sec"]) == "Op, Sec"

    def test_resolve_roles_empty(self):
        assert TemplateEngine.resolve_roles([]) == ""

    def test_render_custom_imported_variables(self):
        result = TemplateEngine.render(
            "Договор {номер_договора}, аудитория {аудитория}",
            custom_variables={"номер_договора": "00123", "аудитория": "А-101"},
        )
        assert result == "Договор 00123, аудитория А-101"

    def test_unknown_custom_variable_is_empty(self):
        assert TemplateEngine.render("Код {неизвестно}") == "Код "

    def test_empty_custom_variable_is_empty(self):
        assert TemplateEngine.render(
            "Код {номер_договора}",
            custom_variables={"номер_договора": None},
        ) == "Код "

    def test_custom_variable_cannot_override_profile_data(self):
        result = TemplateEngine.render(
            "Получатель: {full_name}",
            full_name="Иванов Иван Иванович",
            custom_variables={"full_name": "Подмена"},
        )

        assert result == "Получатель: Иванов Иван Иванович"

    def test_html_render_escapes_untrusted_recipient_values(self):
        values = TemplateEngine.variables(
            full_name='<a href="https://evil.example">Дарья</a>',
            custom_variables={"note": "<script>alert(1)</script>"},
        )

        result = TemplateEngine.apply_html("{full_name}: {note}", values)

        assert result == (
            '&lt;a href="https://evil.example"&gt;Дарья&lt;/a&gt;: '
            "&lt;script&gt;alert(1)&lt;/script&gt;"
        )

    def test_group_curator_placeholders_are_deduplicated_and_formatted(self):
        teacher = {
            "profile_id": 10,
            "full_name": "Образцов Александр Анатольевич",
            "max_user_id": 123,
            "max_display_name": "Образцов Александр",
            "contacts": {"email": ["solovev_aa@mirea.ru"]},
        }
        student = {
            "profile_id": 20,
            "full_name": "Никитина Александра Вадимовна",
            "max_user_id": 456,
            "max_display_name": "Александра Лобова",
            "contacts": {
                "phone": ["+7 (985) 164-65-68"],
                "email": ["lobovaaleksandra@bk.ru"],
                "vk": ["https://vk.com/chronicles_of.amber"],
                "telegram": ["https://t.me/advokatov_40"],
            },
        }
        contexts = [
            {
                "group_id": 1,
                "teacher_curators": [teacher],
                "student_curators": [student],
            },
            {"group_id": 2, "teacher_curators": [teacher], "student_curators": []},
        ]

        values = TemplateEngine.variables(
            group_curator_context=contexts, enable_max_profile_link=True
        )

        assert values["teacher_curators"] == (
            "Образцов Александр Анатольевич "
            '<a href="max://user/123">Образцов Александр</a> '
            "(solovev_aa@mirea.ru)"
        )
        assert values["student_curators"] == (
            "Никитина Александра Вадимовна "
            '<a href="max://user/456">Александра Лобова</a> '
            "(https://vk.com/chronicles_of.amber https://t.me/advokatov_40)"
        )
        # `{student_curator_contacts}` из системы удалён: телефон и почта
        # куратора-студента раздавались всей аудитории рассылки, а связаться с
        # ним и так можно через `{student_curators}` -- там ссылка на профиль.
        # Неизвестное имя переменной шаблонизатор гасит в пустую строку.
        assert "student_curator_contacts" not in values
        assert values["student_curator_contacts"] == ""

    def test_group_curator_max_links_are_disabled_outside_max(self):
        values = TemplateEngine.variables(
            group_curator_context=[
                {
                    "teacher_curators": [
                        {
                            "profile_id": 1,
                            "full_name": "Иванов Иван Иванович",
                            "max_user_id": 123,
                            "max_display_name": "Иван Иванов",
                            "contacts": {},
                        }
                    ]
                }
            ],
            enable_max_profile_link=False,
        )
        assert values["teacher_curators"] == "Иванов Иван Иванович"

    def test_group_curator_values_are_html_escaped(self):
        values = TemplateEngine.variables(
            group_curator_context=[
                {
                    "student_curators": [
                        {
                            "profile_id": 1,
                            "full_name": "Иванов <Иван>",
                            "max_user_id": 123,
                            "max_display_name": "Иван & Иванов",
                            "contacts": {"vk": ["https://vk.com/a&b"]},
                        }
                    ]
                }
            ],
            enable_max_profile_link=True,
        )
        assert "Иванов &lt;Иван&gt;" in values["student_curators"]
        assert ">Иван &amp; Иванов</a>" in values["student_curators"]
        assert "https://vk.com/a&amp;b" in values["student_curators"]

    def test_group_students_are_sorted_and_rendered_for_max(self):
        values = TemplateEngine.variables(
            group_curator_context=[
                {
                    "group_id": 1,
                    "group_title": "ТКБО-01-26",
                    "students": [
                        {
                            "profile_id": 20,
                            "full_name": "Яковлев Ян Янович",
                            "surname": "Яковлев",
                            "first_name": "Ян",
                            "patronymic": "Янович",
                            "max_user_id": 303,
                            "max_display_name": "Ян & Яковлев",
                        },
                        {
                            "profile_id": 10,
                            "full_name": "Андреев <Алексей> Андреевич",
                            "surname": "Андреев",
                            "first_name": "Алексей",
                            "patronymic": "Андреевич",
                            "max_user_id": None,
                            "max_display_name": "",
                        },
                    ],
                }
            ],
            enable_max_profile_link=True,
        )

        assert values["group_students"] == (
            "Группа ТКБО-01-26:\n"
            "1. Андреев &lt;Алексей&gt; Андреевич — не зарегистрирован в MAX\n"
            '2. Яковлев Ян Янович — <a href="max://user/303">'
            "Ян &amp; Яковлев</a>"
        )

    def test_group_students_use_text_outside_max(self):
        values = TemplateEngine.variables(
            group_curator_context=[
                {
                    "group_id": 1,
                    "group_title": "ТКБО-01-26",
                    "students": [
                        {
                            "profile_id": 20,
                            "full_name": "Яковлев Ян Янович",
                            "surname": "Яковлев",
                            "first_name": "Ян",
                            "patronymic": "Янович",
                            "max_user_id": 303,
                            "max_display_name": "Ян Яковлев",
                        }
                    ],
                }
            ],
        )

        assert "max://" not in values["group_students"]
        assert values["group_students"].endswith(
            "Яковлев Ян Янович — зарегистрирован в MAX — Ян Яковлев"
        )

    def test_group_students_excel_filter_is_exact_and_unknown_is_empty(self):
        contexts = [
            {
                "group_id": 1,
                "group_title": "ТКБО-01-26",
                "students": [],
            },
            {
                "group_id": 2,
                "group_title": "ТКБО-02-26",
                "students": [],
            },
        ]

        all_groups = TemplateEngine.variables(group_curator_context=contexts)[
            "group_students"
        ]
        assert all_groups == (
            "Группа ТКБО-01-26:\nНет активных студентов\n\n"
            "Группа ТКБО-02-26:\nНет активных студентов"
        )
        selected = TemplateEngine.variables(
            group_curator_context=contexts,
            custom_variables={"ГРУППА": "  ткбо-02-26  "},
        )["group_students"]
        assert selected == "Группа ТКБО-02-26:\nНет активных студентов"
        unknown = TemplateEngine.variables(
            group_curator_context=contexts,
            custom_variables={"study_group": "НЕТ-ТАКОЙ-ГРУППЫ"},
        )["group_students"]
        assert unknown == ""

    def test_group_students_filter_ignores_typographic_differences(self):
        """Столбец Excel и справочник расходятся в «ё», регистре и пробелах.

        Раньше любое такое расхождение выбрасывало из фильтра все группы, и
        плейсхолдер молча становился пустой строкой — то есть пустым сообщением.
        """
        contexts = [
            {"group_id": 3, "group_title": "Зелёная  группа", "students": []},
        ]

        for written in (
            "Зеленая группа",
            "ЗЕЛЁНАЯ ГРУППА",
            "Зелёная группа",
        ):
            selected = TemplateEngine.variables(
                group_curator_context=contexts,
                custom_variables={"группа": written},
            )["group_students"]
            assert selected == "Группа Зелёная  группа:\nНет активных студентов"

    def test_group_students_withheld_by_permissions_render_as_empty(self):
        """Отказ по правам — не «в группе никого нет».

        users-service помечает вычищенный состав `students_restricted`. Без этой
        пометки пустой список выглядел бы как настоящая пустая группа, и в
        беседу ушло бы «Нет активных студентов».
        """
        restricted = TemplateEngine.variables(
            group_curator_context=[
                {
                    "group_id": 4,
                    "group_title": "ТКБО-01-26",
                    "students": [],
                    "students_restricted": True,
                }
            ]
        )["group_students"]

        assert restricted == ""

    def test_placeholders_lists_template_names_without_repeats(self):
        assert TemplateEngine.placeholders("{name}, {group_students} — {name}") == [
            "name",
            "group_students",
        ]
        assert TemplateEngine.placeholders("Просто текст") == []
        # Нешаблонная строка: `apply` отправляет её как есть, и назвать в ней
        # нечего.
        assert TemplateEngine.placeholders("Скидка 50% {") == []

    @pytest.mark.parametrize("user_id", [0, -1, 2**63, "١٢٣", "1e3"])
    def test_max_profile_anchor_rejects_invalid_user_ids(self, user_id):
        assert TemplateEngine.max_profile_anchor(user_id, "Дарья") == ""
