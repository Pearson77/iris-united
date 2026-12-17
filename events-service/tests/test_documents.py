"""Документы мероприятия: загрузка, распознавание и вычисляемое закрытие.

Ключевое здесь — что статус собирается сам, нейросеть только подсказывает
(реквизиты попадают в карточку после подтверждения человеком), а недоступное
хранилище или агент не оставляют после себя записей, за которыми ничего нет.
"""

from __future__ import annotations

import pymupdf

from tests.conftest import DIRECTOR, HEAD, OFFICE
from tests.test_events_api import make_event


def make_pdf(text: str = "РАСПОРЯЖЕНИЕ от 12.10.2026 № 1234-р") -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    content = document.tobytes()
    document.close()
    return content


PDF = make_pdf()
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def hold(client, event_id, held_on="2026-09-18"):
    return client.post(
        f"/events/{event_id}/hold", json={"held_on": held_on}, headers=HEAD
    )


def upload(
    client,
    event_id,
    kind,
    *,
    name="doc.pdf",
    headers=HEAD,
    content=None,
    content_type="application/pdf",
    order_type=None,
):
    """Загрузка документа. Распорядительный документ по умолчанию — приказ."""
    data = {"kind": kind}
    if order_type is None and kind == "order":
        order_type = "decree"
    if order_type:
        data["order_type"] = order_type
    return client.post(
        f"/events/{event_id}/documents",
        files={"file": (name, PDF if content is None else content, content_type)},
        data=data,
        headers=headers,
    )


def upload_draft(client, event_id, *, headers=HEAD):
    return upload(
        client,
        event_id,
        "order_draft",
        name="Проект распоряжения.docx",
        content=b"PK\x03\x04 docx",
        content_type=DOCX_TYPE,
        headers=headers,
    )


def confirm_order(client, event_id, document_id, *, number="1234-р", on="2026-10-12", headers=HEAD, **extra):
    return client.put(
        f"/events/{event_id}/documents/{document_id}/requisites",
        json={"doc_number": number, "doc_date": on, **extra},
        headers=headers,
    )


def add_order(client, event_id, *, headers=HEAD):
    """Приказ с подтверждёнными реквизитами."""
    document_id = upload(client, event_id, "order", headers=headers).json()["document_id"]
    return confirm_order(client, event_id, document_id, headers=headers).json()


def add_memo(client, ai, event_id, rows, *, headers=HEAD):
    """Служебная записка: нейросеть читает таблицу, человек подтверждает как есть."""
    ai.participants = [
        {"n": index, "full_name": name, "group": group}
        for index, (name, group) in enumerate(rows, start=1)
    ]
    result = upload(client, event_id, "memo", name="sz.pdf", headers=headers).json()
    recognized = result["recognition"]["participants"]
    return client.post(
        f"/events/{event_id}/documents/{result['document_id']}/participants",
        json={
            "rows": [
                {
                    "full_name": row["full_name"],
                    "group_title": row["group_title"],
                    "profile_id": row["profile_id"],
                    "study_group_id": row["study_group_id"],
                    "match_status": row["match_status"],
                }
                for row in recognized
            ]
        },
        headers=headers,
    )


def held_event(client):
    event_id = make_event(client).json()["id"]
    hold(client, event_id)
    return event_id


def seed_students(users):
    users.add_student(1001, "Иванов Иван Иванович", "ИКБО-01-24", group_id=100)
    users.add_student(1002, "Петрова Анна Сергеевна", "ИКБО-04-24", group_id=101)


ROWS = [
    ("Иванов Иван Иванович", "ИКБО-01-24"),
    ("Петрова Анна Сергеевна", "ИКБО-04-24"),
]


