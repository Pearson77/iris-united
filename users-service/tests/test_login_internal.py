import pytest
from sqlalchemy.exc import IntegrityError

from src.app_logger import ROUTING_KEY_ACTIONS, AppLogger, set_app_logger
from src.api.routers.internal import (
    LoginBindIn,
    LoginCandidateIn,
    LoginSearchIn,
    list_roles,
    login_bind,
    login_candidate,
    login_search,
)
from src.repositories.profile_repository import (
    FUZZY_THRESHOLD,
    full_name_matches,
    full_name_similarity,
    normalize_full_name,
)
from src.db.models import (
    CURATOR_ROLE,
    STUDENT_ROLE,
    CuratorGroup,
    Direction,
    StudyGroup,
    Subdivision,
)  # noqa: F401
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository


class FakePublisher:

    def __init__(self) -> None:
        self.messages: list[tuple[str, dict]] = []

    def publish(self, routing_key, payload):
        self.messages.append((routing_key, payload))
        return True

    def actions(self) -> list[dict]:
        return [
            payload
            for routing_key, payload in self.messages
            if routing_key == ROUTING_KEY_ACTIONS
        ]


@pytest.fixture
def fake_logger():
    fake = FakePublisher()
    set_app_logger(AppLogger("users", "amqp://rabbitmq", publisher=fake))
    try:
        yield fake
    finally:
        set_app_logger(None)


async def _seed_roles(session) -> dict[str, int]:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    await session.commit()
    curator = await roles.get_by_code(CURATOR_ROLE)
    student = await roles.get_by_code(STUDENT_ROLE)
    return {CURATOR_ROLE: curator.id, STUDENT_ROLE: student.id}


async def _make_group(session, *, title: str, slug: str) -> tuple[StudyGroup, int]:
    subdivision = Subdivision(name="Кафедра ИП", slug=f"sub-{slug}", type="department")
    session.add(subdivision)
    await session.flush()
    direction = Direction(
        name="Направление", slug=f"dir-{slug}", subdivision_id=subdivision.id
    )
    session.add(direction)
    await session.flush()
    group = StudyGroup(title=title, slug=f"grp-{slug}", direction_id=direction.id)
    session.add(group)
    await session.flush()
    return group, subdivision.id


async def _make_profile(
    session, full_name, role_ids, *, max_user_id=None, telegram_user_id=None
) -> int:
    repo = ProfileRepository(session)
    profile = await repo.create(
        full_name=full_name, max_user_id=max_user_id, telegram_user_id=telegram_user_id
    )
    await repo.set_roles(profile, role_ids)
    return profile.id


@pytest.mark.asyncio
async def test_search_matches_unbound_curator_with_curated_groups(db_session):
    roles = await _seed_roles(db_session)
    group, subdivision_id = await _make_group(db_session, title="ИП-101", slug="a")
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    db_session.add(CuratorGroup(profile_id=profile_id, study_group_id=group.id))
    profile = await ProfileRepository(db_session).get_by_id(profile_id)
    await ProfileRepository(db_session).set_subdivisions(profile, [subdivision_id])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Иванов Иван Иванович"), session=db_session
    )
    assert len(result["candidates"]) == 1
    candidate = result["candidates"][0]
    assert candidate["profile_id"] == profile_id
    assert candidate["full_name"] == "Иванов Иван Иванович"
    assert candidate["curated_groups"] == ["ИП-101"]
    assert candidate["subdivisions"] == ["Кафедра ИП"]


@pytest.mark.asyncio
async def test_search_is_case_and_whitespace_insensitive(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(db_session, "Петров Пётр Петрович", [roles[CURATOR_ROLE]])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="  петров   пётр петрович "), session=db_session
    )
    assert len(result["candidates"]) == 1


@pytest.mark.asyncio
async def test_search_matches_profile_without_patronymic(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Петров Пётр Петрович"), session=db_session
    )

    assert [candidate["profile_id"] for candidate in result["candidates"]] == [
        profile_id
    ]


@pytest.mark.asyncio
async def test_search_ignores_bound_and_student_only_profiles(db_session):
    roles = await _seed_roles(db_session)

    await _make_profile(
        db_session, "Сидоров Сидор Сидорович", [roles[CURATOR_ROLE]], max_user_id=42
    )

    await _make_profile(db_session, "Сидоров Сидор Сидорович", [roles[STUDENT_ROLE]])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Сидоров Сидор Сидорович"), session=db_session
    )
    assert result["candidates"] == []


