"""Opt-in concurrency proof, allowed only on the disposable named test host."""
import asyncio
import hashlib
import os
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.database import make_engine
from src.db.models import Base, BirthdayDelivery, BirthdayMedia, BirthdaySchedule, Conversation
from src.services.birthday_queue import BirthdayQueue
from tests.test_birthday_queue import CARD, DUE, PERSON, Maximum, Users

URL = os.getenv("BIRTHDAY_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="Requires disposable independent-birthday-postgres")


@pytest.mark.asyncio
async def test_postgres_parallel_planners_workers_and_shared_chat_throttle(tmp_path):
    assert "@independent-birthday-postgres:" in URL, "Refuse a non-isolated database"
    engine = make_engine(URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS sender"))
            await conn.run_sync(Base.metadata.create_all)
        path = tmp_path/"card.png"
        path.write_bytes(CARD)
        users = Users()
        class ObservedMax(Maximum):
            async def send_with_attachment_retry(self, target, text, attachments=None):
                # An independent connection sees the committed send intent even
                # while the actual worker owns the row lock during the POST.
                async with factory() as observer:
                    assert await observer.scalar(select(func.count()).select_from(BirthdayDelivery)
                        .where(BirthdayDelivery.status == "sending")) >= 1
                await asyncio.sleep(.03)
                return await super().send_with_attachment_retry(target,text,attachments)
        maximum = ObservedMax()
        async with factory() as session:
            session.add_all([
                Conversation(name="Disposable birthday group",max_chat_id="-321",channel="max",study_group_id=12,
                    chat_type="chat",is_active=True,bot_status="active"),
                BirthdaySchedule(id=1,enabled=True,first_due_at=DUE),
                BirthdayMedia(bot_id=99,sha256=hashlib.sha256(CARD).hexdigest(),token="cached-card",ready_at=DUE)])
            await session.commit()
        def queue(session):
            return BirthdayQueue(session,users,maximum,card_path=path,bot_id=99,enabled=True)
        async def plan(now=DUE):
            async with factory() as session:return await queue(session).plan(now)
        planned = await asyncio.gather(*(plan() for _ in range(10)))
        assert sum(planned) == 1
        async with factory() as session:
            delivery_id = await session.scalar(select(BirthdayDelivery.id))
            assert await session.scalar(select(func.count()).select_from(BirthdayDelivery)) == 1
        async def deliver(delivery_id,now=DUE):
            async with factory() as session:await queue(session).deliver(delivery_id,now=now)
        await asyncio.gather(*(deliver(delivery_id) for _ in range(10)))
        await deliver(delivery_id,DUE+timedelta(minutes=1))
        assert len(maximum.calls) == 1
        users.rows += [{**PERSON,"profile_id":18},{**PERSON,"profile_id":19}]
        assert await plan() == 2
        async with factory() as session:
            pending = list(await session.scalars(select(BirthdayDelivery.id).where(BirthdayDelivery.status=="pending")))
        await asyncio.gather(*(deliver(i) for i in pending))
        assert len(maximum.calls) == 1
        await asyncio.gather(*(deliver(i,DUE+timedelta(milliseconds=601)) for i in pending))
        assert len(maximum.calls) == 2
        await asyncio.gather(*(deliver(i,DUE+timedelta(milliseconds=1202)) for i in pending))
        assert len(maximum.calls) == 3
        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(BirthdayDelivery).where(BirthdayDelivery.status=="sent")) == 3
    finally:
        await engine.dispose()