class TestUpload:
    def test_a_document_lands_in_the_event_folder_in_s3(self, client, files):
        event_id = held_event(client)
        payload = upload(client, event_id, "other", name="foto.pdf").json()["event"]
        document = payload["documents"][0]
        assert document["kind"] == "other"
        assert document["file_name"] == "foto.pdf"
        # Облако выключено: ни папки в нём, ни внешней ссылки, а файл открывается
        # через сам сервис.
        assert files.folders == []
        assert document["cloud_url"] == ""
        assert document["url"] == (
            f"/api/events/events/{event_id}/documents/{document['id']}/content"
        )
        stored = list(files.files.values())[0]
        assert stored["folder"].endswith('2609 Круглый стол Погружение в науку')

    def test_the_document_is_downloaded_through_the_service(self, client, monkeypatch):
        monkeypatch.setenv("EVENTS_CLOUD_DOCUMENTS_ENABLED", "false")
        event_id = held_event(client)
        document_id = upload(client, event_id, "order", name="Распоряжение.pdf").json()["document_id"]
        response = client.get(
            f"/events/{event_id}/documents/{document_id}/content", headers=OFFICE
        )
        assert response.status_code == 200
        assert response.content == PDF
        assert response.headers["content-disposition"].startswith("attachment;")
        assert "UTF-8''" in response.headers["content-disposition"]

    def test_a_foreign_document_is_not_downloadable(self, client):
        from tests.conftest import OTHER_HEAD

        event_id = held_event(client)
        document_id = upload(client, event_id, "order").json()["document_id"]
        response = client.get(
            f"/events/{event_id}/documents/{document_id}/content", headers=OTHER_HEAD
        )
        assert response.status_code == 404

    def test_an_unknown_kind_is_refused(self, client):
        event_id = held_event(client)
        assert upload(client, event_id, "protocol").status_code == 422

    def test_an_empty_file_is_refused(self, client):
        event_id = held_event(client)
        assert upload(client, event_id, "order", content=b"").status_code == 422

    def test_a_reader_cannot_upload(self, client):
        event_id = held_event(client)
        assert upload(client, event_id, "order", headers=OFFICE).status_code == 403

    def test_a_silent_storage_leaves_no_phantom_document(self, client, files, ai):
        # Строка документа, за которой в хранилище ничего нет, хуже честной
        # ошибки: её потом не отличить от настоящей.
        event_id = held_event(client)
        files.fail = True
        response = upload(client, event_id, "order")
        assert response.status_code == 502
        assert "Не удалось сохранить файл" in response.json()["detail"]
        assert ai.calls == [], "нейросеть не спрашивают о файле, которого нет"

        files.fail = False
        payload = client.get(f"/events/{event_id}", headers=HEAD).json()
        assert payload["documents"] == []

    def test_the_folder_is_created_late_if_the_cloud_was_down_at_hold(
        self, client, files, monkeypatch
    ):
        monkeypatch.setenv("EVENTS_CLOUD_FOLDERS_ENABLED", "true")
        files.cloud = True
        files.fail = True
        event_id = make_event(client).json()["id"]
        hold(client, event_id)
        assert files.folders == []

        files.fail = False
        upload(client, event_id, "other")
        assert files.folders, "папка должна досоздаться при первой загрузке"


class TestFormats:
    def test_an_order_needs_its_type(self, client):
        event_id = held_event(client)
        response = client.post(
            f"/events/{event_id}/documents",
            files={"file": ("rasp.pdf", PDF, "application/pdf")},
            data={"kind": "order"},
            headers=HEAD,
        )
        assert response.status_code == 422
        assert "распоряжение это или приказ" in response.json()["detail"]

    def test_a_signed_order_must_be_a_scan(self, client):
        event_id = held_event(client)
        response = upload(
            client, event_id, "order", name="rasp.docx", content_type=DOCX_TYPE
        )
        assert response.status_code == 422

    def test_a_draft_must_be_a_word_file(self, client):
        event_id = held_event(client)
        assert upload(client, event_id, "order_draft", name="rasp.pdf").status_code == 422
        assert upload_draft(client, event_id).status_code == 201

    def test_a_memo_must_be_a_scan(self, client):
        event_id = held_event(client)
        response = upload(
            client, event_id, "memo", name="sz.xlsx", content_type="application/vnd.ms-excel"
        )
        assert response.status_code == 422


