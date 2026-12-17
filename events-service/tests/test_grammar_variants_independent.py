"""Independent contract examples, written separately from the implementation.

Only pure generation is exercised here; no message delivery or live storage.
"""
from datetime import date
from io import BytesIO
from types import SimpleNamespace as Obj
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pytest

from src.services.russian_text import (
    accompanying_caption, accompanying_staff, control_staff,
    departments_genitive, event_title, gender, initials, long_date, personal_name,
)
from src.services.event_templates import generate_example, NS, W, text, replace_order_reference


@pytest.mark.parametrize("title,loct,gent", [
    ("Экскурсия в НИИСИ РАН", "экскурсии в НИИСИ РАН", "экскурсии в НИИСИ РАН"),
    ("Семинар по программированию", "семинаре по программированию", "семинара по программированию"),
    ("Круглый стол-семинар по вопросам ИИ", "круглом столе-семинаре по вопросам ИИ", "круглого стола-семинара по вопросам ИИ"),
    ("Открытая лекция о науке", "открытой лекции о науке", "открытой лекции о науке"),
    ("Встреча с выпускниками", "встрече с выпускниками", "встречи с выпускниками"),
    ("Посещение выставки «Инновации»", "посещении выставки «Инновации»", "посещения выставки «Инновации»"),
    ("Серия мастер-классов по робототехнике", "серии мастер-классов по робототехнике", "серии мастер-классов по робототехнике"),
    ("Научно-практическая конференция «Цифровое будущее»", "научно-практической конференции «Цифровое будущее»", "научно-практической конференции «Цифровое будущее»"),
    ("День открытых дверей", "дне открытых дверей", "дня открытых дверей"),
    ("Мастер-класс по программированию", "мастер-классе по программированию", "мастер-класса по программированию"),
    ("НИИСИ РАН", "мероприятии «НИИСИ РАН»", "мероприятия «НИИСИ РАН»"),
])
def test_title_contract(title, loct, gent):
    assert event_title(title, "loct") == loct
    assert event_title(title, "gent") == gent


@pytest.mark.parametrize("title", ["Открытая  лекция о науке", "Открытая\u00a0\u00a0лекция о науке", "Открытая\tлекция о науке"])
def test_title_extra_whitespace_does_not_duplicate_letters(title):
    assert event_title(title, "loct") == "открытой лекции о науке"


@pytest.mark.parametrize("title,phrase", [
    ("Встреча с выпускниками", "во встрече с выпускниками"),
    ("Всероссийский семинар по программированию", "во всероссийском семинаре по программированию"),
])
def test_event_participation_preposition(title, phrase):
    for kind in ["directive", "memo"]:
        rendered = text(xml(generate_example(kind, event(title=title), [department()])))
        assert "Об участии студентов " + phrase in rendered
        if kind == "directive":
            assert "для участия " + phrase in rendered


@pytest.mark.parametrize("name,sex,accs,gent", [
    ("Тестова Татьяна Николаевна", "femn", "Тестову Татьяну Николаевну", "Тестовой Татьяны Николаевны"),
    ("Миронов Алексей Николаевич", "masc", "Миронова Алексея Николаевича", "Миронова Алексея Николаевича"),
    ("Сигов Александр Сергеевич", "masc", "Сигова Александра Сергеевича", "Сигова Александра Сергеевича"),
    ("Толстой Лев Николаевич", "masc", "Толстого Льва Николаевича", "Толстого Льва Николаевича"),
    ("Достоевский Фёдор Михайлович", "masc", "Достоевского Фёдора Михайловича", "Достоевского Фёдора Михайловича"),
    ("Ковалевская Софья Васильевна", "femn", "Ковалевскую Софью Васильевну", "Ковалевской Софьи Васильевны"),
    ("Ким Елена Викторовна", "femn", "Ким Елену Викторовну", "Ким Елены Викторовны"),
    ("Шевченко Тарас Григорьевич", "masc", "Шевченко Тараса Григорьевича", "Шевченко Тараса Григорьевича"),
    ("Гюго Виктор Мари", "masc", "Гюго Виктора Мари", "Гюго Виктора Мари"),
    ("Орехова-Сергеева Анна Петровна", "femn", "Орехову-Сергееву Анну Петровну", "Ореховой-Сергеевой Анны Петровны"),
    ("Иванов-Петров Пётр Семёнович", "masc", "Иванова-Петрова Петра Семёновича", "Иванова-Петрова Петра Семёновича"),
    ("Цой Анна Сергеевна", "femn", "Цой Анну Сергеевну", "Цой Анны Сергеевны"),
    ("Цой Виктор Робертович", "masc", "Цоя Виктора Робертовича", "Цоя Виктора Робертовича"),
    ("Дюма Александр Давидович", "masc", "Дюма Александра Давидовича", "Дюма Александра Давидовича"),
    ("Долгих Елена Александровна", "femn", "Долгих Елену Александровну", "Долгих Елены Александровны"),
    ("Кравец Мария Ивановна", "femn", "Кравец Марию Ивановну", "Кравец Марии Ивановны"),
    ("Даль Владимир Иванович", "masc", "Даля Владимира Ивановича", "Даля Владимира Ивановича"),
    ("Бонч-Бруевич Владимир Дмитриевич", "masc", "Бонч-Бруевича Владимира Дмитриевича", "Бонч-Бруевича Владимира Дмитриевича"),
])
def test_names_contract(name, sex, accs, gent):
    person = {"full_name": name}
    assert gender(person) == sex
    assert personal_name(person) == name
    assert personal_name(person, "accs") == accs
    assert personal_name(person, "gent") == gent


