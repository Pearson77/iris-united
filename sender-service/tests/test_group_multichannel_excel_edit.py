import pytest

from src.db.models import CHAT_BOT_ACTIVE, Conversation
from src.services.channels import ChannelRegistry
from tests.conftest import FakeUsersClient, make_broadcast_service


class GroupUsers(FakeUsersClient):
    async def resolve_audience(self, items, actor_id=None, *, system_context=False, students_only=False):
        if students_only:
            ids = {value for item in items if item["type"] == "study_group" for value in item["ids"]}
            return {"recipients": [r for r in self.extra if r["study_group_id"] in ids]}
        return await super().resolve_audience(items, actor_id, system_context=system_context)


class Client:
    def __init__(self):
        self.sent, self.edited, self.deleted = [], [], []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        mid = f"message-{len(self.sent)}"
        self.sent.append((mid, target, text))
        return {"body": {"mid": mid}}

    async def edit_message(self, message_id, text, **kwargs):
        self.edited.append((message_id, text))
        return {"ok": True}

    async def delete_message(self, message_id, **kwargs):
        self.deleted.append(message_id)
        return {"ok": True}


@pytest.mark.asyncio
async def test_mixed_group_excel_rows_preserve_each_snapshot_through_sent_edit_and_revoke(db_session):
    users = GroupUsers(db_session)
    users.add_study_group(219, "ЭНБО-01-26")
    users.add_recipient(31, "Студент Тестовый", max_user_id=310, telegram_user_id=311, study_group_id=219)
    chats = [Conversation(name=channel, channel=channel, max_chat_id=f"{channel}-chat",
                          study_group_id=219, study_group_title="ЭНБО-01-26",
                          bot_status=CHAT_BOT_ACTIVE, is_active=True) for channel in ("max", "telegram")]
    db_session.add_all(chats)
    await db_session.flush()
    maximum, telegram = Client(), Client()
    service = make_broadcast_service(db_session, maximum, users_client=users,
                                    channels=ChannelRegistry.build(maximum, telegram))
    targets = [{"type": "conversation", "ids": [chat.id], "source_row_number": row,
                "recipient_variables": {"тема": text}}
               for row, text in ((2, "Первая"), (5, "Вторая")) for chat in chats]
    created = await service.create(title="Строки", content="Тема: {тема}", scheduled_at=None,
                                   target_type="conversation", target_ids=[], targets=targets,
                                   buttons=[], created_by="admin", created_by_id=185,
                                   group_chat_personal_messages=True)
    assert (await service.delivery_plan(created["id"]))["summary"]["total"] == 6
    await service.send(db_session, created["id"])
    assert len(maximum.sent) == len(telegram.sent) == 4
    await service.edit_sent_message(broadcast_id=created["id"], content="Обновлено: {тема}")
    for client in (maximum, telegram):
        original = {mid: text.replace("Тема:", "Обновлено:") for mid, _, text in client.sent}
        assert dict(client.edited) == original
    await service.revoke_sent_messages(broadcast_id=created["id"])
    assert len(maximum.deleted) == len(telegram.deleted) == 4