class TestOrderPipeline:
    """Этап 1: распоряжение через проект и подпись, приказ — сразу сканом."""

    def test_a_draft_does_not_count_and_waits_for_signature(self, client, ai):
        event_id = held_event(client)
        payload = upload_draft(client, event_id).json()
        event = payload["event"]
        assert payload["recognition"] is None
        assert ai.calls == [], "проект в Word нейросети не показывают"
        assert event["order_stage"] == "draft"
        assert event["documents"][0]["order_type"] == "directive"
        assert "order" in [m["kind"] for m in event["missing_artifacts"]]

    def test_the_signed_directive_is_recognized_and_confirmed(self, client, ai):
        event_id = held_event(client)
        upload_draft(client, event_id)
        result = upload(client, event_id, "order", order_type="directive", name="скан.pdf").json()

        # Нейросеть подсказала, но в карточку это ещё не попало.
        assert result["recognition"]["number"] == "1234-р"
        assert result["recognition"]["date"] == "2026-10-12"
        assert result["recognition"]["error"] == ""
        assert ai.calls[0]["images"] == 1
        event = result["event"]
        assert event["order_stage"] == "unconfirmed"
        order = next(d for d in event["documents"] if d["kind"] == "order")
        assert order["doc_number"] == ""
        assert order["requisites_confirmed"] is False
        assert order["recognition"]["number"] == "1234-р"
        assert "order" in [m["kind"] for m in event["missing_artifacts"]]

        # Человек поправил номер и сохранил.
        event = confirm_order(
            client, event_id, result["document_id"], number="1235-р", on="2026-10-13"
        ).json()
        order = next(d for d in event["documents"] if d["kind"] == "order")
        assert order["doc_number"] == "1235-р"
        assert order["doc_date"] == "2026-10-13"
        assert order["requisites_confirmed"] is True
        assert order["order_type_title"] == "Распоряжение"
        assert event["order_stage"] == "done"
        assert "order" not in [m["kind"] for m in event["missing_artifacts"]]

    def test_a_decree_goes_straight_to_recognition(self, client):
        event_id = held_event(client)
        result = upload(client, event_id, "order", order_type="decree").json()
        assert result["event"]["order_stage"] == "unconfirmed"
        event = confirm_order(client, event_id, result["document_id"]).json()
        assert event["order_stage"] == "done"
        assert event["documents"][0]["order_type_title"] == "Приказ"

    def test_the_type_can_be_corrected_on_confirmation(self, client):
        event_id = held_event(client)
        document_id = upload(client, event_id, "order", order_type="decree").json()["document_id"]
        event = confirm_order(client, event_id, document_id, order_type="directive").json()
        assert event["documents"][0]["order_type"] == "directive"

    def test_a_silent_agent_does_not_block_the_upload(self, client, ai):
        # Файл уже в хранилище — реквизиты человек введёт руками.
        ai.fail = True
        event_id = held_event(client)
        response = upload(client, event_id, "order")
        assert response.status_code == 201
        recognition = response.json()["recognition"]
        assert recognition["number"] == ""
        assert "Не удалось распознать" in recognition["error"]
        assert response.json()["event"]["documents"][0]["recognition_status"] == "failed"

        event = confirm_order(client, event_id, response.json()["document_id"]).json()
        assert event["order_stage"] == "done"

    def test_without_an_agent_the_dialog_opens_empty(self, client):
        from src.main import app

        app.state.ai_client = None
        event_id = held_event(client)
        recognition = upload(client, event_id, "order").json()["recognition"]
        assert recognition["number"] == ""
        assert "не настроено" in recognition["error"]

    def test_a_broken_scan_is_stored_but_not_recognized(self, client, ai):
        event_id = held_event(client)
        response = upload(client, event_id, "order", content=b"%PDF-1.4 broken")
        assert response.status_code == 201
        assert response.json()["recognition"]["error"]
        assert ai.calls == []

    def test_it_can_be_recognized_again_without_reuploading(self, client, ai, files):
        ai.fail = True
        event_id = held_event(client)
        document_id = upload(client, event_id, "order").json()["document_id"]
        ai.fail = False
        before = len(files.files)
        result = client.post(
            f"/events/{event_id}/documents/{document_id}/recognize", headers=HEAD
        ).json()
        assert result["recognition"]["number"] == "1234-р"
        assert len(files.files) == before

    def test_requisites_are_required(self, client):
        event_id = held_event(client)
        document_id = upload(client, event_id, "order").json()["document_id"]
        assert confirm_order(client, event_id, document_id, number=" ").status_code == 422
        response = client.put(
            f"/events/{event_id}/documents/{document_id}/requisites",
            json={"doc_number": "12"},
            headers=HEAD,
        )
        assert response.status_code == 422

    def test_requisites_are_refused_on_a_memo(self, client):
        event_id = held_event(client)
        document_id = upload(client, event_id, "memo").json()["document_id"]
        assert confirm_order(client, event_id, document_id).status_code == 422

    def test_a_reader_cannot_confirm(self, client):
        event_id = held_event(client)
        document_id = upload(client, event_id, "order").json()["document_id"]
        assert confirm_order(client, event_id, document_id, headers=OFFICE).status_code == 403

    def test_the_directorate_uploads_the_signed_scan_too(self, client):
        event_id = held_event(client)
        upload_draft(client, event_id)
        event = add_order(client, event_id, headers=DIRECTOR)
        assert event["order_stage"] == "done"

    def test_a_newer_unconfirmed_scan_reopens_the_stage(self, client):
        # Полнота считается по последней загрузке, а не по числу строк.
        event_id = held_event(client)
        add_order(client, event_id)
        event = upload(client, event_id, "order", name="v2.pdf").json()["event"]
        assert len([d for d in event["documents"] if d["kind"] == "order"]) == 2
        assert event["order_stage"] == "unconfirmed"


