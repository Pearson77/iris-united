"""Одноразовые ссылки регистрации: выдача, погашение, отзыв."""

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from src.api.routers.internal import (
    InviteRedeemIn,
    MessengerLookupIn,
    login_invite_redeem,
    profile_by_messenger,
)
from src.api.routers.invites import (
    InviteBulkCreate,
    InviteCreate,
    create_invite,
    create_invites_bulk,
    list_invites,
    revoke_invite,
)
from src.config import Settings
from src.db.models import CURATOR_ROLE, STUDENT_ROLE, RegistrationInvite
from src.repositories.invite_repository import InviteRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.services.auth_service import VerifiedIdentity
from src.services.invite_service import (
    expires_at_for,
    new_token,
    resolve_bot_usernames,
    token_hash,
)
from src.services.policy import build_context

SETTINGS = Settings(
    _env_file=None, TELEGRAM_BOT_USERNAME="iris_bot", MAX_BOT_USERNAME="iris_max"
)

ADMIN = VerifiedIdentity(
    user_id=1,
    username="admin",
    roles=["admin"],
    highest_role="admin",
    permissions=["accounts.manage.global"],
)


@pytest.mark.asyncio
async def test_missing_bot_names_are_loaded_from_authorized_bot_profiles():
    settings = Settings(
        _env_file=None,
        TELEGRAM_BOT_USERNAME="@from_env",
        MAX_BOT_USERNAME="",
        BOT_SERVICE_INTERNAL_URL="http://bot-service:8020",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://bot-service:8020/health"
        return httpx.Response(
            200,
            json={
                "channels": {
                    "telegram": {"bot_username": "ignored_remote"},
                    "max": {"bot_username": "@from_max_me"},
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        usernames = await resolve_bot_usernames(settings, client=client)

    assert usernames == {"telegram": "from_env", "max": "from_max_me"}


def _admin_context():
    """Права глобального управления учётными записями без загрузки из базы."""
    return build_context({"accounts.manage.global"}, None, profile_id=ADMIN.user_id)


async def _seed_roles(session) -> dict[str, int]:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    await session.commit()
    return {
        CURATOR_ROLE: (await roles.get_by_code(CURATOR_ROLE)).id,
        STUDENT_ROLE: (await roles.get_by_code(STUDENT_ROLE)).id,
    }


async def _make_profile(session, full_name, role_ids, **kwargs) -> int:
    repo = ProfileRepository(session)
    profile = await repo.create(full_name=full_name, **kwargs)
    await repo.set_roles(profile, role_ids)
    await session.commit()
    return profile.id


async def _issue(session, profile_id: int, ttl_hours: int = 24) -> dict:
    return await create_invite(
        InviteCreate(profile_id=profile_id, ttl_hours=ttl_hours),
        session=session,
        identity=ADMIN,
        context=_admin_context(),
        settings=SETTINGS,
    )


@pytest.mark.asyncio
async def test_created_invite_returns_a_token_and_bot_links(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )

    invite = await _issue(db_session, profile_id)

    assert invite["status"] == "active"
    assert invite["profile_id"] == profile_id
    token = invite["token"]
    assert token
    assert invite["links"] == {
        "telegram": f"https://t.me/iris_bot?start={token}",
        "max": f"https://max.ru/iris_max?start={token}",
    }


@pytest.mark.asyncio
async def test_the_token_itself_is_never_stored(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )

    invite = await _issue(db_session, profile_id)

    stored = await InviteRepository(db_session).get_by_id(invite["id"])
    assert stored.token_hash == token_hash(invite["token"])
    assert invite["token"] not in stored.token_hash


@pytest.mark.asyncio
async def test_redeem_locks_only_the_invite_row_on_postgresql():
    """Joined-профили нельзя включать в FOR UPDATE после LEFT JOIN."""

    class ScalarResult:
        @staticmethod
        def scalar_one_or_none():
            return None

    class CapturingSession:
        statement = None

        async def execute(self, statement):
            self.statement = statement
            return ScalarResult()

    session = CapturingSession()
    await InviteRepository(session).lock_by_token_hash("a" * 64)

    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "LEFT OUTER JOIN" in sql
    assert "FOR UPDATE OF registration_invites" in sql


@pytest.mark.asyncio
async def test_a_new_invite_revokes_the_previous_one(db_session):
    """Иначе «выдать заново» оставляло бы старую ссылку рабочей и неотзываемой."""
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )

    first = await _issue(db_session, profile_id)
    await _issue(db_session, profile_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=first["token"], user_id=555), session=db_session
    )
    assert result["status"] == "revoked"


@pytest.mark.asyncio
async def test_redeem_binds_the_messenger_account(db_session):
    roles = await _seed_roles(db_session)
    repo = ProfileRepository(db_session)
    profile = await repo.create(
        full_name="Иванов Иван Иванович",
        first_name="Иван",
        patronymic="Иванович",
        personal_folder_url="https://cloud.example/s/abc",
    )
    await repo.set_roles(profile, [roles[CURATOR_ROLE]])
    await db_session.commit()
    invite = await _issue(db_session, profile.id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], channel="telegram", user_id=777),
        session=db_session,
    )

    assert result["status"] == "ok"
    assert result["profile_id"] == profile.id
    assert result["is_student"] is False
    assert result["profile"]["personal_folder_url"] == "https://cloud.example/s/abc"
    refreshed = await ProfileRepository(db_session).get_by_id(profile.id)
    assert refreshed.telegram_user_id == 777
    assert refreshed.max_user_id is None


