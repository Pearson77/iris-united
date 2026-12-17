"""Independent adversarial checks for optional group chat + personal delivery.

No network or production state: isolated SQLite and recording messenger clients.
The users stub deliberately models broader legacy resolution for ordinary
groups/people. all_students is intrinsically restricted to active verified
educational enrollments, as in users-service, even without students_only.
"""
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from src.db.models import BroadcastButtonResponse, CHAT_BOT_ACTIVE, Conversation
from src.repositories.broadcast_recurrence_repository import BroadcastRecurrenceRepository
from src.services.callback_handler import CallbackHandler
from src.services.channels import ChannelRegistry
from src.services.recurrence_service import RecurrenceService
from src.services.template_engine import TemplateEngine
from tests.conftest import FakeUsersClient, make_broadcast_service


class GroupUsers(FakeUsersClient):
    def __init__(self, session):
        super().__init__(session)
        self.resolve_calls = []

    def student(self, pid, gid, *, max_id=None, tg_id=None, active=True, roles=None,
                education_allowed=None):
        row = self.add_recipient(pid, f"Студент {pid}", max_user_id=max_id,
                                 telegram_user_id=tg_id, study_group_id=gid,
                                 study_group_chat_link=f"https://max.ru/group/{gid}")
        role_codes = roles if roles is not None else ["student"]
        row.update(kind="student", active=active, roles=role_codes,
                   broadcast_education_allowed=(bool(set(role_codes) & {"student", "student_curator"})
                                                if education_allowed is None else education_allowed))
        return row

    async def resolve_audience(self, items, actor_id=None, *, system_context=False,
                               students_only=False):
        self.resolve_calls.append((actor_id, deepcopy(items), students_only))
        selected = {}
        for item in items:
            for row in self.extra:
                chosen = (item["type"] in ("all_students", "all_employees")
                          or (item["type"] == "study_group" and row["study_group_id"] in item["ids"])
                          or (item["type"] == "person" and row["profile_id"] in item["ids"]))
                eligible_student = (row["active"] and bool(row["roles"])
                                    and row["broadcast_education_allowed"]
                                    and row["study_group_id"] in self.study_groups)
                if chosen and (not (students_only or item["type"] == "all_students") or eligible_student):
                    selected[row["profile_id"]] = row
        rows = list(selected.values())
        deliverable = sum(r["max_user_id"] is not None or r["telegram_user_id"] is not None for r in rows)
        return {"recipients": rows, "summary": {"total": len(rows), "deliverable": deliverable,
                                                "undeliverable": len(rows) - deliverable}}

    async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
        attr = "telegram_user_id" if channel == "telegram" else "max_user_id"
        return next((row for row in self.extra if row.get(attr) == user_id), None)


class Recorder:
    def __init__(self, channel):
        self.channel, self.calls, self.edited, self.deleted, self.answers = channel, [], [], [], []


    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.calls.append(dict(target=target, text=text, keyboard=keyboard, attachments=attachments))
        address = target.get("chat_id", target.get("user_id"))
        return {"body": {"mid": f"{self.channel}:{address}:{len(self.calls)}"}}

    async def edit_message(self, message_id, text, attachments=None, keyboard=None, **kwargs):
        self.edited.append(dict(message_id=message_id, text=text, chat_id=kwargs.get("chat_id")))
        return {"ok": True}

    async def delete_message(self, message_id, **kwargs):
        self.deleted.append(dict(message_id=message_id, chat_id=kwargs.get("chat_id")))
        return {"ok": True}

    async def answer_callback(self, callback_id, **kwargs):
        self.answers.append((callback_id, kwargs))


class Scheduler:
    configured = True
    async def enqueue(self, broadcast_id, *, eta=None):
        return f"independent:{broadcast_id}"
    async def revoke(self, task_id):
        pass
    def owns(self, task_id):
        return bool(task_id)


class RecordingActions:
    def __init__(self):
        self.rows = []
    async def record(self, **kwargs):
        self.rows.append(kwargs)