def confirm_memo_as_recognized(client, event_id, result, *, headers=HEAD):
    """Окно участников сохранено как есть — вместе с датой проведения из записки."""
    recognition = result["recognition"]
    return client.post(
        f"/events/{event_id}/documents/{result['document_id']}/participants",
        json={
            "rows": [
                {"full_name": row["full_name"], "group_title": row["group_title"]}
                for row in recognition["participants"]
            ],
            "held_on": recognition["held_on"],
        },
        headers=headers,
    )


class TestMemoHeldDate:
    """Записка приходит по факту: дата проведения из неё отмечает мероприятие."""

    def test_an_unheld_event_becomes_held_on_the_memo_date(self, client, users, ai, logs):
        seed_students(users)
        ai.participants = [{"n": 1, "full_name": "Иванов Иван Иванович", "group": "ИКБО-01-24"}]
        event_id = make_event(client).json()["id"]
        result = upload(client, event_id, "memo").json()
        assert result["recognition"]["held_on"] == "2026-09-03"
        # До подтверждения дата никуда не записана.
        assert result["event"]["held_on"] is None
        assert result["event"]["status"] == "planned"

        event = confirm_memo_as_recognized(client, event_id, result).json()
        assert event["held_on"] == "2026-09-03"
        assert event["status"] == "held"
        assert event["academic_year"] == "2026/2027"

    def test_an_already_held_date_is_not_overwritten(self, client, users, ai):
        seed_students(users)
        event_id = held_event(client)  # проведено 18.09.2026
        result = upload(client, event_id, "memo").json()
        event = confirm_memo_as_recognized(client, event_id, result).json()
        assert event["held_on"] == "2026-09-18"

    def test_without_a_date_the_event_stays_planned(self, client, users, ai):
        seed_students(users)
        ai.held_on = ""
        event_id = make_event(client).json()["id"]
        result = upload(client, event_id, "memo").json()
        assert result["recognition"]["held_on"] is None
        event = confirm_memo_as_recognized(client, event_id, result).json()
        assert event["held_on"] is None
        assert event["status"] == "planned"

    def test_a_cancelled_event_is_not_revived_by_a_memo(self, client, users, ai):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        client.post(f"/events/{event_id}/cancel", json={"reason": "перенос"}, headers=HEAD)
        result = upload(client, event_id, "memo").json()
        event = confirm_memo_as_recognized(client, event_id, result).json()
        assert event["status"] == "cancelled"
        assert event["held_on"] is None


