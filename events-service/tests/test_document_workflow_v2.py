from datetime import date
from io import BytesIO
import json
from types import SimpleNamespace as Obj
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import httpx
import pytest
from sqlalchemy import select
from src.config import get_settings
from src.db.models import Event, EventIntegrationJob
from src.main import app
from src.services.event_templates import (
    generate_example, NS, W, replace_order_reference, read_package, write_package,
    ensure_event_templates, sync_memo_requisites,
)
from src.services.russian_text import accompanying_caption, event_title, personal_name
from tests.conftest import DIRECTOR, HEAD, OFFICE, OTHER_HEAD
from tests.test_events_api import make_event


NE = {"name": "Кафедра наноэлектроники", "short_name": "НЭ", "control_exception": True,
    "signature_role": "зам. зав. кафедрой",
    "signatory": {"profile_id": 265, "full_name": "Миронов Алексей Николаевич", "position": "Зам. заведующего кафедрой"},
    "accompanying": {"profile_id": 184, "full_name": "Тестова Татьяна Николаевна", "position": "Доцент"}}


def event_fixture(**values):
    return Obj(**({"title": "Экскурсия в НИИСИ РАН", "planned_from": date(2026, 10, 26),
        "venue": "НИИСИ РАН", "industrial_partner": "НИИСИ РАН",
        "subdivision_name": "Кафедра наноэлектроники", "latest_documents": {}} | values))


def xml(content):
    with ZipFile(BytesIO(content)) as package:
        return ET.fromstring(package.read("word/document.xml"))


def visible(content):
    return "\n".join("".join(p.itertext()) for p in xml(content).findall(".//w:p", NS))


def test_exact_ne_directive_wording():
    output = visible(generate_example("directive", event_fixture(), [NE]))
    assert "Об участии студентов в экскурсии в НИИСИ РАН" in output
    assert "Направить студентов _-го курсов кафедры наноэлектроники 26 октября 2026 года для участия в экскурсии в НИИСИ РАН по адресу: НИИСИ РАН." in output
    assert "Мероприятие реализуется при поддержке индустриального партнёра НИИСИ РАН." in output
    assert "назначить доцента кафедры наноэлектроники Тестову Татьяну Николаевну." in output
    assert "возложить на заместителя заведующего кафедрой профессора Миронова Алексея Николаевича." in output
    assert "2-го, 3-го" not in output and "ФИО:" not in output


def test_memo_and_appendix_are_editable_and_have_blank_group_cells():
    content = generate_example("memo", event_fixture(), [NE])
    output = visible(content)
    assert "от зам. зав. кафедрой НЭ\nМиронова А. Н." in output
    assert "во исполнение Вашего распоряжения было организовано" in output
    assert "№ __" not in output and "от __.__" not in output
    assert "учебных групп __*О-0_-2* в мероприятии, проходившем" in output
    assert "Мероприятие реализовывалось при поддержке индустриального партнёра НИИСИ РАН." in output
    assert "Приложение к служебной записке\nзам. зав. кафедрой НЭ\nМиронов А. Н." in output
    assert "Список участников экскурсии в НИИСИ РАН" in output
    assert "26 октября 2026 года" in output
    tables = xml(content).findall(".//w:tbl", NS)
    signature = tables[0].findall("w:tr/w:tc", NS)
    assert "зам. зав. кафедрой НЭ" in "".join(signature[0].itertext())
    assert "Миронов А. Н." in "".join(signature[1].itertext())
    rows = tables[-1].findall("w:tr", NS)
    assert len(rows) == 17
    for row in rows[1:16]:
        cells = row.findall("w:tc", NS)
        assert "".join(cells[1].itertext()) == "".join(cells[2].itertext()) == ""
    assert "Доцент, сопровождающая" in "".join(rows[-1].itertext())


@pytest.mark.parametrize("title,case,wanted", [
    ("Экскурсия в НИИСИ РАН", "loct", "экскурсии в НИИСИ РАН"),
    ("Открытая лекция АО «ММЗ»", "loct", "открытой лекции АО «ММЗ»"),
    ("Семинар «Проекты»", "gent", "семинара «Проекты»"),
])
def test_event_title_inflects_only_initial_group(title, case, wanted):
    assert event_title(title, case) == wanted


def test_gender_and_general_head_are_not_replaced_with_ne_exception():
    assert accompanying_caption(NE["accompanying"]) == "Доцент, сопровождающая"
    assert accompanying_caption(NE["signatory"]).endswith("сопровождающий")
    department = {"name": "Кафедра метрологии и стандартизации", "short_name": "МиС",
        "head": {"full_name": "Иванов Иван Иванович"}}
    output = visible(generate_example("directive", event_fixture(), [department]))
    assert "заведующего кафедрой метрологии и стандартизации Иванова Ивана Ивановича" in output
    assert "Миронов" not in output


