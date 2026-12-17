"""Адресат выбирается студентом, кафедра определяется по учебной группе."""
from src.request_types.base import Field, RequestType

RECIPIENTS = {
    "department": "Заведующий кафедрой и его заместитель",
    "office": "Учебный отдел",
    "directorate": "Дирекция",
}
REVIEWERS = {
    "department": {"department_head", "deputy_department_head", "academic_department_head", "academic_acting_department_head"},
    "office": {"academic_office", "academic_office_head"},
    "directorate": {"director", "deputy_director"},
}

APPEAL = RequestType(
    code="appeal",
    title="Обращение студента",
    description="Выберите адресата. Ответ появится в карточке обращения.",
    title_label="Тема обращения",
    fields=(
        Field(code="recipient", title="Кому", kind="select", display_key="recipient_title",
              options=tuple(RECIPIENTS.items())),
        Field(code="text", title="Текст обращения", kind="textarea", max_length=20000),
    ),
    result_label="",
)