@pytest.mark.parametrize("position,wanted", [
    ("Доцент", "доцента"), ("Профессор", "профессора"),
    ("Старший преподаватель", "старшего преподавателя"), ("Ассистент", "ассистента"),
    ("Сотрудник кафедры", "сотрудника"),
    ("Заведующий кафедрой", "заведующего"),
    ("Заместитель заведующего кафедрой", "заместителя заведующего"),
])
def test_position_and_department_not_duplicated(position, wanted):
    rendered = accompanying_staff({"name": "Кафедра наноэлектроники",
        "accompanying": {"full_name": "Иванов Иван Иванович", "position": position}})
    # The headed job phrase has a different government: заведующего кафедрой.
    if "заведующего" in wanted:
        assert rendered == wanted + " кафедрой наноэлектроники Иванова Ивана Ивановича"
    else:
        assert rendered == wanted + " кафедры наноэлектроники Иванова Ивана Ивановича"


@pytest.mark.parametrize("name,word", [
    ("Тестова Татьяна Николаевна", "сопровождающая"),
    ("Иванов Иван Иванович", "сопровождающий"),
])
def test_accompanying_gender(name, word):
    assert accompanying_caption({"full_name": name, "position": "Доцент"}) == "Доцент, " + word


def test_service_patronymic_component_is_not_extra_initial():
    assert initials({"full_name": "Гусейн-Заде Намик Гусейнага оглы"}) == "Гусейн-Заде Н. Г."


def department(**changes):
    result = {"name": "Кафедра наноэлектроники", "short_name": "НЭ",
        "head": {"profile_id": 1, "full_name": "Сигов Александр Сергеевич", "position": "Заведующий кафедрой"},
        "signatory": {"profile_id": 2, "full_name": "Миронов Алексей Николаевич", "position": "Профессор"},
        "signature_role": "зам. зав. кафедрой", "control_exception": True,
        "accompanying": {"profile_id": 3, "full_name": "Тестова Татьяна Николаевна", "position": "Доцент"}}
    result.update(changes)
    return result


def event(**changes):
    result = Obj(title="Экскурсия в НИИСИ РАН", planned_from=date(2026, 10, 26),
        subdivision_name="Кафедра наноэлектроники", venue="НИИСИ РАН",
        industrial_partner="НИИСИ РАН", latest_documents={})
    for key, value in changes.items():
        setattr(result, key, value)
    return result


def xml(content):
    with ZipFile(BytesIO(content)) as package:
        return ET.fromstring(package.read("word/document.xml"))


def test_ne_exact_required_language():
    d = department()
    direct = text(xml(generate_example("directive", event(), [d])))
    assert "Об участии студентов в экскурсии в НИИСИ РАН" in direct
    assert "Направить студентов _-го курсов кафедры наноэлектроники 26 октября 2026 года для участия в экскурсии в НИИСИ РАН по адресу: НИИСИ РАН." in direct
    assert "назначить доцента кафедры наноэлектроники Тестову Татьяну Николаевну." in direct
    assert "возложить на заместителя заведующего кафедрой профессора Миронова Алексея Николаевича." in direct
    assert "Мероприятие реализуется при поддержке индустриального партнёра НИИСИ РАН." in direct
    assert "Сигов" not in direct
    memo = xml(generate_example("memo", event(), [d]))
    paragraphs = [text(p) for p in memo.findall("w:body/w:p", NS)]
    assert "от зам. зав. кафедрой НЭ" in paragraphs
    assert "Миронова А. Н." in paragraphs
    at = paragraphs.index("Приложение к служебной записке")
    assert paragraphs[at + 1:at + 3] == ["зам. зав. кафедрой НЭ", "Миронов А. Н."]
    assert "Список участников экскурсии в НИИСИ РАН" in paragraphs
    assert "26 октября 2026 года" in paragraphs
    assert "№ __" not in text(memo)
    assert "от:" not in text(memo)