@pytest.mark.asyncio
async def test_redeem_marks_a_student_so_the_bot_starts_the_survey(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Студент Один Одинович", [roles[STUDENT_ROLE]]
    )
    invite = await _issue(db_session, profile_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=42), session=db_session
    )

    assert result["status"] == "ok"
    assert result["is_student"] is True


@pytest.mark.asyncio
async def test_redeem_does_not_start_survey_for_employee_with_student_role(db_session):
    """Служебная роль переводит бывшего студента в сценарий сотрудника."""
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session,
        "Сотрудник Бывший Студент",
        [roles[STUDENT_ROLE], roles[CURATOR_ROLE]],
    )
    invite = await _issue(db_session, profile_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=44), session=db_session
    )
    lookup = await profile_by_messenger(
        MessengerLookupIn(user_id=44), session=db_session
    )

    assert result["status"] == "ok"
    assert result["is_student"] is False
    assert lookup["profile"]["is_student"] is False


@pytest.mark.asyncio
async def test_a_student_profile_is_bound_without_the_role_check_of_manual_login(
    db_session,
):
    """Ручной вход требует нажатой кнопки «Студент»; в ссылке профиль уже назван."""
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Студент Два Двоевич", [roles[STUDENT_ROLE]]
    )
    invite = await _issue(db_session, profile_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=43), session=db_session
    )

    assert result["status"] == "ok"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.max_user_id == 43


@pytest.mark.asyncio
async def test_the_link_works_exactly_once(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    invite = await _issue(db_session, profile_id)

    first = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=555), session=db_session
    )
    assert first["status"] == "ok"

    again = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=556), session=db_session
    )
    assert again["status"] == "used"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.max_user_id == 555


@pytest.mark.asyncio
async def test_an_expired_link_is_refused(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    token = new_token()
    db_session.add(
        RegistrationInvite(
            token_hash=token_hash(token),
            profile_id=profile_id,
            created_by_id=None,
            expires_at=expires_at_for(-1),
        )
    )
    await db_session.commit()

    result = await login_invite_redeem(
        InviteRedeemIn(token=token, user_id=555), session=db_session
    )

    assert result["status"] == "expired"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.max_user_id is None


@pytest.mark.asyncio
async def test_an_unknown_token_is_not_found(db_session):
    await _seed_roles(db_session)
    result = await login_invite_redeem(
        InviteRedeemIn(token=new_token(), user_id=555), session=db_session
    )
    assert result["status"] == "not_found"


@pytest.mark.asyncio
async def test_garbage_after_start_is_not_looked_up(db_session):
    """`/start` приносит любой текст — искать его хеш среди выдач незачем."""
    await _seed_roles(db_session)
    result = await login_invite_redeem(
        InviteRedeemIn(token="привет", user_id=555), session=db_session
    )
    assert result["status"] == "not_found"


@pytest.mark.asyncio
async def test_a_link_opened_by_an_already_registered_account_conflicts(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session, "Чужой Профиль Иванович", [roles[CURATOR_ROLE]], max_user_id=555
    )
    target_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    invite = await _issue(db_session, target_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=555), session=db_session
    )

    assert result["status"] == "conflict"
    refreshed = await ProfileRepository(db_session).get_by_id(target_id)
    assert refreshed.max_user_id is None


