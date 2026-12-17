"""Разбор вложений входящего сообщения.

В ленте вместо имени файла показывался его тип («Файл», «Изображение»): имя
искали только внутри `payload`, а MAX кладёт его рядом с `payload`, на уровне
самого вложения. Здесь проверяется, что настоящее имя достаётся отовсюду, где
мессенджер может его положить, и что подделывать его нечем, когда его нет.
"""

from src.api.routers.internal import _inbound_attachments


def _message(attachments: list) -> dict:
    return {"body": {"attachments": attachments}}


def test_filename_is_taken_from_the_attachment_itself():
    message = _message(
        [
            {
                "type": "file",
                "filename": "заявление.pdf",
                "size": 12345,
                "payload": {"url": "https://files.example/abc", "token": "t"},
            }
        ]
    )

    assert _inbound_attachments(message) == [
        {
            "type": "file",
            "filename": "заявление.pdf",
            "size": 12345,
            "url": "https://files.example/abc",
            "external": True,
        }
    ]


def test_filename_inside_payload_still_works():
    message = _message([{"type": "file", "payload": {"name": "report.xlsx"}}])

    assert _inbound_attachments(message)[0]["filename"] == "report.xlsx"


def test_name_falls_back_to_the_url_when_fields_are_empty():
    message = _message(
        [{"type": "file", "payload": {"url": "https://cdn.example/d/%D0%B0%D0%BA%D1%82.docx?x=1"}}]
    )

    assert _inbound_attachments(message)[0]["filename"] == "акт.docx"


def test_nameless_image_stays_without_a_name():
    # У фото MAX ссылка не содержит имени файла — выдумывать «i» нельзя, подписью
    # в ленте станет тип вложения.
    message = _message([{"type": "image", "payload": {"url": "https://i.oneme.ru/i?r=abc"}}])

    item = _inbound_attachments(message)[0]
    assert item["filename"] == ""
    assert item["type"] == "image"


def test_message_without_attachments_gives_empty_list():
    assert _inbound_attachments({"body": {"text": "привет"}}) == []
    assert _inbound_attachments({}) == []