class TestMemoParticipants:
    """Этап 2: участники из служебной записки."""

    def test_the_table_is_recognized_and_matched_but_not_saved_yet(self, client, users, ai):
        seed_students(users)
        users.ambiguous.add(("сидоров с. с.", "икбо-01-24"))
        ai.participants = [
            {"n": 1, "full_name": "Иванов Иван Иванович", "group": "икбо-01-24"},
            {"n": 2, "full_name": "Сидоров С. С.", "group": "ИКБО-01-24"},
            {"n": 3, "full_name": "Неизвестный Никто", "group": ""},
        ]
        event_id = held_event(client)
        result = upload(client, event_id, "memo", name="sz.pdf").json()
        rows = result["recognition"]["participants"]
        assert [r["match_status"] for r in rows] == ["matched", "ambiguous", "not_found"]
        assert rows[0]["profile_id"] == 1001
        assert rows[0]["source_group"] == "ИКБО-01-24"
        assert result["recognition"]["matching_available"] is True
        # До подтверждения список мероприятия не трогается.
        assert result["event"]["participants_total"] == 0

    def test_confirmation_replaces_the_list(self, client, users, ai):
        seed_students(users)
        event_id = held_event(client)
        event = add_memo(client, ai, event_id, ROWS).json()
        assert event["participants_total"] == 2
        assert event["participants_resolved"] == 2
        assert {p["source"] for p in event["participants"]} == {"memo"}
        assert {p["match_status"] for p in event["participants"]} == {"matched"}

        # Повторная записка заменяет список, а не дописывает.
        event = add_memo(client, ai, event_id, ROWS[:1]).json()
        assert event["participants_total"] == 1

    def test_edited_and_picked_rows(self, client, users, ai):
        seed_students(users)
        ai.participants = [{"n": 1, "full_name": "Иванв Иван Иванович", "group": "ИКБО-01-24"}]
        event_id = held_event(client)
        document_id = upload(client, event_id, "memo").json()["document_id"]
        event = client.post(
            f"/events/{event_id}/documents/{document_id}/participants",
            json={
                "rows": [
                    # Опечатку поправили руками — строка сопоставится заново.
                    {"full_name": "Иванов Иван Иванович", "group_title": "ИКБО-01-24"},
                    # Профиль выбрали из кандидатов.
                    {
                        "full_name": "Петрова Анна Сергеевна",
                        "group_title": "ИКБО-04-24",
                        "profile_id": 1002,
                        "study_group_id": 101,
                    },
                    # Добавили человека, которого нет в базе.
                    {"full_name": "Гость Гостевой", "group_title": ""},
                ]
            },
            headers=HEAD,
        ).json()
        by_name = {p["full_name"]: p for p in event["participants"]}
        assert by_name["Иванов Иван Иванович"]["match_status"] == "matched"
        assert by_name["Петрова Анна Сергеевна"]["match_status"] == "manual"
        assert by_name["Гость Гостевой"]["profile_id"] is None
        assert event["participants_unresolved"] == 1

    def test_a_repeated_person_is_counted_once(self, client, users, ai):
        seed_students(users)
        event_id = held_event(client)
        event = add_memo(client, ai, event_id, [*ROWS, ROWS[0]]).json()
        assert event["participants_total"] == 2

    def test_an_unavailable_users_service_does_not_lose_the_list(self, client, users, ai):
        seed_students(users)
        event_id = held_event(client)
        # Simulate the outage while recognizing participants. Creating a CAT
        # event itself now correctly requires a verified non-head organizer.
        users.fail = True
        event = add_memo(client, ai, event_id, ROWS).json()
        assert event["participants_total"] == 2
        assert event["participants_resolved"] == 0

    def test_the_list_stays_editable_after_confirmation(self, client, users, ai):
        seed_students(users)
        event_id = held_event(client)
        add_memo(client, ai, event_id, ROWS[:1])
        added = client.post(
            f"/events/{event_id}/participants",
            json={"full_name": "Петрова Анна Сергеевна", "group_title": "ИКБО-04-24"},
            headers=DIRECTOR,
        ).json()
        assert added["profile_id"] == 1002

    def test_participants_are_refused_on_an_order(self, client):
        event_id = held_event(client)
        document_id = upload(client, event_id, "order").json()["document_id"]
        response = client.post(
            f"/events/{event_id}/documents/{document_id}/participants",
            json={"rows": []},
            headers=HEAD,
        )
        assert response.status_code == 422

    def test_the_memo_has_no_number_and_date_any_more(self, client):
        event_id = held_event(client)
        memo = upload(client, event_id, "memo").json()["event"]["documents"][0]
        assert memo["doc_number"] == "" and memo["doc_date"] is None