@pytest.mark.asyncio
async def test_search_returns_all_homonyms(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(db_session, "Кузнецов Иван Иванович", [roles[CURATOR_ROLE]])
    await _make_profile(db_session, "Кузнецов Иван Иванович", [roles[CURATOR_ROLE]])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Кузнецов Иван Иванович"), session=db_session
    )
    assert len(result["candidates"]) == 2


@pytest.mark.asyncio
async def test_bind_sets_max_user_id_and_is_idempotent(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()

    result = await login_bind(
        LoginBindIn(profile_id=profile_id, max_user_id=555), session=db_session
    )
    assert result["status"] == "ok"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.max_user_id == 555

    again = await login_bind(
        LoginBindIn(profile_id=profile_id, max_user_id=555), session=db_session
    )
    assert again["status"] == "ok"


@pytest.mark.asyncio
async def test_bind_returns_the_data_for_the_welcome_message(db_session):
    """Боту нужны имя-отчество и папка, чтобы поздравить с регистрацией."""
    roles = await _seed_roles(db_session)
    repo = ProfileRepository(db_session)
    profile = await repo.create(
        full_name="Иванов Иван Иванович",
        surname="Иванов",
        first_name="Иван",
        patronymic="Иванович",
        personal_folder_url="https://cloud.mirea.ru/index.php/s/abc123",
    )
    await repo.set_roles(profile, [roles[CURATOR_ROLE]])
    await db_session.commit()

    result = await login_bind(
        LoginBindIn(profile_id=profile.id, max_user_id=555), session=db_session
    )
    assert result["status"] == "ok"
    assert result["profile"] == {
        "profile_id": profile.id,
        "full_name": "Иванов Иван Иванович",
        "first_name": "Иван",
        "patronymic": "Иванович",
        "personal_folder_url": "https://cloud.mirea.ru/index.php/s/abc123",
    }

    # Повторная привязка того же аккаунта отвечает так же: сообщение не потеряется,
    # если человек нажал «Подтвердить» дважды.
    again = await login_bind(
        LoginBindIn(profile_id=profile.id, max_user_id=555), session=db_session
    )
    assert again["profile"] == result["profile"]


@pytest.mark.asyncio
async def test_search_candidates_do_not_leak_the_personal_folder(db_session):
    roles = await _seed_roles(db_session)
    repo = ProfileRepository(db_session)
    profile = await repo.create(
        full_name="Иванов Иван Иванович",
        personal_folder_url="https://cloud.mirea.ru/index.php/s/abc123",
    )
    await repo.set_roles(profile, [roles[CURATOR_ROLE]])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Иванов Иван Иванович"), session=db_session
    )
    assert "personal_folder_url" not in result["candidates"][0]


@pytest.mark.asyncio
async def test_bind_not_found(db_session):
    await _seed_roles(db_session)
    result = await login_bind(
        LoginBindIn(profile_id=9999, max_user_id=1), session=db_session
    )
    assert result["status"] == "not_found"


@pytest.mark.asyncio
async def test_bind_conflict_when_target_already_linked(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], max_user_id=100
    )
    await db_session.commit()
    result = await login_bind(
        LoginBindIn(profile_id=profile_id, max_user_id=200), session=db_session
    )
    assert result["status"] == "conflict"


@pytest.mark.asyncio
async def test_bind_conflict_when_max_id_in_use(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session, "Занятый Профиль Иванович", [roles[CURATOR_ROLE]], max_user_id=300
    )
    target_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()
    result = await login_bind(
        LoginBindIn(profile_id=target_id, max_user_id=300), session=db_session
    )
    assert result["status"] == "conflict"


@pytest.mark.asyncio
async def test_bind_ineligible_for_student_only_profile(db_session):
    roles = await _seed_roles(db_session)
    target_id = await _make_profile(
        db_session, "Студент Один Одинович", [roles[STUDENT_ROLE]]
    )
    await db_session.commit()
    result = await login_bind(
        LoginBindIn(profile_id=target_id, max_user_id=400), session=db_session
    )
    assert result["status"] == "ineligible"


