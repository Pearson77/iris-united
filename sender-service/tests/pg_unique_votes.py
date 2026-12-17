"""Isolated PostgreSQL upgrade/downgrade and concurrent first-vote check."""
import asyncio,sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from sqlalchemy.exc import IntegrityError
from src.config import get_settings
from src.db.models import Broadcast,BroadcastButton,BroadcastButtonResponse

async def main():
    engine=create_async_engine(get_settings().database_url)
    maker=async_sessionmaker(engine,expire_on_commit=False)
    if sys.argv[1]=='seed':
        async with maker() as s:
            broadcast=Broadcast(title='Migration test',content='?',status='sent')
            s.add(broadcast);await s.flush()
            button=BroadcastButton(broadcast_id=broadcast.id,text='Yes',kind='callback',payload='migration:test')
            s.add(button);await s.flush()
            for channel in ['max','telegram','max']:
                s.add(BroadcastButtonResponse(broadcast_id=broadcast.id,button_id=button.id,recipient_profile_id=321,recipient_name='Test',channel=channel,payload='migration:test'))
            await s.commit()
    elif sys.argv[1]=='restored':
        async with maker() as s:
            assert await s.scalar(text('select count(*) from sender.broadcast_button_responses'))==3
    else:
        async with maker() as s:
            assert await s.scalar(text('select count(*) from sender.broadcast_button_responses'))==1
            assert await s.scalar(text('select count(*) from sender.broadcast_response_duplicates'))==2
            button=(await s.execute(text('select id,broadcast_id from sender.broadcast_buttons limit 1'))).one()
        async def vote(channel):
            async with maker() as s:
                try:
                    s.add(BroadcastButtonResponse(broadcast_id=button.broadcast_id,button_id=button.id,recipient_profile_id=456,recipient_name='Race',channel=channel,payload='migration:test'))
                    await s.commit();return 'accepted'
                except IntegrityError:
                    await s.rollback();return 'duplicate'
        assert sorted(await asyncio.gather(vote('max'),vote('telegram')))==['accepted','duplicate']
        print('POSTGRES_VOTES_OK: duplicates archived, downgrade restores, concurrent vote accepted once')
    await engine.dispose()
asyncio.run(main())
