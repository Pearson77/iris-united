"""Заявка на публикацию новости на сайте МИРЭА.

Сотрудник кафедры (или студент) присылает заголовок, текст и фотографии —
например, о прошедшем мероприятии. Дирекция или администрация сайта публикует
новость и закрывает заявку ссылкой на неё.
"""

from __future__ import annotations

from src.request_types.base import AttachmentRules, Field, RequestType

NEWS = RequestType(
    code="news",
    title="Публикация новости",
    description=(
        "Новость на сайте МИРЭА — например, о проведённом мероприятии. "
        "Укажите заголовок и текст, приложите фотографии."
    ),
    title_label="Заголовок новости",
    title_max_length=300,
    fields=(
        Field(
            code="text",
            title="Текст новости",
            kind="textarea",
            required=True,
            max_length=20000,
        ),
    ),
    attachments=AttachmentRules(
        title="Фотографии",
        # HEIC с айфонов браузеры не показывают, поэтому его не берём: пусть
        # человек увидит отказ сразу, а не пустое превью у рассматривающего.
        content_types=("image/jpeg", "image/png", "image/webp"),
        required=False,
    ),
    result_label="Ссылка на опубликованную новость",
)
