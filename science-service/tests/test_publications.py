"""«Мои статьи», «Все статьи» и добавление статьи."""

from src.db.models import JOB_CROSSREF
from tests.conftest import DIRECTOR, HEAD, OTHER_TEACHER, TEACHER, TEACHER_2
from tests.fakes import FakeCrossRef, FakeSources
from tests.helpers import run_worker


def _add(client, who, **body):
    return client.post("/publications", json=body, headers=who)


def test_add_requires_title_doi_or_citation(client):
    assert _add(client, TEACHER).status_code == 400
    assert _add(client, TEACHER, doi="not-a-doi").status_code == 400


def test_added_article_is_mine_with_me_as_author(client):
    created = _add(
        client, TEACHER, title="Численные методы решения краевых задач", year=2025,
        publication_type="ARTICLE", indexing=["VAK", "RINC"],
    )
    assert created.status_code == 201
    pub = created.json()
    assert pub["authors"] == "Иванов Иван Иванович"  # «оставьте пустым -- подставим вас»
    assert pub["staff_authors"] == [{"profile_id": 10, "full_name": "Иванов Иван Иванович"}]
    assert [i["code"] for i in pub["indexing"]] == ["VAK", "RINC"]

    mine = client.get("/publications/mine", headers=TEACHER).json()
    assert [p["id"] for p in mine["items"]] == [pub["id"]]
    assert client.get("/publications/mine", headers=TEACHER_2).json()["items"] == []


def test_same_doi_twice_is_conflict_but_coauthor_joins(client):
    first = _add(client, TEACHER, title="Работа", doi="https://doi.org/10.1234/ABC")
    assert first.status_code == 201
    assert first.json()["doi"] == "10.1234/abc"
    assert _add(client, TEACHER, title="Работа", doi="10.1234/abc").status_code == 409
    joined = _add(client, TEACHER_2, title="Работа", doi="10.1234/abc")
    assert joined.status_code == 201
    assert joined.json()["id"] == first.json()["id"]
    assert {a["profile_id"] for a in joined.json()["staff_authors"]} == {10, 11}


def test_doi_triggers_crossref_enrichment(client, users):
    pub = _add(client, TEACHER, title="Статья с DOI", doi="10.5555/xyz").json()
    sources = FakeSources(crossref=FakeCrossRef({"10.5555/xyz": {
        "publisher": "MIREA", "volume": "7", "issue": "2", "ISSN": ["1234-5678"], "ISBN": [],
    }}))
    assert run_worker(sources, users) == 2
    detail = client.get(f"/publications/{pub['id']}", headers=TEACHER).json()
    assert (detail["publisher"], detail["volume"], detail["issue"], detail["issn"]) == ("MIREA", "7", "2", "1234-5678")


def test_all_publications_newest_first_and_scoped(client):
    old = _add(client, TEACHER, title="Старая", year=2019).json()
    new = _add(client, TEACHER_2, title="Новая", year=2026).json()
    undated = _add(client, TEACHER, title="Без года").json()
    other = _add(client, OTHER_TEACHER, title="Соседняя кафедра", year=2026).json()

    head = client.get("/publications", headers=HEAD).json()
    assert [p["id"] for p in head["items"]] == [new["id"], old["id"], undated["id"]]
    assert other["id"] not in {p["id"] for p in head["items"]}

    director = client.get("/publications", headers=DIRECTOR).json()
    assert {p["id"] for p in director["items"]} == {old["id"], new["id"], undated["id"], other["id"]}
    assert director["items"][-1]["id"] == undated["id"]


def test_filters(client):
    _add(client, TEACHER, title="Алгебра", year=2020, publication_type="ARTICLE", indexing=["VAK"])
    _add(client, TEACHER, title="Геометрия", year=2024, publication_type="CONF_PAPER")
    got = lambda **q: [p["title"] for p in client.get("/publications", params=q, headers=DIRECTOR).json()["items"]]  # noqa: E731
    assert got(search="Алгеб") == ["Алгебра"]
    assert got(year_from=2021) == ["Геометрия"]
    assert got(type="ARTICLE") == ["Алгебра"]
    assert got(database="VAK") == ["Алгебра"]
    assert got(author_profile_id=11) == []


def test_other_department_article_is_hidden_from_head(client):
    other = _add(client, OTHER_TEACHER, title="Чужая").json()
    assert client.get(f"/publications/{other['id']}", headers=HEAD).status_code == 404
    assert client.get(f"/publications/{other['id']}", headers=TEACHER).status_code == 404
    assert client.get(f"/publications/{other['id']}", headers=DIRECTOR).status_code == 200


def test_delete_rules(client):
    shared = _add(client, TEACHER, title="Общая", doi="10.1111/s").json()
    _add(client, TEACHER_2, title="Общая", doi="10.1111/s")
    # Соавтор снимает только своё авторство.
    assert client.delete(f"/publications/{shared['id']}", headers=TEACHER_2).status_code == 204
    left = client.get(f"/publications/{shared['id']}", headers=TEACHER).json()
    assert [a["profile_id"] for a in left["staff_authors"]] == [10]
    # Чужую статью преподаватель удалить не может, заведующий своей кафедры -- может.
    assert client.delete(f"/publications/{shared['id']}", headers=OTHER_TEACHER).status_code in (403, 404)
    assert client.delete(f"/publications/{shared['id']}", headers=HEAD).status_code == 204
    assert client.get("/publications/mine", headers=TEACHER).json()["items"] == []


def test_manual_add_enqueues_crossref_job_once(client, database):
    _add(client, TEACHER, title="A", doi="10.7777/a")
    from sqlalchemy import select

    from src.db.models import SearchJob

    async def jobs():
        async with database.session() as s:
            return [(j.kind, j.params) for j in (await s.execute(select(SearchJob))).scalars()]

    queued = client.portal.call(jobs)
    assert queued[0][0] == "enrich"
    assert queued[0][1]["fields"]["title"] == "A"
    assert queued[1] == (JOB_CROSSREF, {"doi": "10.7777/a"})
