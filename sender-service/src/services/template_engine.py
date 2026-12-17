from __future__ import annotations

import html
import logging
from string import Formatter
from typing import ClassVar

from src.services.channel_content import messenger_content

logger = logging.getLogger(__name__)

_MAX_INT64 = 2**63 - 1


class _PlaceholderValues(dict[str, str]):
    def __missing__(self, key: str) -> str:
        # Отсутствующее значение не должно раскрывать получателю служебное имя
        # плейсхолдера. Если данных нет, на его месте остаётся пустая строка.
        return ""


class _HtmlPlaceholderValues(dict[str, str]):
    """Экранирует данные получателя, сохраняя доверенные HTML-фрагменты."""

    _safe_keys: ClassVar[frozenset[str]] = frozenset(
        {
            "max_profile_link",
            "my_max_profile",
            "teacher_curators",
            "student_curators",
            "group_students",
        }
    )

    def __missing__(self, key: str) -> str:
        return ""

    def __getitem__(self, key: str) -> str:
        value = super().__getitem__(key)
        return value if key in self._safe_keys else html.escape(value, quote=False)


class TemplateEngine:
    @staticmethod
    def variables(
        full_name: str = "",
        surname: str = "",
        first_name: str = "",
        patronymic: str = "",
        max_user_id: int | str = "",
        roles: str = "",
        chat_link: str = "",
        curator_chat_links: str = "",
        cloud_folder: str = "",
        custom_variables: dict[str, object] | None = None,
        max_display_name: str = "",
        enable_max_profile_link: bool = False,
        group_curator_context: list[dict[str, object]] | None = None,
        author_max_user_id: int | str = "",
        author_max_display_name: str = "",
    ) -> _PlaceholderValues:
        """Значения подстановок одного получателя.

        Набор собирается отдельно от подстановки: в одно сообщение подставляются
        и текст, и подписи кнопок, и адреса кнопок-ссылок, и текст автоответа —
        все они обязаны увидеть одни и те же значения.
        """
        max_user_id_str = str(max_user_id) if max_user_id else ""
        max_profile_link = TemplateEngine.max_profile_anchor(
            max_user_id_str, max_display_name, enabled=enable_max_profile_link
        )
        # `{my_max_profile}` — тот же якорь, но на автора рассылки: получатель
        # видит, к кому идти с вопросом. Правила те же, что у профиля получателя:
        # ссылка только в MAX и только если у автора есть и ID, и подпись.
        my_max_profile = TemplateEngine.max_profile_anchor(
            str(author_max_user_id or ""),
            author_max_display_name,
            enabled=enable_max_profile_link,
        )
        name = " ".join(part for part in (first_name, patronymic) if part)
        short_name = TemplateEngine._build_short_name(surname, first_name, patronymic)
        curator_placeholders = TemplateEngine.resolve_group_curator_placeholders(
            group_curator_context,
            enable_max_profile_link=enable_max_profile_link,
        )
        group_students = TemplateEngine.resolve_group_students_placeholder(
            group_curator_context,
            custom_variables=custom_variables,
            enable_max_profile_link=enable_max_profile_link,
        )
        variables: _PlaceholderValues = _PlaceholderValues(
            {
                str(key): "" if value is None else str(value)
                for key, value in (custom_variables or {}).items()
            }
        )
        # Системные данные профиля всегда приоритетнее импортированных столбцов.
        variables.update(
            {
                "full_name": full_name or "",
                "name": name or "",
                "surname": surname or "",
                "first_name": first_name or "",
                "patronymic": patronymic or "",
                "short_name": short_name or "",
                "max_user_id": max_user_id_str or "",
                "max_profile_link": max_profile_link,
                "my_max_profile": my_max_profile,
                "roles": roles or "",
                "chat_link": chat_link or "",
                "curator_chat_links": curator_chat_links or "",
                "cloud_folder": cloud_folder or "",
                **curator_placeholders,
                "group_students": group_students,
            }
        )
        return variables

    @staticmethod
    def placeholders(text: str) -> list[str]:
        """Имена плейсхолдеров шаблона — в порядке появления, без повторов.

        Нужны, чтобы объяснить пустое сообщение: если после подстановки не
        осталось ни символа, значит текст состоял из одних плейсхолдеров, и
        назвать их куда полезнее, чем сообщить «пусто». На нешаблонной строке
        (`{}` или незакрытая скобка) `Formatter.parse` падает так же, как
        `format_map` в `apply`, и ответ здесь тот же — считаем, что
        плейсхолдеров нет.
        """
        names: list[str] = []
        try:
            fields = [field for _, field, _, _ in Formatter().parse(text or "")]
        except ValueError:
            return names
        for field in fields:
            if not field:
                continue
            name = field.split(".")[0].split("[")[0].strip()
            if name and name not in names:
                names.append(name)
        return names

    @staticmethod
    def apply(text: str, variables: _PlaceholderValues) -> str:
        """Подставляет значения в строку, не роняя отправку на кривом шаблоне.

        Неизвестная переменная заменяется пустой строкой (`__missing__`), а вот
        незакрытая скобка или `{}` — это уже не шаблон, а обычный текст с фигурными
        скобками: `format_map` на нём падает. Такую строку отправляем как есть —
        иначе один символ в подписи кнопки останавливал бы всю рассылку.
        """
        text = text or ""
        try:
            return text.format_map(variables)
        except (ValueError, IndexError, KeyError, TypeError):
            logger.warning("template left as-is, it is not a valid format string")
            return text

    @staticmethod
    def apply_html(text: str, variables: _PlaceholderValues) -> str:
        """Подставляет значения в HTML, экранируя недоверенные данные."""
        return TemplateEngine.apply(messenger_content(text), _HtmlPlaceholderValues(variables))

    @staticmethod
    def render(
        text: str,
        full_name: str = "",
        surname: str = "",
        first_name: str = "",
        patronymic: str = "",
        max_user_id: int | str = "",
        roles: str = "",
        chat_link: str = "",
        curator_chat_links: str = "",
        cloud_folder: str = "",
        custom_variables: dict[str, object] | None = None,
        max_display_name: str = "",
        enable_max_profile_link: bool = False,
        group_curator_context: list[dict[str, object]] | None = None,
        author_max_user_id: int | str = "",
        author_max_display_name: str = "",
    ) -> str:
        return TemplateEngine.apply(
            text,
            TemplateEngine.variables(
                full_name=full_name,
                surname=surname,
                first_name=first_name,
                patronymic=patronymic,
                max_user_id=max_user_id,
                roles=roles,
                chat_link=chat_link,
                curator_chat_links=curator_chat_links,
                cloud_folder=cloud_folder,
                custom_variables=custom_variables,
                max_display_name=max_display_name,
                enable_max_profile_link=enable_max_profile_link,
                group_curator_context=group_curator_context,
                author_max_user_id=author_max_user_id,
                author_max_display_name=author_max_display_name,
            ),
        )

    @staticmethod
    def _build_short_name(surname: str, first_name: str, patronymic: str) -> str:
        initials = "".join(f"{part[0]}." for part in (first_name, patronymic) if part)
        return " ".join(part for part in (surname, initials) if part)

    @staticmethod
    def resolve_roles(role_names: list[str]) -> str:
        return ", ".join(role_names)

    @staticmethod
    def resolve_curator_chat_links(links: list[dict[str, object]] | None) -> str:
        """Собирает `{curator_chat_links}` из списка курируемых групп.

        Каждая группа — отдельная строка «Название — ссылка»: одной строкой
        несколько адресов мессенджер не разберёт в кликабельные ссылки. Группы без
        ссылки users-service не присылает; пустой список даёт пустую строку.
        """
        rows = []
        for item in links or []:
            link = str((item or {}).get("link") or "").strip()
            if not link:
                continue
            title = str((item or {}).get("title") or "").strip()
            rows.append(f"{title} — {link}" if title else link)
        return "\n".join(rows)

    @staticmethod
    def max_profile_anchor(
        user_id: int | str | None, display_name: str, *, enabled: bool = True
    ) -> str:
        value = str(user_id or "")
        label = str(display_name or "").strip()
        if (
            not enabled
            or not value.isascii()
            or not value.isdecimal()
            or not 0 < int(value) <= _MAX_INT64
            or not label
        ):
            return ""
        return f'<a href="max://user/{value}">{html.escape(label, quote=True)}</a>'

    @staticmethod
    def _contact_values(person: dict[str, object], contact_type: str) -> list[str]:
        contacts = person.get("contacts")
        if not isinstance(contacts, dict):
            return []
        values = contacts.get(contact_type) or []
        if not isinstance(values, list):
            return []
        return [
            html.escape(str(value).strip(), quote=True)
            for value in values
            if str(value).strip()
        ]

    @staticmethod
    def resolve_group_curator_placeholders(
        contexts: list[dict[str, object]] | None,
        *,
        enable_max_profile_link: bool = False,
    ) -> dict[str, str]:
        """Формирует групповые плейсхолдеры без дублей профилей."""
        teachers: dict[str, dict[str, object]] = {}
        students: dict[str, dict[str, object]] = {}
        for context in contexts or []:
            if not isinstance(context, dict):
                continue
            for source_key, target in (
                ("teacher_curators", teachers),
                ("student_curators", students),
            ):
                people = context.get(source_key) or []
                if not isinstance(people, list):
                    continue
                for person in people:
                    if not isinstance(person, dict):
                        continue
                    profile_id = str(person.get("profile_id") or "")
                    fallback = str(person.get("full_name") or "").strip().casefold()
                    key = profile_id or fallback
                    if key:
                        target.setdefault(key, person)

        def ordered(items: dict[str, dict[str, object]]) -> list[dict[str, object]]:
            return sorted(
                items.values(),
                key=lambda person: (
                    str(person.get("full_name") or "").casefold(),
                    int(person.get("profile_id") or 0),
                ),
            )

        teacher_rows: list[str] = []
        for person in ordered(teachers):
            parts = [html.escape(str(person.get("full_name") or "").strip(), quote=True)]
            anchor = TemplateEngine.max_profile_anchor(
                person.get("max_user_id"),
                str(person.get("max_display_name") or ""),
                enabled=enable_max_profile_link,
            )
            if anchor:
                parts.append(anchor)
            emails = TemplateEngine._contact_values(person, "email")
            row = " ".join(part for part in parts if part)
            if emails:
                row += f" ({', '.join(emails)})"
            if row:
                teacher_rows.append(row)

        student_rows: list[str] = []
        for person in ordered(students):
            parts = [html.escape(str(person.get("full_name") or "").strip(), quote=True)]
            anchor = TemplateEngine.max_profile_anchor(
                person.get("max_user_id"),
                str(person.get("max_display_name") or ""),
                enabled=enable_max_profile_link,
            )
            if anchor:
                parts.append(anchor)
            social_links = [
                *TemplateEngine._contact_values(person, "vk"),
                *TemplateEngine._contact_values(person, "telegram"),
            ]
            row = " ".join(part for part in parts if part)
            if social_links:
                row += f" ({' '.join(social_links)})"
            if row:
                student_rows.append(row)

        return {
            "teacher_curators": "\n".join(teacher_rows),
            "student_curators": "\n".join(student_rows),
        }

    @staticmethod
    def normalize_group_title(value: object) -> str:
        """Приводит название учебной группы к виду, пригодному для сравнения.

        Сравнивать «как есть» нельзя: столбец Excel и справочник расходятся в
        регистре, «ё», неразрывном пробеле и двойных пробелах. Раньше такое
        расхождение молча выбрасывало все группы из фильтра, и `{group_students}`
        превращался в пустую строку — то есть в пустое сообщение.
        """
        text = str(value or "").replace("\u00a0", " ").strip()
        return " ".join(text.casefold().replace("ё", "е").split())

    @staticmethod
    def _group_filter(custom_variables: dict[str, object] | None) -> str:
        allowed = {"группа", "group", "group_title", "study_group"}
        for key, value in (custom_variables or {}).items():
            if str(key).strip().casefold() not in allowed:
                continue
            title = str(value or "").strip()
            if title:
                return title
        return ""

    @staticmethod
    def _student_sort_key(person: dict[str, object]) -> tuple[str, str, str, int]:
        def normalized(key: str) -> str:
            return str(person.get(key) or "").strip().casefold().replace("ё", "е")

        surname = normalized("surname")
        first_name = normalized("first_name")
        patronymic = normalized("patronymic")
        if not any((surname, first_name, patronymic)):
            surname = normalized("full_name")
        return surname, first_name, patronymic, int(person.get("profile_id") or 0)

    @staticmethod
    def resolve_group_students_placeholder(
        contexts: list[dict[str, object]] | None,
        *,
        custom_variables: dict[str, object] | None = None,
        enable_max_profile_link: bool = False,
    ) -> str:
        """Формирует алфавитные списки студентов связанных учебных групп."""
        group_filter = TemplateEngine._group_filter(custom_variables)
        normalized_filter = TemplateEngine.normalize_group_title(group_filter)
        groups: dict[str, dict[str, object]] = {}
        for context in contexts or []:
            if not isinstance(context, dict):
                continue
            title = str(context.get("group_title") or "").strip()
            normalized_title = TemplateEngine.normalize_group_title(title)
            if group_filter and normalized_title != normalized_filter:
                continue
            group_id = str(context.get("group_id") or "")
            key = group_id or normalized_title
            if key:
                groups.setdefault(key, context)

        # Явно указанная неизвестная группа не должна снимать фильтр и показывать
        # состав другой связанной группы.
        if group_filter and not groups:
            return ""

        ordered_groups = sorted(
            groups.values(),
            key=lambda context: (
                str(context.get("group_title") or "")
                .strip()
                .casefold()
                .replace("ё", "е"),
                int(context.get("group_id") or 0),
            ),
        )
        blocks: list[str] = []
        for context in ordered_groups:
            # users-service помечает состав, который автору не положен по правам.
            # Отдать его как пустой список значило бы написать в беседу «нет
            # активных студентов» — неправду вместо отказа.
            if context.get("students_restricted"):
                continue
            title = html.escape(
                str(context.get("group_title") or "").strip(), quote=True
            )
            header = f"Группа {title}:" if title else "Группа:"
            people = context.get("students") or []
            students = (
                sorted(
                    (person for person in people if isinstance(person, dict)),
                    key=TemplateEngine._student_sort_key,
                )
                if isinstance(people, list)
                else []
            )
            rows: list[str] = []
            for number, person in enumerate(students, start=1):
                full_name = html.escape(
                    str(person.get("full_name") or "").strip(), quote=True
                )
                max_user_id = person.get("max_user_id")
                if max_user_id is None:
                    status = "не зарегистрирован в MAX"
                else:
                    max_name = str(person.get("max_display_name") or "").strip()
                    if not max_name:
                        max_name = (
                            " ".join(
                                str(person.get(key) or "").strip()
                                for key in ("surname", "first_name")
                                if str(person.get(key) or "").strip()
                            )
                            or str(person.get("full_name") or "").strip()
                        )
                    anchor = TemplateEngine.max_profile_anchor(
                        max_user_id, max_name, enabled=enable_max_profile_link
                    )
                    status = anchor or (
                        "зарегистрирован в MAX — " + html.escape(max_name, quote=True)
                    )
                rows.append(f"{number}. {full_name} — {status}")
            blocks.append("\n".join([header, *(rows or ["Нет активных студентов"])]))
        return "\n\n".join(blocks)