class TestOfficialDocumentsInTheCloud:
    """Служебные записки и распоряжения — в общих папках дирекции на облаке."""

    def test_a_memo_goes_to_the_memo_folder_under_the_event_number(self, client, files):
        event_id = held_event(client)
        upload(client, event_id, "memo", name="scan 001.PDF")
        stored = list(files.files.values())[0]
        assert stored["category"] == "event_official"
        assert stored["folder"] == "Слежубные_Записки"
        assert stored["original_filename"] == (
            f"{event_id:04d} Круглый стол «Погружение в науку».PDF"
        )

    def test_an_order_goes_to_the_orders_folder(self, client, files):
        event_id = held_event(client)
        upload(client, event_id, "order")
        stored = list(files.files.values())[0]
        assert stored["category"] == "event_official"
        assert stored["folder"] == "Распоряжения"

    def test_a_draft_sits_next_to_the_order_under_its_own_name(self, client, files):
        event_id = held_event(client)
        upload_draft(client, event_id)
        stored = list(files.files.values())[0]
        assert stored["folder"] == "Распоряжения"
        assert stored["original_filename"].endswith("(проект).docx")

    def test_the_cloud_link_is_what_the_card_opens(self, client, files):
        files.cloud_categories = {"event_official"}
        event_id = held_event(client)
        document = upload(client, event_id, "memo").json()["event"]["documents"][0]
        assert document["cloud_url"].startswith("https://cloud.mirea.ru/")
        assert document["url"] == document["cloud_url"]
        # Общая папка дирекции — не папка мероприятия: её не создаём.
        assert files.folders == []

    def test_other_documents_stay_in_the_event_folder(self, client, files):
        event_id = held_event(client)
        upload(client, event_id, "other")
        stored = list(files.files.values())[0]
        assert stored["category"] == "event"
        assert stored["folder"].endswith('2609 Круглый стол Погружение в науку')

    def test_it_can_be_switched_off(self, client, files, monkeypatch):
        monkeypatch.setenv("EVENTS_CLOUD_DOCUMENTS_ENABLED", "false")
        event_id = held_event(client)
        upload(client, event_id, "memo", name="sz.pdf")
        stored = list(files.files.values())[0]
        assert stored["category"] == "event"
        assert stored["original_filename"] == "sz.pdf"


def complete(client, ai, users, event_id):
    """Все три этапа, кроме новости."""
    seed_students(users)
    add_order(client, event_id)
    return add_memo(client, ai, event_id, ROWS).json()


