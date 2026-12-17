"""«Найденные статьи»: поиск -> находка -> подтверждение -> «Мои» и «Все» статьи."""

from src.db.models import JOB_OPENALEX, JOB_ORCID_ALL
from src.services.sources import OrcidWork
from tests.conftest import DIRECTOR, HEAD, OTHER_TEACHER, TEACHER, TEACHER_2
from tests.fakes import FakeOpenAlex, FakeOrcid, FakeSources, openalex_work
from tests.helpers import run_worker

WORKS = [
    # Иванов (ВМ-3) и Петрова (ВМ-3) -- соавторы, оба из МИРЭА.
    openalex_work(
        oa_id="W1", doi="10.1000/joint", title="Joint <i>paper</i> on H<sub>2</sub>O",
        authors=[("Ivan Ivanov", True), ("Anna Petrova", True), ("John Smith", False)],
    ),
    # Кузнецов с соседней кафедры.
    openalex_work(oa_id="W2", doi="10.1000/other", title="Other department",
                  authors=[("O. P. Kuznetsov", True)]),
    # Conflicting first name: excluded.
    openalex_work(oa_id="W3", doi="10.1000/namesake", title="Namesake",
                  authors=[("Sergey Ivanov", True)]),
    # Никто из сотрудников -- не создаётся вовсе.
    openalex_work(oa_id="W4", doi="10.1000/nobody", title="Nobody", authors=[("Jane Doe", True)]),
    # Exact name without MIREA affiliation: still a candidate, with lower confidence.
    openalex_work(oa_id="W5", doi="10.1000/elsewhere", title="Elsewhere", authors=[("Ivan Ivanov", False)]),
]


def _run_openalex(users, params=None):
    return run_worker(FakeSources(openalex=FakeOpenAlex(WORKS)), users, enqueue=[(JOB_OPENALEX, params or {})])


def _found(client, who, **params):
    return client.get("/found", params=params, headers=who).json()["items"]


def test_openalex_creates_one_finding_per_matched_employee(client, users):
    _run_openalex(users)
    director = _found(client, DIRECTOR)
    by_title = sorted((f["title"], f["profile_id"], f["match_method"]) for f in director)
    assert by_title == [
        ("Elsewhere", 10, "strict_full_name"),
        ("Joint paper on H₂O", 10, "strict_full_name"),
        ("Joint paper on H₂O", 11, "strict_full_name"),
        ("Other department", 12, "strict_initials"),
    ]


def test_each_sees_own_findings_admin_sees_scope(client, users):
    _run_openalex(users)
    assert {f["profile_id"] for f in _found(client, TEACHER)} == {10}
    assert {f["profile_id"] for f in _found(client, TEACHER_2)} == {11}
    assert {f["profile_id"] for f in _found(client, HEAD)} == {10, 11}
    assert {f["profile_id"] for f in _found(client, DIRECTOR)} == {10, 11, 12}
    assert all(f["can_decide"] for f in _found(client, HEAD))


def test_confirm_moves_finding_to_mine_and_all(client, users):
    _run_openalex(users)
    mine = next(f for f in _found(client, TEACHER) if f["doi"] == "10.1000/joint")
    # Сам автор находку не подтверждает -- это делает заведующий кафедрой.
    assert client.post(f"/found/{mine['id']}/confirm", headers=TEACHER).status_code == 403
    resp = client.post(f"/found/{mine['id']}/confirm", headers=HEAD)
    assert resp.status_code == 200
    pub = resp.json()["publication"]
    assert pub["title"] == "Joint paper on H₂O"
    assert pub["journal"] == "Russian Technological Journal"
    assert (pub["volume"], pub["issue"], pub["pages_from"], pub["pages_to"]) == ("14", "3", 10, 20)
    assert [i["code"] for i in pub["indexing"]] == ["DOAJ"]

    # Ушла из «Найденных», появилась в «Моих» и «Всех».
    assert mine["id"] not in {f["id"] for f in _found(client, TEACHER)}
    assert [p["id"] for p in client.get("/publications/mine", headers=TEACHER).json()["items"]] == [pub["id"]]
    assert pub["id"] in {p["id"] for p in client.get("/publications", headers=HEAD).json()["items"]}
    # Соавтор ещё не подтвердил: у неё статьи нет, находка ждёт.
    assert client.get("/publications/mine", headers=TEACHER_2).json()["items"] == []
    coauthor = next(f for f in _found(client, TEACHER_2) if f["doi"] == "10.1000/joint")

    # Находку соавтора подтверждают -- он присоединяется к той же статье.
    again = client.post(f"/found/{coauthor['id']}/confirm", headers=HEAD).json()["publication"]
    assert again["id"] == pub["id"]
    assert {a["profile_id"] for a in again["staff_authors"]} == {10, 11}


def test_confirm_twice_is_conflict(client, users):
    _run_openalex(users)
    item = _found(client, TEACHER)[0]
    assert client.post(f"/found/{item['id']}/confirm", headers=HEAD).status_code == 200
    assert client.post(f"/found/{item['id']}/confirm", headers=HEAD).status_code == 409


def test_reject_removes_and_never_returns(client, users):
    _run_openalex(users)
    namesake = next(f for f in _found(client, TEACHER) if f["doi"] == "10.1000/elsewhere")
    assert client.post(f"/found/{namesake['id']}/reject", headers=TEACHER).status_code == 200
    assert namesake["id"] not in {f["id"] for f in _found(client, TEACHER)}
    # Повторный прогон не возвращает отклонённое.
    _run_openalex(users)
    assert "10.1000/elsewhere" not in {f["doi"] for f in _found(client, TEACHER)}
    assert client.get("/publications/mine", headers=TEACHER).json()["items"] == []


