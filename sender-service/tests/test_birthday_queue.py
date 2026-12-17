from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
import hashlib

import httpx
import pytest
from sqlalchemy import func, select

from src.db.models import BirthdayDelivery, BirthdayMedia, BirthdaySchedule, CallbackReply, Conversation
from src.services.birthday_queue import BirthdayQueue, birthday_on, greeting, next_morning
from src.services.max_client import MaxApiError
from src.services.users_client import UsersClient, UsersServiceError

DUE = datetime(2026, 10, 22, 5, tzinfo=UTC)  #08:00 Europe/Moscow
CARD = b"\x89PNG\r\n\x1a\nfixture"
PERSON = {"profile_id": 17, "first_name": "Анна", "last_name": "Иванова", "birth_date": "2002-10-22",
    "birthday_greetings_enabled": True, "study_group_id": 12, "study_group_name": "TEST-01-26",
    "max_user_id": 1234, "max_first_name": "Аня", "max_last_name": "Иванова"}


class Users:
    def __init__(self, rows=None):
        self.rows, self.calls, self.error = deepcopy(rows if rows is not None else [PERSON]), [], None

    async def birthday_candidates(self, on, profile_id=None):
        self.calls.append((on, profile_id))
        if self.error:
            raise self.error
        return deepcopy([r for r in self.rows if profile_id is None or r["profile_id"] == profile_id])


class Maximum:
    def __init__(self):
        self.calls, self.uploads, self.error, self.upload_error = [], [], None, None
        self.response = [{"message": {"body": {"mid": "birthday-mid"}}}]

    async def upload_media(self, kind, **kwargs):
        self.uploads.append((kind, kwargs))
        if self.upload_error:
            raise self.upload_error
        return {"photos": {"1": {"token": "uploaded-card"}}}

    async def send_with_attachment_retry(self, target, text, attachments=None):
        assert set(target) == {"chat_id"}  # A personal fallback fails the test.
        self.calls.append((target, text, attachments))
        if self.error:
            raise self.error
        return self.response


async def setup(session, tmp_path, *, rows=None, cache=True, schedule=True):
    path = tmp_path/"card.png"
    path.write_bytes(CARD)
    users, maximum = Users(rows), Maximum()
    chat = Conversation(name="Study group", max_chat_id="-321", channel="max", study_group_id=12,
        chat_type="chat", is_active=True, bot_status="active")
    session.add(chat)
    if schedule:
        session.add(BirthdaySchedule(id=1, enabled=True, first_due_at=DUE))
    if cache:
        session.add(BirthdayMedia(bot_id=99, sha256=hashlib.sha256(CARD).hexdigest(), token="cached-card", ready_at=DUE))
    await session.commit()
    q = BirthdayQueue(session, users, maximum, card_path=path, bot_id=99, enabled=True)
    return q, users, maximum, chat


@pytest.mark.asyncio
async def test_happy_group_delivery_reuses_card_and_survives_repeated_ticks(db_session, tmp_path):
    q, users, maximum, _ = await setup(db_session, tmp_path)
    await q.tick(now=DUE)
    await q.tick(now=DUE+timedelta(minutes=1))
    assert len(maximum.calls) == 1 and maximum.uploads == []
    assert maximum.calls[0][0] == {"chat_id": "-321"}
    assert maximum.calls[0][2] == [{"type": "image", "payload": {"token": "cached-card"}}]
    assert "Анна Иванова" in maximum.calls[0][1]
    assert '<a href="max://user/1234">Аня Иванова</a>' in maximum.calls[0][1]
    assert maximum.calls[0][1].splitlines()[0] == '🎉 Анна Иванова <a href="max://user/1234">Аня Иванова</a>, с днём рождения! 🎂'
    assert users.calls.count((DUE.date(), 17)) == 1
    row = await db_session.scalar(select(BirthdayDelivery))
    assert row.status == "sent" and row.message_ids == ["birthday-mid"] and row.attempts == 1
    assert await db_session.scalar(select(func.count()).select_from(CallbackReply)) == 0


@pytest.mark.parametrize("now,expected", [
    (DUE-timedelta(seconds=1), DUE), (DUE, DUE+timedelta(days=1)),
    (DUE+timedelta(hours=4), DUE+timedelta(days=1)),
    (datetime(2026,12,31,23,tzinfo=UTC), datetime(2027,1,1,5,tzinfo=UTC))])