def test_appendix_blank_groups_and_signature_alignment():
    root = xml(generate_example("memo", event(), [department()]))
    tables = root.findall("w:body/w:tbl", NS)
    signature = tables[0].find("w:tr", NS).findall("w:tc", NS)
    assert [text(cell) for cell in signature] == ["зам. зав. кафедрой НЭ", "Миронов А. Н."]
    assert [c.find("w:p/w:pPr/w:jc", NS).get(W + "val") for c in signature] == ["left", "right"]
    rows = tables[-1].findall("w:tr", NS)
    assert len(rows) == 17
    for n, row in enumerate(rows[1:16], 1):
        assert [text(cell) for cell in row.findall("w:tc", NS)] == [f"{n}.", "", ""]
    assert [text(cell) for cell in rows[-1].findall("w:tc", NS)] == ["", "Тестова Татьяна Николаевна", "Доцент, сопровождающая"]


@pytest.mark.parametrize("sex,name,expected", [
    ("masc", "Иванов Иван Иванович", "исполняющего обязанности заведующего кафедрой наноэлектроники Иванова Ивана Ивановича"),
    ("femn", "Иванова Анна Петровна", "исполняющую обязанности заведующего кафедрой наноэлектроники Иванову Анну Петровну"),
])
def test_acting_head_gender(sex, name, expected):
    d = department(control_exception=False, signature_role="и. о. зав. кафедрой", signatory={"full_name": name})
    assert control_staff(d) == expected


def test_female_department_head_gender():
    d = department(control_exception=False, signature_role="зав. кафедрой",
        signatory={"full_name": "Иванова Анна Петровна"})
    assert control_staff(d) == "заведующую кафедрой наноэлектроники Иванову Анну Петровну"


def test_multiple_departments_not_lost():
    first = department()
    second = department(name="Кафедра метрологии и стандартизации", short_name="МиС", control_exception=False,
        signature_role="зав. кафедрой", signatory={"profile_id": 11, "full_name": "Иванов Иван Иванович"},
        accompanying={"profile_id": 12, "full_name": "Петров Пётр Петрович", "position": "Профессор"})
    assert departments_genitive([first, second]) == "кафедр наноэлектроники и метрологии и стандартизации"
    for kind in ["directive", "memo"]:
        rendered = text(xml(generate_example(kind, event(), [first, second])))
        assert "Тестов" in rendered and "Петров" in rendered
        assert "Миронов" in rendered and "Иванов" in rendered
        assert "наноэлектроники и метрологии и стандартизации" in rendered


def test_missing_staff_stays_placeholder():
    d = {"name": "Кафедра метрологии и стандартизации", "short_name": "МиС", "head": None,
        "signatory": None, "accompanying": None, "signature_role": "зав. кафедрой"}
    for kind in ["directive", "memo"]:
        rendered = text(xml(generate_example(kind, event(industrial_partner=""), [d])))
        assert "________________" in rendered
        assert "Тестов" not in rendered and "Морозов" not in rendered and "Миронов" not in rendered
        assert "индустриального партнёра" not in rendered


@pytest.mark.parametrize("day,wanted", [(date(2027, 1, 1), "1 января 2027 года"),
    (date(2028, 2, 29), "29 февраля 2028 года"), (date(2026, 12, 31), "31 декабря 2026 года")])
def test_readable_dates(day, wanted):
    assert long_date(day) == wanted


def test_requisites_replace_preserves_staff_edited_text_and_appendix():
    ev = event()
    original = generate_example("memo", ev, [department()])
    # A real staff edit outside the machine-managed content control must survive.
    edited = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(edited, "w") as target:
        for entry in source.infolist():
            content = source.read(entry.filename)
            if entry.filename == "word/document.xml":
                content = content.replace("Список участников мероприятия приведён в приложении.".encode(),
                    "Список участников проверен Ивановой Анной Петровной.".encode())
            target.writestr(entry, content)
    original = edited.getvalue()
    ev.latest_documents = {"order": Obj(has_requisites=True, doc_date=date(2026, 10, 24),
        doc_number="123/АБ", doc_title="Об участии студентов в экскурсии в НИИСИ РАН")}
    updated = replace_order_reference(original, ev)
    rendered = text(xml(updated))
    assert "от 24.10.2026 № 123/АБ «Об участии студентов в экскурсии в НИИСИ РАН»" in rendered
    assert "Список участников проверен Ивановой Анной Петровной." in rendered
    old_table = xml(original).findall("w:body/w:tbl", NS)[-1]
    new_table = xml(updated).findall("w:body/w:tbl", NS)[-1]
    assert ET.tostring(old_table) == ET.tostring(new_table)
    assert replace_order_reference(updated, ev) == updated
    ev.latest_documents = {}
    assert "123/АБ" not in text(xml(replace_order_reference(updated, ev)))