#


@pytest.mark.asyncio
async def test_search_telegram_includes_max_bound_staff(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], max_user_id=42
    )
    await db_session.commit()
    db_session.expire_all()

    in_max = await login_search(
        LoginSearchIn(full_name="Иванов Иван Иванович"), session=db_session
    )
    assert in_max["candidates"] == []

    in_tg = await login_search(
        LoginSearchIn(full_name="Иванов Иван Иванович", channel="telegram"),
        session=db_session,
    )
    assert [c["profile_id"] for c in in_tg["candidates"]] == [profile_id]


@pytest.mark.asyncio
async def test_search_telegram_ignores_telegram_bound_staff(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session, "Петров Пётр Петрович", [roles[CURATOR_ROLE]], telegram_user_id=77
    )
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Петров Пётр Петрович", channel="telegram"),
        session=db_session,
    )
    assert result["candidates"] == []


@pytest.mark.asyncio
async def test_candidate_is_channel_scoped(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], max_user_id=42
    )
    await db_session.commit()
    db_session.expire_all()

    assert (
        await login_candidate(
            LoginCandidateIn(profile_id=profile_id), session=db_session
        )
    )["candidate"] is None
    tg = await login_candidate(
        LoginCandidateIn(profile_id=profile_id, channel="telegram"), session=db_session
    )
    assert tg["candidate"]["profile_id"] == profile_id


@pytest.mark.asyncio
async def test_bind_telegram_leaves_max_binding_intact(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], max_user_id=42
    )
    await db_session.commit()

    result = await login_bind(
        LoginBindIn(profile_id=profile_id, channel="telegram", user_id=777),
        session=db_session,
    )
    assert result["status"] == "ok"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.telegram_user_id == 777
    assert refreshed.max_user_id == 42


@pytest.mark.asyncio
async def test_bind_telegram_conflict_when_id_in_use(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session,
        "Занятый Профиль Иванович",
        [roles[CURATOR_ROLE]],
        telegram_user_id=300,
    )
    target_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()

    result = await login_bind(
        LoginBindIn(profile_id=target_id, channel="telegram", user_id=300),
        session=db_session,
    )
    assert result["status"] == "conflict"


@pytest.mark.asyncio
async def test_bind_telegram_conflict_when_target_already_linked(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], telegram_user_id=100
    )
    await db_session.commit()

    result = await login_bind(
        LoginBindIn(profile_id=profile_id, channel="telegram", user_id=200),
        session=db_session,
    )
    assert result["status"] == "conflict"


# --- ФИО normalization ------------------------------------------------------------
#


@pytest.mark.parametrize(
    "stored, typed",
    [
        ("Иванов Иван Иванович", "  иванов   иван  иванович "),
        ("Иванов Иван Иванович", "Иванов\xa0Иван Иванович"),
        (
            "Иванов Иван Иванович",
            "Ива\u200bнов Иван Иванович",
        ),
        ("Клёсов Дмитрий Николаевич", "Клесов Дмитрий Николаевич"),  # ё -> е
        ("Клесов Дмитрий Николаевич", "Клёсов Дмитрий Николаевич"),  # е -> ё
        (
            "Николаев Николай Николаевич",
            "Николаев Никола\u0438\u0306 Николаевич",
        ),  # NFD «й»
        ("Бойко Ю.А.", "Бойко Юлия Андреевна"),
        ("Бойко Ю. А.", "Бойко Юлия Андреевна"),
        ("Бойко Юлия Андреевна", "Бойко Ю.А."),
        ("Иванов Иван", "Иванов Иван Иванович"),
        ("Иванов Иван Иванович", "Иванов, Иван Иванович"),
        ("Иванов Иван Иванович", "Иванов Иван Иванович."),
        ("Иванов Иван Иванович", "Иванов.Иван.Иванович"),
        ("Иванов Иван Иванович", "«Иванов» Иван Иванович"),
        ("Петров-Водкин Кузьма Сергеевич", "Петров–Водкин Кузьма Сергеевич"),  # en dash
        ("О’Коннор Анна Петровна", "О'Коннор Анна Петровна"),
    ],
)
def test_full_name_matches_accepts(stored, typed):
    assert full_name_matches(stored, typed)