def test_next_morning_is_always_strictly_future_moscow(now, expected):
    assert next_morning(now) == expected


@pytest.mark.asyncio
async def test_first_enable_at08_does_not_send_existing_day(db_session, tmp_path):
    q, users, maximum, _ = await setup(db_session, tmp_path, schedule=False)
    result = await q.tick(now=DUE)
    assert result["first_due_at"] == (DUE+timedelta(days=1)).isoformat()
    assert users.calls == [] and maximum.calls == []


@pytest.mark.asyncio
async def test_disabled_then_reenabled_respects_future_first_even_with_pending_job(db_session, tmp_path):
    q, _, maximum, _ = await setup(db_session, tmp_path)
    await q.plan(DUE)
    q.enabled = False
    await q.tick(now=DUE+timedelta(seconds=1))
    q.enabled = True
    await q.tick(now=DUE+timedelta(seconds=2))
    assert maximum.calls == []


@pytest.mark.parametrize("offset,sends,status", [(-1,0,None), (3599,1,"sent"), (3600,0,None), (7200,0,None)])
@pytest.mark.asyncio
async def test_exact_one_hour_recovery_window(db_session, tmp_path, offset, sends, status):
    q, _, maximum, _ = await setup(db_session, tmp_path)
    await q.tick(now=DUE+timedelta(seconds=offset))
    assert len(maximum.calls) == sends
    row = await db_session.scalar(select(BirthdayDelivery))
    assert (row.status if row else None) == status


@pytest.mark.parametrize("born,on,result", [
    ("2000-02-29",date(2027,2,28),True), ("2000-02-29",date(2028,2,28),False),
    ("2000-02-29",date(2028,2,29),True), ("2000-02-29",date(2027,3,1),False),
    ("bad",date(2027,2,28),False), (None,date(2027,2,28),False),
    ("2030-10-22",date(2026,10,22),False)])
def test_anniversary_and_leap_day_policy(born,on,result):
    assert birthday_on(born,on) is result


@pytest.mark.parametrize("change", [
    {"birthday_greetings_enabled":False}, {"is_active":False}, {"verified_student":False},
    {"birth_date":None}, {"birth_date":"bad"}, {"birth_date":"2002-10-23"},
    {"profile_id":True}, {"first_name":""}, {"first_name":"bad\x00name"}])
@pytest.mark.asyncio
async def test_ineligible_candidates_create_no_jobs(db_session,tmp_path,change):
    q,_,maximum,_ = await setup(db_session,tmp_path,rows=[{**PERSON,**change}])
    await q.tick(now=DUE)
    assert maximum.calls == []
    assert await db_session.scalar(select(func.count()).select_from(BirthdayDelivery)) == 0


@pytest.mark.parametrize("change", [{"channel":"telegram"},{"chat_type":"dialog"},{"chat_type":"channel"},
    {"chat_type":""},{"is_active":False},{"bot_status":"removed"},{"study_group_id":13},{"max_chat_id":"--1"}])
@pytest.mark.asyncio
async def test_only_confirmed_max_study_group_chats_are_targets(db_session,tmp_path,change):
    q,_,maximum,chat = await setup(db_session,tmp_path)
    for key,value in change.items():setattr(chat,key,value)
    await db_session.commit()
    await q.tick(now=DUE)
    assert maximum.calls == []


@pytest.mark.asyncio
async def test_multigroup_and_repeated_input_are_deduplicated_by_external_chat(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path,rows=[PERSON,PERSON,{**PERSON,"study_group_id":13}])
    db_session.add(Conversation(name="Second",max_chat_id="-322",channel="max",study_group_id=13,
        chat_type="chat",is_active=True,bot_status="active"))
    await db_session.commit()
    await q.tick(now=DUE)
    await q.tick(now=DUE+timedelta(seconds=30))
    assert sorted(c[0]["chat_id"] for c in maximum.calls) == ["-321","-322"]


@pytest.mark.asyncio
async def test_optout_after_planning_cancels_pending_message(db_session,tmp_path):
    q,users,maximum,_ = await setup(db_session,tmp_path)
    await q.plan(DUE)
    users.rows[0]["birthday_greetings_enabled"] = False
    row = await db_session.scalar(select(BirthdayDelivery))
    await q.deliver(row.id,now=DUE)
    assert row.status == "skipped" and maximum.calls == []