async def setup(session, *, same_address=False):
    users = GroupUsers(session)
    users.add_study_group(10, "Группа 10")
    users.add_study_group(20, "Группа 20")
    max_client, tg_client = Recorder("max"), Recorder("telegram")
    service = make_broadcast_service(session, max_client, users_client=users,
                                    channels=ChannelRegistry.build(max_client, tg_client))
    chats = []
    for channel, gid, address in [("max", 10, "-100"), ("telegram", 10, "-100" if same_address else "-200"),
                                 ("max", 20, "-300")]:
        chat = Conversation(name=f"{channel}:{gid}", title=f"{channel}:{gid}", channel=channel,
                            max_chat_id=address, study_group_id=gid, study_group_title=f"Группа {gid}",
                            is_active=True, bot_status=CHAT_BOT_ACTIVE)
        session.add(chat)
        chats.append(chat)
    await session.flush()
    return service, users, max_client, tg_client, chats


async def create(service, chats, *, enabled=True, targets=None, **kwargs):
    return await service.create(title="Independent group check", content="Встреча {full_name}",
                                scheduled_at=None, target_type="conversation", target_ids=[c.id for c in chats],
                                targets=targets, buttons=kwargs.pop("buttons", []), created_by="owner",
                                created_by_id=185, email_enabled=False,
                                group_chat_personal_messages=enabled, **kwargs)


@pytest.mark.asyncio
async def test_independent_dual_chat_same_group_has_one_person_plan_and_both_channels(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101, tg_id=201)
    users.student(2, 20, max_id=102)
    result = await create(service, chats[:2])
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 3
    assert plan["summary"]["employee_total"] == 1
    assert plan["summary"]["conversation_total"] == 2
    assert [r["recipient_profile_id"] for r in plan["items"] if r["recipient_type"] != "conversation"] == [1]
    sent = await service.send(db_session, result["id"])
    assert sent == {"sent": 3, "failed": 0, "total": 3}
    assert {tuple(c["target"].items()) for c in maxc.calls} == {(("chat_id", "-100"),), (("user_id", 101),)}
    assert {tuple(c["target"].items()) for c in tgc.calls} == {(("chat_id", "-200"),), (("user_id", 201),)}
    logs = await service.logs(result["id"])
    assert len(logs) == 4
    assert {r["recipient_profile_id"] for r in logs if not r["recipient_chat_id"]} == {1}


