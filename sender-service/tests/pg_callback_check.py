import asyncio
from datetime import UTC, datetime, timedelta
from sqlalchemy import select,func
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.config import get_settings
from src.core.database import make_engine
from src.db.models import Broadcast,BroadcastButton,BroadcastButtonResponse,CallbackReply
from src.repositories.broadcast_repository import BroadcastRepository
from src.services.callback_handler import CallbackHandler
from src.services.callback_replies import CallbackReplyService
from src.services.channels import ChannelRegistry,max_channel
class Users:
 async def get_profile_by_messenger(self,*args,**kwargs):return {'profile_id':99999,'full_name':'Test User'}
class Client:
 def __init__(self):self.messages=[];self.deleted=[]
 async def answer_callback(self,*args,**kwargs):pass
 async def send_message(self,target,text,**kwargs):
  self.messages.append((target,text));await asyncio.sleep(.05);return [{'message':{'body':{'mid':'test-only-mid'}}}]

 async def delete_message(self,mid):self.deleted.append(mid);return {'success':True}
async def main():
 e=make_engine(get_settings().database_url);sessions=async_sessionmaker(e,expire_on_commit=False)
 client=Client();channels=ChannelRegistry([max_channel(client)])
 async with sessions() as s:
  b=Broadcast(title='Isolated test',content='?',status='sent');s.add(b);await s.flush()
  s.add(BroadcastButton(broadcast_id=b.id,text='Yes',kind='callback',payload='isolated:race',reply_text='Accepted'));await s.commit()
 async def click():
  async with sessions() as s:
   h=CallbackHandler(BroadcastRepository(s),channels=channels,users_client=Users())
   return await h.handle_webhook(99999,'isolated:race',callback_id='same-callback',chat_id='isolated-chat')
 await asyncio.gather(click(),click())
 async with sessions() as s:
  assert await s.scalar(select(func.count()).select_from(BroadcastButtonResponse))==1
  row=await s.scalar(select(CallbackReply));assert len(client.messages)==1
  assert (row.delete_at-row.sent_at).total_seconds()==120
  await CallbackReplyService(s,channels).tick(now=row.delete_at+timedelta(seconds=1))
 async with sessions() as s:
  assert (await s.scalar(select(CallbackReply))).status=='done'
  assert client.deleted==['test-only-mid']
 await e.dispose();print('POSTGRES_OK: concurrent duplicate accepted once; persisted cleanup after new session; TTL=120s')
asyncio.run(main())
