"""Распознавание документов: разбор ответа модели и подготовка сканов.

Модель отвечает не так, как просили, чаще, чем хотелось бы: обёртка ```json,
пояснения вокруг, «№» в номере, дата словами. Всё это не должно доходить до
окна подтверждения мусором.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date

import httpx
import pymupdf
import pytest

from src.services.ai_client import AiClient, AiRecognitionError, extract_json
from src.services.document_recognition import (
    RecognitionInputError,
    normalize_date,
    normalize_number,
    prepare_document,
    recognize_memo,
    recognize_participants,
    recognize_requisites,
)
from tests.test_documents import make_pdf


class TestExtractJson:
    def test_plain(self):
        assert extract_json('{"number": "12"}') == {"number": "12"}

    def test_fenced(self):
        assert extract_json('```json\n{"number": "12"}\n```') == {"number": "12"}

    def test_with_chatter_around(self):
        text = 'Вот результат:\n{"number": "12", "date": "01.02.2026"}\nНадеюсь, помог.'
        assert extract_json(text)["date"] == "01.02.2026"

    def test_garbage_is_an_error(self):
        with pytest.raises(AiRecognitionError):
            extract_json("не знаю")
        with pytest.raises(AiRecognitionError):
            extract_json("")


class TestNormalization:
    @pytest.mark.parametrize(
        "value, expected",
        [
            ("12.10.2026", date(2026, 10, 12)),
            ("2026-10-12", date(2026, 10, 12)),
            ("12/10/26", date(2026, 10, 12)),
            ("«12» октября 2026 г.", date(2026, 10, 12)),
            ("3 мая 2027", date(2027, 5, 3)),
            ("5 марта 2027 года", date(2027, 3, 5)),
            ("31.02.2026", None),
            ("", None),
            (None, None),
        ],
    )
    def test_dates(self, value, expected):
        assert normalize_date(value) == expected

    @pytest.mark.parametrize(
        "value, expected",
        [
            ("№ 1234-р", "1234-р"),
            ("N 01-12/45", "01-12/45"),
            ("  567  ", "567"),
            ("№1023/о", "1023/о"),
            (None, ""),
        ],
    )
    def test_numbers(self, value, expected):
        assert normalize_number(value) == expected


class TestPreparation:
    def test_the_header_crop_is_one_page_with_text(self):
        pdf = pymupdf.open()
        for _ in range(3):
            page = pdf.new_page()
            page.insert_text((72, 72), "12.10.2026 N 1234")
            page.insert_text((72, 700), "Signature")
        content = pdf.tobytes()
        pdf.close()

        prepared = prepare_document(
            content, "rasp.pdf", "application/pdf", max_pages=6, dpi=72, crop_top=0.45
        )
        assert len(prepared.images) == 1
        assert prepared.images[0].startswith(b"\x89PNG")
        assert "12.10.2026 N 1234" in prepared.text
        # Низ страницы обрезан — подпись в кадр не попала.
        assert "Signature" not in prepared.text

    def test_pages_are_limited(self):
        pdf = pymupdf.open()
        for _ in range(5):
            pdf.new_page()
        content = pdf.tobytes()
        pdf.close()
        prepared = prepare_document(content, "sz.pdf", "", max_pages=2, dpi=50)
        assert len(prepared.images) == 2

    def test_an_image_is_accepted_as_is(self):
        pdf = pymupdf.open(stream=make_pdf(), filetype="pdf")
        png = pdf[0].get_pixmap(dpi=50).tobytes("png")
        pdf.close()
        prepared = prepare_document(png, "scan.png", "image/png", max_pages=1, dpi=50)
        assert len(prepared.images) == 1
        assert prepared.text == ""

    def test_a_broken_file_is_an_input_error(self):
        with pytest.raises(RecognitionInputError):
            prepare_document(b"not a pdf", "x.pdf", "application/pdf", max_pages=1, dpi=50)


def _agent(answer: str, seen: list[dict]) -> AiClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content),
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    return AiClient(
        "https://agent.timeweb.cloud/api/v1/cloud-ai/agents/abc/v1/",
        "secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


class TestAgentCalls:
    def test_requisites_request_and_answer(self):
        seen: list[dict] = []
        agent = _agent('```json\n{"number": "№ 77-р", "date": "1 сентября 2026 г."}\n```', seen)
        result = asyncio.run(
            recognize_requisites(
                agent, make_pdf(), filename="r.pdf", content_type="application/pdf", dpi=72
            )
        )
        assert result["number"] == "77-р"
        assert result["date"] == "2026-09-01"
        assert result["title"] == ""  # an absent heading must never be invented

        call = seen[0]
        assert call["url"].endswith("/agents/abc/v1/chat/completions")
        assert call["auth"] == "Bearer secret"
        parts = call["body"]["messages"][1]["content"]
        assert parts[0]["type"] == "text"
        assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")

    def test_order_title_is_read_in_the_same_request_as_number_and_date(self):
        seen = []
        title = "Об участии студентов в экскурсии в НИИСИ РАН"
        answer = json.dumps({"number": "77-р", "date": "23.10.2026", "title": title}, ensure_ascii=False)
        result = asyncio.run(recognize_requisites(_agent(answer, seen), make_pdf(),
            filename="r.pdf", content_type="application/pdf", dpi=72))
        assert result["title"] == title and len(seen) == 1

    def test_participants_are_cleaned_and_renumbered(self):
        seen: list[dict] = []
        answer = json.dumps(
            {
                "participants": [
                    {"n": 3, "full_name": "  Иванов   Иван ", "group": "икбо-01-24"},
                    {"n": 4, "full_name": "", "group": "ИКБО-02-24"},
                    {"n": 9, "full_name": "Петрова Анна", "group": None},
                ]
            },
            ensure_ascii=False,
        )
        rows = asyncio.run(
            recognize_participants(
                _agent(answer, seen),
                make_pdf(),
                filename="sz.pdf",
                content_type="application/pdf",
                dpi=72,
                max_pages=3,
            )
        )
        assert rows == [
            {"row_number": 1, "full_name": "Иванов Иван", "group_title": "ИКБО-01-24"},
            {"row_number": 2, "full_name": "Петрова Анна", "group_title": ""},
        ]

    def test_a_memo_with_a_text_layer_is_sent_as_text_only(self):
        # Записка, сохранённая из Word, читается по тексту: точнее и быстрее
        # картинок (на живом примере — 1 с против 66).
        pdf = pymupdf.open()
        for page_no in range(2):
            page = pdf.new_page()
            for line in range(20):
                page.insert_text((72, 72 + line * 14), f"{page_no * 20 + line + 1}. Student Name Surname  TSHBO-01-25")
        content = pdf.tobytes()
        pdf.close()

        seen: list[dict] = []
        answer = json.dumps({"participants": [{"n": 1, "full_name": "Student Name", "group": "TSHBO-01-25"}]})
        asyncio.run(
            recognize_participants(
                _agent(answer, seen), content, filename="sz.pdf",
                content_type="application/pdf", dpi=72, max_pages=6,
            )
        )
        parts = seen[0]["body"]["messages"][1]["content"]
        assert [part["type"] for part in parts] == ["text"]
        assert "TSHBO-01-25" in parts[0]["text"]
        assert seen[0]["body"]["model"] == "dashscope/qwen3.8-flash"

    def test_a_timeout_says_so(self):
        def handler(request):
            raise httpx.ReadTimeout("", request=request)

        agent = AiClient(
            "https://agent.example/v1",
            "t",
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with pytest.raises(AiRecognitionError, match="не успела ответить"):
            asyncio.run(agent.ask_json(system="s", text="t"))

    def test_the_memo_held_date_is_read(self):
        seen: list[dict] = []
        answer = json.dumps(
            {"held_on": "3 сентября 2026 года", "participants": [{"n": 1, "full_name": "Иванов Иван", "group": "икбо-01-24"}]},
            ensure_ascii=False,
        )
        memo = asyncio.run(
            recognize_memo(
                _agent(answer, seen), make_pdf(), filename="sz.pdf",
                content_type="application/pdf", dpi=72, max_pages=3,
            )
        )
        assert memo["held_on"] == "2026-09-03"
        assert memo["participants"][0]["group_title"] == "ИКБО-01-24"

    def test_an_http_error_is_a_recognition_error(self):
        def handler(request):
            return httpx.Response(402, text="token package exhausted")

        agent = AiClient(
            "https://agent.example/v1",
            "t",
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with pytest.raises(AiRecognitionError, match="402"):
            asyncio.run(agent.ask_json(system="s", text="t"))