@pytest.mark.asyncio
async def test_missing_or_moved_binding_after_planning_cancels_target(db_session,tmp_path):
    q,_,maximum,chat = await setup(db_session,tmp_path)
    await q.plan(DUE)
    chat.study_group_id = 99
    await db_session.commit()
    row = await db_session.scalar(select(BirthdayDelivery))
    await q.deliver(row.id,now=DUE)
    assert row.status == "skipped" and maximum.calls == []


@pytest.mark.parametrize("error", [httpx.ReadTimeout("lost acknowledgement"),httpx.WriteTimeout("partial body"),MaxApiError("bot-service502")])
@pytest.mark.asyncio
async def test_ambiguous_outcome_is_never_replayed(db_session,tmp_path,error):
    q,_,maximum,_ = await setup(db_session,tmp_path)
    maximum.error = error
    await q.tick(now=DUE)
    await q.tick(now=DUE+timedelta(minutes=15))
    row = await db_session.scalar(select(BirthdayDelivery))
    assert row.status == "send_unknown" and len(maximum.calls) == 1


@pytest.mark.asyncio
async def test_send_intent_is_committed_before_network_and_stale_intent_is_unknown(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path)
    async def interrupted(*args,**kwargs):
        # Recovery must preserve this interrupted intent. The companion
        # PostgreSQL test separately proves the committed external view.
        row = await db_session.scalar(select(BirthdayDelivery))
        assert row.status == "sending" and row.claim_token and row.attempts == 1
        raise KeyboardInterrupt("simulated process loss")
    maximum.send_with_attachment_retry = interrupted
    with pytest.raises(KeyboardInterrupt):await q.tick(now=DUE)
    await db_session.rollback()
    await q.tick(now=DUE+timedelta(minutes=11))
    row = await db_session.scalar(select(BirthdayDelivery))
    assert row.status == "send_unknown"


@pytest.mark.asyncio
async def test_definite_preconnection_failure_may_retry(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path)
    maximum.error = httpx.ConnectError("never reached bot-service")
    await q.tick(now=DUE)
    row = await db_session.scalar(select(BirthdayDelivery))
    assert row.status == "pending"
    maximum.error = None
    await q.tick(now=DUE+timedelta(minutes=1))
    assert row.status == "sent" and row.attempts == 2


@pytest.mark.asyncio
async def test_photo_upload_is_persistent_preparation_not_message_submission(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path,cache=False)
    await q.tick(now=DUE)
    assert len(maximum.uploads) == 1 and maximum.calls == []
    await q.tick(now=DUE+timedelta(seconds=6))
    assert len(maximum.uploads) == 1 and len(maximum.calls) == 1
    assert maximum.calls[0][2][0]["payload"]["token"] == "uploaded-card"


@pytest.mark.asyncio
async def test_upload_failure_retries_without_creating_untracked_message(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path,cache=False)
    maximum.upload_error = httpx.ReadTimeout("photo upload only")
    await q.tick(now=DUE)
    row = await db_session.scalar(select(BirthdayDelivery))
    assert row.status == "pending" and row.attempts == 0 and maximum.calls == []
    maximum.upload_error = None
    await q.tick(now=DUE+timedelta(minutes=1))
    await q.tick(now=DUE+timedelta(minutes=2))
    assert row.status == "sent" and len(maximum.calls) == 1


@pytest.mark.asyncio
async def test_no_unique_message_id_means_unknown(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path)
    maximum.response = {"success":True}
    await q.tick(now=DUE)
    await q.tick(now=DUE+timedelta(seconds=30))
    assert (await db_session.scalar(select(BirthdayDelivery))).status == "send_unknown"
    assert len(maximum.calls) == 1


@pytest.mark.asyncio
async def test_annual_key_blocks_corrected_day_but_allows_next_year(db_session,tmp_path):
    q,users,maximum,_ = await setup(db_session,tmp_path)
    await q.tick(now=DUE)
    users.rows[0]["birth_date"] = "2002-10-23"
    await q.tick(now=DUE+timedelta(days=1))
    assert len(maximum.calls) == 1
    users.rows[0]["birth_date"] = "2002-10-22"
    await q.tick(now=DUE.replace(year=2027))
    assert len(maximum.calls) == 2