@pytest.mark.asyncio
async def test_independent_many_groups_and_missing_messengers_count_logical_recipients(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    users.student(2, 20, tg_id=202)
    users.student(3, 20)
    result = await create(service, chats)
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 5
    assert {r["recipient_profile_id"] for r in plan["items"] if r["recipient_profile_id"]} == {1, 2}
    await service.send(db_session, result["id"])
    assert len(maxc.calls) == 3 and len(tgc.calls) == 2


@pytest.mark.asyncio
async def test_independent_flag_false_preserves_original_chat_only(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101, tg_id=201)
    result = await create(service, chats[:2], enabled=False)
    assert not (await service.get(result["id"]))["group_chat_personal_messages"]
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 2
    assert plan["summary"]["employee_total"] == 0
    assert all(not call[2] for call in users.resolve_calls)
    await service.send(db_session, result["id"])
    assert all("chat_id" in call["target"] for call in maxc.calls + tgc.calls)


@pytest.mark.asyncio
async def test_independent_no_group_link_never_expands_unrelated_students(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    chats[0].study_group_id = None
    users.student(1, 10, max_id=101)
    result = await create(service, chats[:1])
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 1
    assert plan["summary"]["employee_total"] == 0
    assert not any(call[2] for call in users.resolve_calls)


@pytest.mark.asyncio
async def test_independent_derived_scope_and_student_filter_are_explicit(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    users.student(2, 10, max_id=102, active=False)
    users.student(3, 10, max_id=103, roles=["staff"])
    users.student(4, 10, max_id=104, roles=["student", "curator"])
    result = await create(service, chats[:2])
    plan = await service.delivery_plan(result["id"])
    assert {r["recipient_profile_id"] for r in plan["items"] if r["recipient_profile_id"]} == {1, 4}
    assert (185, [{"type": "study_group", "ids": [10]}], True) in users.resolve_calls
    assert (185, [{"type": "study_group", "ids": [10]}]) in users.audience_checks


@pytest.mark.asyncio
async def test_independent_group_outside_personal_scope_refused_before_any_send(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    users.audience_violations = ["Группа 10"]
    with pytest.raises(ValueError, match="области доступа"):
        await create(service, chats[:2])
    assert maxc.calls == tgc.calls == []


@pytest.mark.asyncio
async def test_independent_missing_author_refused_for_derived_students(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    with pytest.raises(ValueError, match="автора"):
        await service.create(title="No owner", content="Hello", scheduled_at=None,
                             target_type="conversation", target_ids=[chats[0].id], buttons=[],
                             created_by="unknown", group_chat_personal_messages=True, email_enabled=False)


@pytest.mark.asyncio
async def test_independent_preview_and_saved_queue_have_same_names_and_totals(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    for n in range(1, 34):
        users.student(n, 10, max_id=100 + n)
    preview = await service.preview_audience("conversation", [c.id for c in chats[:2]],
                                            actor_id=185, group_chat_personal_messages=True)
    result = await create(service, chats[:2])
    plan = await service.delivery_plan(result["id"])
    assert preview["summary"]["total"] == plan["summary"]["total"] == 35
    assert {r["full_name"] for r in preview["sample"]} == {r["recipient_name"] for r in plan["items"]}
    assert len(preview["sample"]) == 35  # Names must not stop at old 25-row sample.


@pytest.mark.asyncio
async def test_independent_explicit_person_and_group_expansion_dedup(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101, tg_id=201)
    result = await create(service, chats[:2], targets=[{"type": "conversation", "ids": [c.id for c in chats[:2]]},
                                                     {"type": "person", "ids": [1]}])
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 3
    assert len({r["recipient_key"] for r in plan["items"]}) == 3


@pytest.mark.asyncio
async def test_independent_excel_chat_rows_keep_distinct_dm_versions_without_cross_channel_duplicates(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    targets = [{"type": "conversation", "ids": [chat.id], "source_row_number": rn,
                "recipient_variables": {"topic": value}}
               for rn, value in [(8, "Первый"), (12, "Второй")] for chat in chats[:2]]
    result = await create(service, [], targets=targets)
    plan = await service.delivery_plan(result["id"])
    personal = [r for r in plan["items"] if r["recipient_profile_id"]]
    assert len(personal) == 2 and plan["summary"]["total"] == 6
    stored = await service.broadcast_repo.list_delivery_plans(result["id"])
    assert {r.source_row_number: r.recipient_meta["custom_variables"] for r in stored if r.recipient_profile_id} == {
        8: {"topic": "Первый"}, 12: {"topic": "Второй"}}


@pytest.mark.asyncio
async def test_independent_conflicting_same_excel_row_refused(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    targets = [{"type": "conversation", "ids": [chat.id], "source_row_number": 8,
                "recipient_variables": {"topic": value}} for chat, value in zip(chats[:2], ["A", "B"])]
    with pytest.raises(ValueError, match="разные значения"):
        await create(service, [], targets=targets)
    assert maxc.calls == tgc.calls == []


@pytest.mark.asyncio
async def test_independent_toggle_update_rebuilds_same_single_plan(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    result = await create(service, chats[:2], enabled=False)
    await service.update(broadcast_id=result["id"], group_chat_personal_messages=True, actor_id=185)
    assert (await service.delivery_plan(result["id"]))["summary"]["total"] == 3
    await service.update(broadcast_id=result["id"], group_chat_personal_messages=False, actor_id=185)
    assert (await service.delivery_plan(result["id"]))["summary"]["total"] == 2


@pytest.mark.asyncio
async def test_independent_duplicate_preserves_option_and_rechecks_new_creator(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    result = await create(service, chats[:2])
    duplicate = await service.duplicate(result["id"], created_by="new actor", created_by_id=777)
    copied = await service.get(duplicate["id"])
    assert copied["group_chat_personal_messages"] is True
    assert (await service.delivery_plan(duplicate["id"]))["summary"]["total"] == 3
    assert (777, [{"type": "study_group", "ids": [10]}], True) in users.resolve_calls


@pytest.mark.asyncio
async def test_independent_queue_lists_chats_and_students_with_same_status(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    service.scheduler = Scheduler()
    users.student(1, 10, max_id=101)
    result = await create(service, chats[:2])
    await service.queue_send(result["id"], actor_id=185)
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 3
    assert plan["summary"]["status_counts"] == {"queued": 3}
    listing = await service.list()
    saved = next(row for row in listing["items"] if row["id"] == result["id"])
    assert saved["target_count"] == 3


@pytest.mark.asyncio
async def test_independent_sent_edit_and_revoke_preserve_all_channels_and_addresses(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101, tg_id=201)
    result = await create(service, chats[:2])
    await service.send(db_session, result["id"])
    edited = await service.edit_sent_message(broadcast_id=result["id"], content="Уточнение {full_name}", actor_id=185)
    assert edited == {"updated": 4, "failed": 0}
    assert len(maxc.edited) == len(tgc.edited) == 2
    assert {r["chat_id"] for r in tgc.edited} == {"-200", 201}
    revoked = await service.revoke_sent_messages(broadcast_id=result["id"])
    assert revoked == {"revoked": 4, "failed": 0}
    assert len(maxc.deleted) == len(tgc.deleted) == 2
    assert {r["chat_id"] for r in tgc.deleted} == {"-200", 201}


@pytest.mark.asyncio
async def test_independent_button_clicks_from_chat_and_dm_keep_fio_channel_and_source(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101, tg_id=201)
    result = await create(service, chats[:2], buttons=[{"text": "Буду", "row": 0, "position": 0}])
    await service.send(db_session, result["id"])
    broadcast = await service.broadcast_repo.get_by_id(result["id"])
    payload = broadcast.buttons[0].payload
    actions = RecordingActions()
    handler = CallbackHandler(service.broadcast_repo, service.employee_repo, client=maxc,
                              session=db_session, channels=service.channels, users_client=users,
                              action_log_service=actions)
    for channel, uid, chat_id in [("max", 101, "-100"), ("max", 101, None),
                                  ("telegram", 201, "-200"), ("telegram", 201, None)]:
        response = await handler.handle_webhook(uid, payload, callback_id=f"{channel}:{chat_id}", channel=channel, chat_id=chat_id)
        assert response["status"] == "handled"
    responses = (await db_session.scalars(select(BroadcastButtonResponse))).all()
    assert len(responses) == 1
    assert {r.recipient_profile_id for r in responses} == {1}
    assert {r.recipient_name for r in responses} == {"Студент 1"}
    assert {r.channel for r in responses} == {"max"}
    logs = [r for r in actions.rows if r["action"] == "click"]
    assert len(logs) == 4
    assert {(r["details_json"]["channel"], r["details_json"].get("chat_id")) for r in logs} == {
        ("max", "-100"), ("max", None), ("telegram", "-200"), ("telegram", None)}


@pytest.mark.asyncio
async def test_independent_callback_uses_clicked_chat_snapshot_before_personal_snapshot(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101, tg_id=201)
    result = await create(service, [], targets=[
        {"type": "conversation", "ids": [chats[0].id], "recipient_variables": {"topic": "MAX чат"}},
        {"type": "conversation", "ids": [chats[1].id], "recipient_variables": {"topic": "TG чат"}},
        {"type": "person", "ids": [1], "recipient_variables": {"topic": "Личное"}},
    ], enabled=False)
    handler = CallbackHandler(service.broadcast_repo)
    for channel, uid, expected, chat_id in [("max", 101, "MAX чат", "-100"), ("telegram", 201, "TG чат", "-200")]:
        variables = await handler._reply_variables(result["id"], uid, channel, {}, chat_id=chat_id)
        assert TemplateEngine.apply("{topic}", variables) == expected
    variables = await handler._reply_variables(result["id"], 101, "max", {}, chat_id=None)
    assert TemplateEngine.apply("{topic}", variables) == "Личное"


@pytest.mark.asyncio
async def test_independent_edit_uses_channel_qualified_chat_snapshot(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    result = await create(service, [], targets=[
        {"type": "conversation", "ids": [chats[0].id], "recipient_variables": {"topic": "MAX чат"}},
        {"type": "conversation", "ids": [chats[1].id], "recipient_variables": {"topic": "TG чат"}},
    ], enabled=False)
    await service.send(db_session, result["id"])
    await service.edit_sent_message(broadcast_id=result["id"], content="{topic}", actor_id=185)
    assert maxc.edited[0]["text"] == "MAX чат"
    assert tgc.edited[0]["text"] == "TG чат"


@pytest.mark.asyncio
async def test_independent_queue_revalidates_scope_of_current_actor(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    service.scheduler = Scheduler()
    users.student(1, 10, max_id=101)
    result = await create(service, chats[:2])
    users.audience_violations = ["Группа 10"]
    with pytest.raises(ValueError, match="области доступа"):
        await service.queue_send(result["id"], actor_id=777)
    assert users.audience_checks[-1] == (777, [{"type": "study_group", "ids": [10]}])
    assert maxc.calls == tgc.calls == []


@pytest.mark.asyncio
async def test_independent_update_revalidates_current_actor_before_committing_plan(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    result = await create(service, chats[:2], enabled=False)
    users.audience_violations = ["Группа 10"]
    with pytest.raises(ValueError, match="области доступа"):
        await service.update(broadcast_id=result["id"], group_chat_personal_messages=True, actor_id=777)
    assert users.audience_checks[-1] == (777, [{"type": "study_group", "ids": [10]}])
    assert maxc.calls == tgc.calls == []


@pytest.mark.asyncio
async def test_independent_recurrence_copy_keeps_option_and_one_common_queue(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    service.scheduler = Scheduler()
    users.student(1, 10, max_id=101, tg_id=201)
    result = await create(service, chats[:2])
    recurrences = RecurrenceService(BroadcastRecurrenceRepository(db_session), service)
    recurrence = await recurrences.create(broadcast_id=result["id"], frequency="daily",
                                           run_time="10:00", created_by="owner", created_by_id=185)
    row = await recurrences.recurrence_repo.get_by_id(recurrence["id"])
    now = datetime.now(UTC)
    row.next_run_at = now - timedelta(minutes=1)
    await db_session.commit()
    processed = await recurrences.process_due(now)
    assert processed == {"due": 1, "dispatched": 1, "failed": 0}
    row = await recurrences.recurrence_repo.get_by_id(recurrence["id"])
    copied = await service.get(row.last_broadcast_id)
    assert copied["group_chat_personal_messages"] is True
    plan = await service.delivery_plan(row.last_broadcast_id)
    assert plan["summary"]["total"] == 3
    assert plan["summary"]["status_counts"] == {"queued": 3}
    assert maxc.calls == tgc.calls == []  # Scheduler queues; does not send inline.


@pytest.mark.asyncio
async def test_independent_old_replacement_option_coexists_with_explicit_new_opt_in(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    users.student(2, 10, max_id=102, active=False)
    users.student(3, 10, max_id=103, roles=["staff"])
    result = await service.create(title="Both policies", content="Hello", scheduled_at=None,
                                  target_type="all_students", target_ids=[], buttons=[], created_by="owner",
                                  created_by_id=185, send_to_group_chats=True,
                                  group_chat_personal_messages=True, email_enabled=False)
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 3
    assert plan["summary"]["employee_total"] == 1
    assert plan["summary"]["conversation_total"] == 2
    assert {r["recipient_profile_id"] for r in plan["items"] if r["recipient_profile_id"]} == {1}


@pytest.mark.asyncio
async def test_independent_all_students_keeps_verified_staff_enrollment_and_students_without_chat(db_session):
    service, users, maxc, tgc, _ = await setup(db_session)
    users.add_study_group(30, "Группа без чата")
    users.student(1, 10, max_id=101)
    users.student(2, 10, max_id=102, active=False)
    users.student(3, 10, max_id=103, roles=["staff"], education_allowed=False)
    # A staff role does not cancel a separately verified educational enrollment.
    users.student(4, 20, max_id=104, roles=["staff"], education_allowed=True)
    users.student(5, 30, max_id=105)
    result = await service.create(title="All verified students", content="Hello", scheduled_at=None,
                                  target_type="all_students", target_ids=[], buttons=[], created_by="owner",
                                  created_by_id=185, send_to_group_chats=True,
                                  group_chat_personal_messages=True, email_enabled=False)
    plan = await service.delivery_plan(result["id"])
    assert plan["summary"]["total"] == 6
    assert plan["summary"]["employee_total"] == 3
    assert plan["summary"]["conversation_total"] == 3
    assert {r["recipient_profile_id"] for r in plan["items"] if r["recipient_profile_id"]} == {1, 4, 5}
    assert maxc.calls == tgc.calls == []


@pytest.mark.asyncio
async def test_independent_conflicting_explicit_person_snapshot_not_silently_overwritten(db_session):
    service, users, maxc, tgc, chats = await setup(db_session)
    users.student(1, 10, max_id=101)
    targets = [
        {"type": "conversation", "ids": [chats[0].id], "recipient_variables": {"topic": "A"}},
        {"type": "person", "ids": [1], "recipient_variables": {"topic": "B"}},
    ]
    with pytest.raises(ValueError):
        await create(service, [], targets=targets)
    assert maxc.calls == tgc.calls == []