class TestCompleteness:
    def test_status_closes_itself_once_everything_is_there(self, client, ai, users):
        event_id = held_event(client)
        assert client.get(f"/events/{event_id}", headers=HEAD).json()["status"] == "held"

        payload = complete(client, ai, users, event_id)
        assert payload["status"] == "held"
        assert [m["kind"] for m in payload["missing_artifacts"]] == ["news_url"]

        payload = client.put(
            f"/events/{event_id}",
            json={"news_url": "https://mirea.ru/news/42"},
            headers=HEAD,
        ).json()
        assert payload["status"] == "closed"
        assert payload["artifacts_present"] == 4

    def test_closing_puts_it_in_the_review_queue_by_itself(self, client, ai, users):
        event_id = held_event(client)
        complete(client, ai, users, event_id)
        payload = client.put(
            f"/events/{event_id}",
            json={"news_url": "https://mirea.ru/news/42"},
            headers=HEAD,
        ).json()
        assert payload["review_status"] == "pending"

    def test_removing_a_document_reopens_the_event(self, client, ai, users):
        event_id = held_event(client)
        payload = complete(client, ai, users, event_id)
        client.put(
            f"/events/{event_id}",
            json={"news_url": "https://mirea.ru/news/42"},
            headers=HEAD,
        )
        document_id = next(d["id"] for d in payload["documents"] if d["kind"] == "memo")

        payload = client.delete(
            f"/events/{event_id}/documents/{document_id}", headers=HEAD
        ).json()
        assert payload["status"] == "held"
        # Принимать больше нечего — из очереди приёмки мероприятие уходит.
        assert payload["review_status"] == ""

    def test_an_accepted_event_does_not_return_to_the_queue(self, client, ai, users):
        event_id = held_event(client)
        complete(client, ai, users, event_id)
        client.put(
            f"/events/{event_id}",
            json={"news_url": "https://mirea.ru/news/42"},
            headers=HEAD,
        )
        client.post(f"/events/{event_id}/review", json={"accepted": True}, headers=DIRECTOR)

        # Добавленный сверху «прочий» файл не должен отматывать решение дирекции.
        payload = upload(client, event_id, "other").json()["event"]
        assert payload["review_status"] == "accepted"


class TestDeletion:
    def test_the_file_is_removed_from_the_cloud_too(self, client, files):
        event_id = held_event(client)
        document = upload(client, event_id, "order").json()["event"]["documents"][0]
        client.delete(f"/events/{event_id}/documents/{document['id']}", headers=HEAD)
        assert document["file_id"] in files.deleted

    def test_the_record_goes_even_if_the_cloud_refuses(self, client, files):
        # Иначе в карточке остался бы документ, который невозможно снять.
        event_id = held_event(client)
        document_id = upload(client, event_id, "order").json()["document_id"]
        files.fail = True
        payload = client.delete(
            f"/events/{event_id}/documents/{document_id}", headers=HEAD
        ).json()
        assert payload["documents"] == []


class TestPermissionsSurviveMutations:
    def test_every_card_response_carries_the_viewer_permissions(self, client):
        # Фронтенд заменяет открытую карточку ответом на действие. Без флагов
        # прав после загрузки документа пропадали приёмка и кнопки управления.
        event_id = make_event(client).json()["id"]
        held = hold(client, event_id).json()
        uploaded = upload(client, event_id, "order", headers=DIRECTOR).json()["event"]
        for payload in (held, uploaded):
            assert "can_manage" in payload and "can_review" in payload
        assert held["can_manage"] is True and held["can_review"] is False
        assert uploaded["can_manage"] is True and uploaded["can_review"] is True


class TestSignatureQueue:
    def test_a_draft_waits_in_the_directorate_monitor_until_the_scan_arrives(self, client):
        event_id = held_event(client)
        upload_draft(client, event_id)
        year = client.get(f"/events/{event_id}", headers=HEAD).json()["academic_year"]

        def queue():
            return client.get(
                "/stats/completeness", params={"academic_year": year}, headers=DIRECTOR
            ).json()["awaiting_signature"]

        assert [item["event_id"] for item in queue()] == [event_id]
        overview = client.get(
            "/stats/overview", params={"academic_year": year}, headers=DIRECTOR
        ).json()
        assert overview["awaiting_signature"] == 1

        upload(client, event_id, "order", order_type="directive")
        assert queue() == []