@pytest.mark.parametrize(
    "stored, typed",
    [
        ("Иванов Иван Иванович", "Петров Пётр Петрович"),
        ("Иванов Иван Иванович", "Иванов Игорь Ильич"),
        ("Иванов И.", "Иванов Иван Иванович"),
        ("Иванов Иван Иванович", "Иванов Иван"),
        ("Иванов Иван", "Иванов Игорь Иванович"),
        ("Бойко Ю.А.", "Бойко Елена Андреевна"),
        ("Иванов Иван Иванович", ""),
        ("", "Иванов Иван Иванович"),
    ],
)
def test_full_name_matches_rejects(stored, typed):
    assert not full_name_matches(stored, typed)


def test_normalize_is_idempotent():
    assert (
        normalize_full_name(normalize_full_name("  Клёсов\xa0Дмитрий  "))
        == "клесов дмитрий"
    )


def test_normalize_strips_punctuation_but_keeps_initials():
    assert normalize_full_name("Иванов, Иван Иванович!") == "иванов иван иванович"

    assert normalize_full_name("Бойко Ю.А.") == "бойко ю.а"


# --- fuzzy («с опечатками») matching ------------------------------------------------
#


@pytest.mark.parametrize(
    "stored, typed",
    [
        ("Иванов Иван Иванович", "Иванов Иван Иванвич"),
        ("Иванов Иван Иванович", "Иванов Ивна Иванович"),
        ("Кузнецов Дмитрий Николаевич", "Кузнецов Дмитрий Николаевичь"),
        ("Николаев Николай Николаевич", "Николаев Николаи Николаевич"),  # й -> и
        ("Иванов Иван Иванович", "Иван Иванов Иванович"),
        ("Кузнецов Д.Н.", "Кузнецев Дмитрий Николаевич"),
    ],
)
def test_full_name_similarity_accepts_typos(stored, typed):
    assert full_name_similarity(stored, typed) >= FUZZY_THRESHOLD


@pytest.mark.parametrize(
    "stored, typed",
    [
        (
            "Иванов Иван Иванович",
            "Иванов Игорь Ильич",
        ),
        ("Иванов Иван Иванович", "Иванова Инна Ивановна"),
        ("Иванов Иван Иванович", "Петров Пётр Петрович"),
        ("Иванов Иван Иванович", "Иванов Иван"),
        ("Бойко Ю.А.", "Бойко Елена Андреевна"),
        ("Ли Ан", "Ли Ян"),
    ],
)
def test_full_name_similarity_rejects_different_people(stored, typed):
    assert full_name_similarity(stored, typed) < FUZZY_THRESHOLD


@pytest.mark.asyncio
async def test_search_finds_a_curator_despite_a_typo(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевич", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Кузнецов Дмитри Николаевич"), session=db_session
    )
    assert [c["profile_id"] for c in result["candidates"]] == [profile_id]


@pytest.mark.asyncio
async def test_an_exact_match_is_not_diluted_by_lookalikes(db_session):
    roles = await _seed_roles(db_session)
    exact_id = await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевич", [roles[CURATOR_ROLE]]
    )
    await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевичь", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Кузнецов Дмитрий Николаевич"), session=db_session
    )
    assert [c["profile_id"] for c in result["candidates"]] == [exact_id]


@pytest.mark.asyncio
async def test_fuzzy_search_ignores_bound_and_student_only_profiles(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевич", [roles[CURATOR_ROLE]], max_user_id=42
    )
    await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевич", [roles[STUDENT_ROLE]]
    )
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Кузнецов Дмитри Николаевич"), session=db_session
    )
    assert result["candidates"] == []


@pytest.mark.asyncio
async def test_fuzzy_search_ranks_the_closest_first(db_session):
    roles = await _seed_roles(db_session)
    closest = await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевич", [roles[CURATOR_ROLE]]
    )
    further = await _make_profile(
        db_session, "Кузнецов Дмитрий Николаевичь", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Кузнецов Дмитри Николаевич"), session=db_session
    )
    assert [c["profile_id"] for c in result["candidates"]] == [closest, further]


@pytest.mark.asyncio
async def test_search_finds_a_curator_stored_with_initials(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(db_session, "Бойко Ю.А.", [roles[CURATOR_ROLE]])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Бойко Юлия Андреевна"), session=db_session
    )
    assert [c["profile_id"] for c in result["candidates"]] == [profile_id]