def test_automatic_requisites_preserve_manual_edits_and_remove_when_scan_removed():
    event = event_fixture()
    content = generate_example("memo", event, [NE])
    source, root, prefixes = read_package(content)
    root.findall(".//w:tbl", NS)[-1].findall("w:tr", NS)[1].findall("w:tc", NS)[1].find("w:p", NS).append(ET.Element(W + "r"))
    cell = root.findall(".//w:tbl", NS)[-1].findall("w:tr", NS)[1].findall("w:tc", NS)[1]
    from src.services.event_templates import put
    put(cell, "Студент, внесённый вручную")
    content = write_package(source, root, prefixes)
    event.latest_documents = {"order": Obj(has_requisites=True, doc_date=date(2026, 10, 23),
        doc_number="123/45", doc_title="Об участии студентов в экскурсии в НИИСИ РАН")}
    changed = replace_order_reference(content, event)
    assert "от 23.10.2026 № 123/45 «Об участии студентов в экскурсии в НИИСИ РАН»" in visible(changed)
    assert "Студент, внесённый вручную" in visible(changed)
    assert replace_order_reference(changed, event) == changed
    event.latest_documents = {}
    cleared = replace_order_reference(changed, event)
    assert "123/45" not in visible(cleared)
    assert "Студент, внесённый вручную" in visible(cleared)
    with ZipFile(BytesIO(content)) as before, ZipFile(BytesIO(changed)) as after:
        assert all(before.read(n) == after.read(n) for n in before.namelist() if n != "word/document.xml")


def prepare(client, files, monkeypatch):
    monkeypatch.setattr(get_settings(), "cloud_folders_enabled", True)
    # This fixture exercises the NE document exception; its authoritative
    # directory must agree with the department_people response used below.
    app.state.users_client.subdivisions[0] = {'id': 1, 'name': NE['name'], 'short_name': 'НЭ', 'slug': 'ne'}
    event_id = make_event(client).json()["id"]
    files.cloud = True
    async def people(units):
        return {"items": [NE]}
    app.state.users_client.department_people = people
    async def version(file_id):
        return httpx.Response(200, content=files.contents[file_id], headers={"etag": '"version-1"'})
    files.open_template_content = version
    async def editor(file_id, folder):
        return "https://cloud.mirea.ru/index.php/apps/onlyoffice/s/TOKEN?fileId=77"
    files.template_editor = editor
    result = client.post(f"/events/{event_id}/templates/prepare", headers=HEAD)
    assert result.status_code == 200, result.text
    return event_id, result.json()


def test_submission_is_idempotent_and_preserves_snapshot(client, files, monkeypatch):
    event_id, event = prepare(client, files, monkeypatch)
    monkeypatch.setattr(get_settings(), "notify_profile_id", 185)
    template_id = event["templates"]["directive"]["file_id"]
    for _ in range(2):
        response = client.post(f"/events/{event_id}/templates/directive/submit", headers=HEAD)
        assert response.status_code == 200, response.text
    event = response.json()
    drafts = [d for d in event["documents"] if d["kind"] == "order_draft"]
    assert len(drafts) == 1
    assert drafts[0]["file_id"] != template_id
    assert event["order_stage"] == "draft" and event["artifacts_present"] == 0
    assert files.contents[drafts[0]["file_id"]] == files.contents[template_id]
    async def jobs():
        async with app.state.database.session(readonly=True) as session:
            return list(await session.scalars(select(EventIntegrationJob).where(EventIntegrationJob.event_id == event_id)))
    records = client.portal.call(jobs)
    assert sum(json.loads(j.payload_json)["kind"] == "order_submission" for j in records) == 1


def test_template_edit_and_submission_keep_object_permissions(client, files, monkeypatch):
    event_id, _ = prepare(client, files, monkeypatch)
    for headers, expected in [(OFFICE, 403), (OTHER_HEAD, 404)]:
        assert client.get(f"/events/{event_id}/templates/memo/edit", headers=headers, follow_redirects=False).status_code == expected
        assert client.post(f"/events/{event_id}/templates/directive/submit", headers=headers).status_code == expected
    response = client.get(f"/events/{event_id}/templates/memo/edit", headers=HEAD, follow_redirects=False)
    assert response.status_code == 302 and "onlyoffice" in response.headers["location"]


def test_signed_scans_stay_in_event_folder_and_queue_memo_update(client, files, monkeypatch):
    event_id, event = prepare(client, files, monkeypatch)
    response = client.post(f"/events/{event_id}/documents", headers=HEAD, data={"kind": "order", "order_type": "directive"},
        files={"file": ("signed.pdf", b"%PDF-1.4\nfake", "application/pdf")})
    assert response.status_code == 201, response.text
    document = response.json()["event"]["documents"][0]
    assert files.files[document["file_id"]]["category"] == "event"
    assert files.files[document["file_id"]]["folder"] == files.folders[0]
    confirmed = client.put(f"/events/{event_id}/documents/{document['id']}/requisites",
        headers=HEAD, json={"doc_number": "123", "doc_date": "2026-10-23", "doc_title": "Название"})
    assert confirmed.status_code == 200, confirmed.text
    assert client.post(f"/events/{event_id}/templates/directive/submit", headers=HEAD).status_code == 409
    async def jobs():
        async with app.state.database.session(readonly=True) as session:
            return [json.loads(j.payload_json) for j in await session.scalars(select(EventIntegrationJob).where(EventIntegrationJob.event_id == event_id))]
    assert sum(j["update_memo"] for j in client.portal.call(jobs)) == 2