def test_html_safety_and_official_identity_are_independent_of_max_snapshot():
    text = greeting({**PERSON,"first_name":"<Анна>","last_name":"Иванова&", "max_first_name":"Аня<&", "max_last_name":""})
    assert "&lt;Анна&gt; Иванова&amp;" in text
    assert '<a href="max://user/1234">Аня&lt;&amp;</a>' in text
    assert "<Анна>" not in text
    assert "max://" not in greeting({**PERSON,"max_user_id":None})
    without_snapshot = greeting({**PERSON,"max_first_name":"","max_last_name":""})
    assert "Анна Иванова" in without_snapshot
    assert '<a href="max://user/1234">Профиль в MAX</a>' in without_snapshot
    assert "Анна Иванова</a>" not in without_snapshot


@pytest.mark.asyncio
async def test_users_failure_is_not_an_empty_successful_plan(db_session,tmp_path):
    q,users,maximum,_ = await setup(db_session,tmp_path)
    users.error = UsersServiceError("offline")
    await q.tick(now=DUE)
    assert (await db_session.get(BirthdaySchedule,1)).last_error
    users.error = None
    await q.tick(now=DUE+timedelta(minutes=1))
    assert len(maximum.calls) == 1


@pytest.mark.asyncio
async def test_persistent_chat_spacing_is_shared_between_jobs(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path,rows=[PERSON,{**PERSON,"profile_id":18}])
    await q.tick(now=DUE)
    assert len(maximum.calls) == 1
    await q.tick(now=DUE+timedelta(milliseconds=599))
    assert len(maximum.calls) == 1
    await q.tick(now=DUE+timedelta(milliseconds=601))
    assert len(maximum.calls) == 2


@pytest.mark.asyncio
async def test_media_token_is_never_shared_between_different_bots(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path)
    q.bot_id = 100
    await q.tick(now=DUE)
    assert len(maximum.uploads) == 1 and maximum.calls == []
    await q.tick(now=DUE+timedelta(seconds=6))
    assert maximum.calls[0][2][0]["payload"]["token"] == "uploaded-card"


@pytest.mark.asyncio
async def test_real_student_with_staff_display_role_remains_eligible(db_session,tmp_path):
    q,_,maximum,_ = await setup(db_session,tmp_path,rows=[{**PERSON,"kind":"staff","role_codes":["staff_member","student"],"max_user_id":None}])
    await q.tick(now=DUE)
    assert len(maximum.calls) == 1 and "max://" not in maximum.calls[0][1]


@pytest.mark.asyncio
async def test_slow_eligibility_response_cannot_send_after_recovery_deadline(db_session,tmp_path):
    q,users,maximum,_ = await setup(db_session,tmp_path)
    await q.plan(DUE)
    current = [DUE+timedelta(minutes=59,seconds=55)]
    q.clock = lambda:current[0]
    original = users.birthday_candidates
    async def delayed(on,profile_id=None):
        result = await original(on,profile_id)
        current[0] = DUE+timedelta(hours=1,seconds=1)
        return result
    users.birthday_candidates = delayed
    row = await db_session.scalar(select(BirthdayDelivery))
    await q.deliver(row.id)
    assert row.status == "expired" and maximum.calls == []


@pytest.mark.asyncio
async def test_optout_during_photo_upload_is_rechecked_after_preparation(db_session,tmp_path):
    q,users,maximum,_ = await setup(db_session,tmp_path,cache=False)
    original = maximum.upload_media
    async def changed(kind,**kwargs):
        users.rows[0]["birthday_greetings_enabled"] = False
        return await original(kind,**kwargs)
    maximum.upload_media = changed
    await q.tick(now=DUE)
    await q.tick(now=DUE+timedelta(seconds=6))
    assert (await db_session.scalar(select(BirthdayDelivery))).status == "skipped"
    assert maximum.calls == []


@pytest.mark.asyncio
async def test_users_contract_is_authenticated_and_fails_closed():
    requests = []
    def route(request):
        requests.append(request)
        if request.url.path.endswith("/17"):return httpx.Response(404)
        return httpx.Response(200,json={"items":[PERSON]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as client:
        users = UsersClient("https://users.test","fixture-internal",client)
        assert await users.birthday_candidates(DUE.date()) == [PERSON]
        assert await users.birthday_candidates(DUE.date(),17) == []
    assert requests[0].headers["X-Internal-Token"] == "fixture-internal"
    assert requests[0].url.params["on"] == "2026-10-22"
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200,json={}))) as client:
        with pytest.raises(UsersServiceError):await UsersClient("https://users.test","x",client).birthday_candidates(DUE.date())