@pytest.mark.asyncio
async def test_a_link_to_an_already_bound_profile_conflicts(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], max_user_id=100
    )
    invite = await _issue(db_session, profile_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=200), session=db_session
    )

    assert result["status"] == "conflict"


@pytest.mark.asyncio
async def test_a_link_to_a_max_bound_profile_still_works_for_telegram(db_session):
    """Привязка каналов раздельная: MAX-регистрация не закрывает Telegram."""
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]], max_user_id=100
    )
    invite = await _issue(db_session, profile_id)

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], channel="telegram", user_id=200),
        session=db_session,
    )

    assert result["status"] == "ok"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.telegram_user_id == 200
    assert refreshed.max_user_id == 100


@pytest.mark.asyncio
async def test_a_revoked_link_stops_working(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    invite = await _issue(db_session, profile_id)

    revoked = await revoke_invite(
        invite["id"], session=db_session, identity=ADMIN, context=_admin_context()
    )
    assert revoked["status"] == "revoked"

    result = await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=555), session=db_session
    )
    assert result["status"] == "revoked"


@pytest.mark.asyncio
async def test_a_used_link_cannot_be_revoked(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )
    invite = await _issue(db_session, profile_id)
    await login_invite_redeem(
        InviteRedeemIn(token=invite["token"], user_id=555), session=db_session
    )

    with pytest.raises(HTTPException) as exc:
        await revoke_invite(
            invite["id"], session=db_session, identity=ADMIN, context=_admin_context()
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_an_inactive_profile_gets_no_link(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Уволенный Сотрудник", [roles[CURATOR_ROLE]], is_active=False
    )

    with pytest.raises(HTTPException) as exc:
        await _issue(db_session, profile_id)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_bulk_issues_links_and_reports_what_it_skipped(db_session):
    roles = await _seed_roles(db_session)
    first = await _make_profile(db_session, "Студент Один", [roles[STUDENT_ROLE]])
    second = await _make_profile(db_session, "Студент Два", [roles[STUDENT_ROLE]])
    disabled = await _make_profile(
        db_session, "Студент Три", [roles[STUDENT_ROLE]], is_active=False
    )

    result = await create_invites_bulk(
        InviteBulkCreate(profile_ids=[first, second, disabled, 9999], ttl_hours=1),
        session=db_session,
        identity=ADMIN,
        context=_admin_context(),
        settings=SETTINGS,
    )

    assert [item["profile_id"] for item in result["items"]] == [first, second]
    assert result["skipped"] == [
        {"profile_id": disabled, "full_name": "Студент Три", "reason": "inactive"},
        {"profile_id": 9999, "full_name": "", "reason": "not_found"},
    ]


@pytest.mark.asyncio
async def test_the_registry_hides_tokens_and_filters_by_status(db_session):
    roles = await _seed_roles(db_session)
    used_by = await _make_profile(db_session, "Студент Один", [roles[STUDENT_ROLE]])
    active_for = await _make_profile(db_session, "Студент Два", [roles[STUDENT_ROLE]])
    spent = await _issue(db_session, used_by)
    await _issue(db_session, active_for)
    await login_invite_redeem(
        InviteRedeemIn(token=spent["token"], user_id=555), session=db_session
    )

    # Значения по умолчанию у параметров запроса — объекты `Query`, поэтому при
    # прямом вызове функции их передаём явно, как это сделал бы FastAPI.
    everything = await list_invites(
        invite_status=None, limit=200, session=db_session, context=_admin_context()
    )
    assert len(everything["items"]) == 2
    assert all(item["token"] == "" for item in everything["items"])
    assert all(item["links"] == {} for item in everything["items"])

    used = await list_invites(
        invite_status="used", limit=200, session=db_session, context=_admin_context()
    )
    assert [item["profile_id"] for item in used["items"]] == [used_by]
    assert used["items"][0]["used_channel"] == "max"
