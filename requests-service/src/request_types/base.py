"""Вид заявки: что в ней заполняют, что прикладывают и чем на неё отвечают.

Общий механизм (номер, статусы, история, уведомления) один на все виды, а
различаются виды полями и правилами вложений. Новый вид — новый модуль рядом
и строка в `registry.py`; маршруты и модель при этом не меняются.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class RequestValidationError(ValueError):
    """Заявка заполнена не так, как требует её вид. Текст показывается человеку."""


@dataclass(frozen=True, slots=True)
class Field:
    """Поле формы. Описание уходит во фронтенд как есть."""

    code: str
    title: str
    # text | textarea | number | prize. `prize` — выбор из каталога призов
    # «Инициативного студента»: значение — id приза, варианты фронтенд берёт по
    # `options_url`, а в карточке вместо id показывается `display_key` из payload.
    kind: str = "text"
    required: bool = True
    max_length: int = 0
    hint: str = ""
    min_value: int | None = None
    max_value: int | None = None
    options_url: str = ""
    options: tuple[tuple[str, str], ...] = ()
    display_key: str = ""

    def payload(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "title": self.title,
            "kind": self.kind,
            "required": self.required,
            "max_length": self.max_length,
            "hint": self.hint,
        }
        if self.options:
            data["options"] = [{"value": k, "label": v} for k, v in self.options]
        if self.min_value is not None:
            data["min_value"] = self.min_value
        if self.max_value is not None:
            data["max_value"] = self.max_value
        if self.options_url:
            data["options_url"] = self.options_url
        return data

    def clean(self, raw: Any) -> Any:
        value = str(raw if raw is not None else "").strip()
        if self.required and not value:
            raise RequestValidationError(f"Заполните поле «{self.title}»")
        if self.options and value not in dict(self.options):
            raise RequestValidationError(f"Неверное значение поля «{self.title}»")
        if self.kind in {"number", "prize"}:
            if not value:
                return None
            try:
                number = int(value)
            except ValueError:
                raise RequestValidationError(f"«{self.title}» — целое число")
            low = 1 if self.kind == "prize" else self.min_value
            if low is not None and number < low:
                raise RequestValidationError(f"«{self.title}» — не меньше {low}")
            if self.max_value is not None and number > self.max_value:
                raise RequestValidationError(f"«{self.title}» — не больше {self.max_value}")
            return number
        if self.max_length and len(value) > self.max_length:
            raise RequestValidationError(f"«{self.title}» длиннее {self.max_length} символов")
        return value


@dataclass(frozen=True, slots=True)
class AttachmentRules:
    title: str = "Файлы"
    # Пусто — вложения у вида не предусмотрены.
    content_types: tuple[str, ...] = ()
    required: bool = False

    @property
    def allowed(self) -> bool:
        return bool(self.content_types)


@dataclass(frozen=True, slots=True)
class RequestType:
    code: str
    title: str
    description: str
    # Подпись к заголовку заявки: у новости это заголовок новости.
    title_label: str = "Заголовок"
    title_max_length: int = 300
    # Поля сверх заголовка; их значения лежат в `Request.payload`.
    fields: tuple[Field, ...] = ()
    attachments: AttachmentRules = field(default_factory=AttachmentRules)
    # Чем отвечают на заявку при выполнении: подпись к `result_url`. Пусто —
    # ссылки у вида нет.
    result_label: str = "Ссылка на результат"
    # Заголовок собирает сервис (из выбранного приза), человек его не вводит.
    auto_title: bool = False
    # Поля, которые заполняет сервис: в форме их нет, в карточке — есть.
    computed_fields: tuple[Field, ...] = ()
    # Заявка тратит баллы «Инициативного студента»: при подаче они резервируются,
    # при «Выполнено» списываются, при отмене возвращаются (proactive-students).
    reserves_points: bool = False
    # Право, без которого вид не подать (пусто — хватает `requests.create.own`).
    create_permission: str = ""
    # Права, дающие рассматривать заявки этого вида — сверх `requests.manage.global`.
    manage_permissions: frozenset[str] = frozenset()
    # Что добавить к уведомлению автору при «Выполнено» и при отмене.
    done_note: str = ""
    cancelled_note: str = ""

    def clean(self, title: str, values: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Проверяет и нормализует заголовок и поля вида."""
        title = (title or "").strip()
        if not title and not self.auto_title:
            raise RequestValidationError(f"Заполните поле «{self.title_label}»")
        if len(title) > self.title_max_length:
            raise RequestValidationError(
                f"«{self.title_label}» длиннее {self.title_max_length} символов"
            )
        payload: dict[str, Any] = {}
        for item in self.fields:
            payload[item.code] = item.clean(values.get(item.code))
        return title, payload

    def accepts(self, content_type: str) -> bool:
        return (content_type or "").split(";")[0].strip().lower() in self.attachments.content_types

    def describe(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "title": self.title,
            "description": self.description,
            "title_label": self.title_label,
            "title_max_length": self.title_max_length,
            "auto_title": self.auto_title,
            "reserves_points": self.reserves_points,
            "fields": [item.payload() for item in self.fields],
            "attachments": {
                "allowed": self.attachments.allowed,
                "title": self.attachments.title,
                "content_types": list(self.attachments.content_types),
                "required": self.attachments.required,
            },
            "result_label": self.result_label,
        }
