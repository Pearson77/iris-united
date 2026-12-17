"""Кто что видит: раздел, «Все статьи», «Поиск статей»."""

from tests.conftest import DIRECTOR, HEAD, STUDENT, TEACHER


def test_health_is_public(client):
    assert client.get("/health").json()["status"] == "ok"


def test_student_has_no_science_section(client):
    assert client.get("/meta", headers=STUDENT).status_code == 403
    assert client.get("/publications/mine", headers=STUDENT).status_code == 403
    assert client.get("/found", headers=STUDENT).status_code == 403


def test_anonymous_is_rejected(client):
    assert client.get("/meta").status_code == 401


def test_teacher_meta_only_own(client):
    meta = client.get("/meta", headers=TEACHER).json()
    assert meta["can_manage_own"] is True
    assert meta["can_view_all"] is False
    assert meta["can_run_search"] is False
    assert {t["code"] for t in meta["publication_types"]} >= {"ARTICLE", "OTHER"}


def test_teacher_cannot_open_all_or_search(client):
    assert client.get("/publications", headers=TEACHER).status_code == 403
    assert client.get("/search/status", headers=TEACHER).status_code == 403
    assert client.post("/search/run", json={"source": "openalex"}, headers=TEACHER).status_code == 403


def test_head_and_director_get_admin_pages(client):
    for who in (HEAD, DIRECTOR):
        meta = client.get("/meta", headers=who).json()
        assert meta["can_view_all"] and meta["can_confirm_found"]
        assert client.get("/publications", headers=who).status_code == 200
    assert client.get("/meta", headers=HEAD).json()["view_scope"] == "unit"
    assert client.get("/meta", headers=DIRECTOR).json()["view_scope"] == "global"
    # Поиск статей по институту запускает только дирекция.
    assert client.get("/meta", headers=HEAD).json()["can_run_search"] is False
    assert client.get("/meta", headers=DIRECTOR).json()["can_run_search"] is True
    assert client.get("/search/status", headers=HEAD).status_code == 403
    assert client.get("/search/status", headers=DIRECTOR).status_code == 200


def test_unit_scope_fails_closed_when_users_service_is_down(client, users):
    users.down = True
    assert client.get("/publications", headers=HEAD).status_code == 503
    # Своё работает и без справочника.
    assert client.get("/publications/mine", headers=TEACHER).status_code == 200


def test_authors_filter_lists_scope(client):
    from tests.conftest import TEACHER as T

    head = client.get("/publications/authors", headers=HEAD).json()["items"]
    assert {a["profile_id"] for a in head} == {10, 11, 20}
    director = client.get("/publications/authors", headers=DIRECTOR).json()["items"]
    assert {a["profile_id"] for a in director} == {10, 11, 12, 20, 30}
    assert client.get("/publications/authors", headers=T).status_code == 403