def test_rerun_does_not_duplicate(client, users):
    _run_openalex(users)
    before = len(_found(client, DIRECTOR))
    _run_openalex(users)
    assert len(_found(client, DIRECTOR)) == before


def test_head_confirms_for_own_department_only(client, users):
    _run_openalex(users)
    ivanov = next(f for f in _found(client, HEAD) if f["profile_id"] == 10 and f["doi"] == "10.1000/joint")
    assert client.post(f"/found/{ivanov['id']}/confirm", headers=HEAD).status_code == 200
    kuznetsov = next(f for f in _found(client, DIRECTOR) if f["profile_id"] == 12)
    assert client.post(f"/found/{kuznetsov['id']}/confirm", headers=HEAD).status_code == 404
    assert client.post(f"/found/{kuznetsov['id']}/confirm", headers=TEACHER).status_code == 404
    assert client.post(f"/found/{kuznetsov['id']}/confirm", headers=DIRECTOR).status_code == 200
    assert client.get("/publications/mine", headers=OTHER_TEACHER).json()["items"][0]["title"] == "Other department"


def test_edit_then_confirm(client, users):
    _run_openalex(users)
    item = next(f for f in _found(client, TEACHER) if f["doi"] == "10.1000/elsewhere")
    edited = client.put(
        f"/found/{item['id']}",
        json={"title": "Исправленное название", "authors": "Иванов И.И.", "doi": "10.1000/fixed", "journal": "Вестник", "year": 2024},
        headers=TEACHER,
    )
    assert edited.status_code == 200
    assert edited.json()["found"]["journal"] == "Вестник"
    pub = client.post(f"/found/{item['id']}/confirm", headers=HEAD).json()["publication"]
    assert (pub["title"], pub["doi"], pub["journal"], pub["year"]) == ("Исправленное название", "10.1000/fixed", "Вестник", 2024)


def test_bulk_and_filters(client, users):
    _run_openalex(users)
    high = _found(client, HEAD, confidence="high")
    low = _found(client, HEAD, confidence="low")
    assert high == []
    assert low == []
    high = _found(client, HEAD, confidence="medium")
    assert {f["doi"] for f in high} == {"10.1000/joint", "10.1000/elsewhere"}
    assert _found(client, HEAD, search="namesake") == []
    other_dept = next(f for f in _found(client, DIRECTOR) if f["profile_id"] == 12)
    resp = client.post(
        "/found/bulk",
        json={"ids": [f["id"] for f in high] + [other_dept["id"]], "action": "confirm"},
        headers=HEAD,
    ).json()
    assert sorted(resp["done"]) == sorted(f["id"] for f in high)
    assert resp["skipped"] == [other_dept["id"]]
    confirmed = _found(client, HEAD, status="CONFIRMED")
    assert {f["profile_id"] for f in confirmed} == {10, 11}


def test_unit_run_searches_only_own_department(client, users):
    # Заведующий поиск не запускает; задание по кафедре ставится напрямую.
    assert client.post("/search/run", json={"source": "openalex"}, headers=HEAD).status_code == 403
    run_worker(
        FakeSources(openalex=FakeOpenAlex(WORKS)), users,
        enqueue=[(JOB_OPENALEX, {"subdivision_ids": [1]})],
    )
    assert {f["profile_id"] for f in _found(client, DIRECTOR)} == {10, 11}


def test_orcid_findings_for_owner(client, users):
    saved = client.put("/identifiers/me", json={"orcid": "https://orcid.org/0000-0002-1825-0097"}, headers=TEACHER)
    assert saved.status_code == 200
    assert saved.json()["orcid"] == "0000-0002-1825-0097"
    # Сохранение ORCID поиск не запускает: его ставит дирекция.
    assert saved.json()["search_started"] is False
    orcid = FakeOrcid({"0000-0002-1825-0097": [
        OrcidWork(put_code=1, title="ORCID work", doi="10.2000/ORC", type="journal-article", year="2026", journal_title="J"),
        OrcidWork(put_code=2, title="No DOI work"),
    ]})
    run_worker(FakeSources(orcid=orcid), users, enqueue=[(JOB_ORCID_ALL, {})])
    found = _found(client, TEACHER)
    assert [(f["title"], f["doi"], f["confidence_score"], f["source"]) for f in found] == [
        ("ORCID work", "10.2000/orc", 1.0, "ORCID")
    ]
    # Повторный поиск по ORCID всех сотрудников не дублирует находки.
    run_worker(FakeSources(orcid=orcid), users, enqueue=[(JOB_ORCID_ALL, {})])
    assert len(_found(client, TEACHER)) == 1


def test_invalid_orcid_rejected(client):
    assert client.put("/identifiers/me", json={"orcid": "1234"}, headers=TEACHER).status_code == 400


def test_all_statuses(client, users):
    _run_openalex(users)
    item = _found(client, TEACHER)[0]
    client.post(f"/found/{item['id']}/reject", headers=TEACHER)
    assert item["id"] not in {f["id"] for f in _found(client, TEACHER)}
    assert item["id"] in {f["id"] for f in _found(client, TEACHER, status="ALL")}
    assert client.get("/found", params={"status": "nope"}, headers=TEACHER).status_code == 400


def test_mine_filter_for_head(client, users):
    _run_openalex(users)
    assert {f["profile_id"] for f in _found(client, HEAD)} == {10, 11}
    assert _found(client, HEAD, mine="true") == []
    assert {f["profile_id"] for f in _found(client, TEACHER, mine="true")} == {10}