@pytest.mark.asyncio
async def test_search_returns_both_namesakes_behind_one_abbreviation(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(db_session, "Бойко Ю.А.", [roles[CURATOR_ROLE]])
    await _make_profile(db_session, "Бойко Юлия Андреевна", [roles[CURATOR_ROLE]])
    await db_session.commit()
    db_session.expire_all()

    result = await login_search(
        LoginSearchIn(full_name="Бойко Юлия Андреевна"), session=db_session
    )
    assert len(result["candidates"]) == 2


@pytest.mark.asyncio
async def test_bind_refuses_a_messenger_id_held_by_another_profile(db_session):
    roles = await _seed_roles(db_session)
    first = await _make_profile(
        db_session, "Первый Профиль Иванович", [roles[CURATOR_ROLE]]
    )
    second = await _make_profile(
        db_session, "Второй Профиль Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()

    assert (
        await login_bind(LoginBindIn(profile_id=first, user_id=500), session=db_session)
    )["status"] == "ok"
    result = await login_bind(
        LoginBindIn(profile_id=second, user_id=500), session=db_session
    )
    assert result["status"] == "conflict"
    assert result["reason"] == "messenger_id_in_use"


@pytest.mark.asyncio
async def test_bind_maps_a_lost_unique_index_race_to_conflict(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()

    original_flush = db_session.flush
    calls = {"n": 0}

    async def flush_racing(*args, **kwargs):

        calls["n"] += 1
        if calls["n"] == 1:
            raise IntegrityError("INSERT", {}, Exception("duplicate key: max_user_id"))
        return await original_flush(*args, **kwargs)

    db_session.flush = flush_racing
    try:
        result = await login_bind(
            LoginBindIn(profile_id=profile_id, user_id=600), session=db_session
        )
    finally:
        db_session.flush = original_flush

    assert result["status"] == "conflict"
    assert result["reason"] == "messenger_id_in_use"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.max_user_id is None


#


@pytest.mark.asyncio
async def test_successful_bind_is_journaled(db_session, fake_logger):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()

    await login_bind(
        LoginBindIn(profile_id=profile_id, user_id=555), session=db_session
    )

    entry = next(a for a in fake_logger.actions() if a["action"] == "login_bind")
    assert entry["entity_type"] == "profile"
    assert entry["entity_id"] == profile_id
    assert entry["actor_name"] == "max:555"
    assert entry["details_json"] == {
        "channel": "max",
        "messenger_user_id": 555,
        "profile_id": profile_id,
        "status": "ok",
        "reason": "",
    }


@pytest.mark.asyncio
async def test_refused_bind_is_journaled_with_its_reason(db_session, fake_logger):
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session, "Занятый Профиль", [roles[CURATOR_ROLE]], max_user_id=300
    )
    target_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    await db_session.commit()

    await login_bind(LoginBindIn(profile_id=target_id, user_id=300), session=db_session)

    entry = next(a for a in fake_logger.actions() if a["action"] == "login_bind")
    assert entry["details_json"]["status"] == "conflict"
    assert entry["details_json"]["reason"] == "messenger_id_in_use"


@pytest.mark.asyncio
async def test_bind_against_a_missing_profile_is_journaled(db_session, fake_logger):
    await _seed_roles(db_session)
    await login_bind(LoginBindIn(profile_id=9999, user_id=777), session=db_session)

    entry = next(a for a in fake_logger.actions() if a["action"] == "login_bind")
    assert entry["entity_id"] == 9999
    assert entry["actor_name"] == "max:777"
    assert entry["details_json"]["status"] == "not_found"


@pytest.mark.asyncio
async def test_internal_roles_catalog_lists_seeded_roles(db_session):
    await _seed_roles(db_session)

    payload = await list_roles(session=db_session)

    codes = {item["code"] for item in payload["items"]}
    assert CURATOR_ROLE in codes
    assert STUDENT_ROLE in codes
    role = next(item for item in payload["items"] if item["code"] == CURATOR_ROLE)
    # Наружу отдаются только идентификатор и подписи — прав здесь нет.
    assert set(role) == {"id", "code", "name", "description"}
