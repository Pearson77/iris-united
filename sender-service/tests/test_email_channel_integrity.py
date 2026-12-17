"""Independent plan -> MIME channel boundary tests; no SMTP/network."""
import pytest
from sqlalchemy import select
from src.db.models import Broadcast,EmailDispatch,EmailDelivery
from src.services.email_outbox import plan_dispatch
from src.services.email_transport import build_message
from src.services.template_engine import TemplateEngine

class ScopedFakeUsers:
    async def resolve_email_audience(self,items,actor):
        assert actor==999
        return {'authorized':True,'recipients':[
            {'profile_id':10,'first_name':'Анна','full_name':'Анна Тестовая','kind':'student','study_group_id':1,'emails':['a.work@example.test','a.private@example.test']},
            {'profile_id':11,'first_name':'Иван','full_name':'Иван Тестовый','kind':'student','study_group_id':1,'emails':['b.work@example.test']},
        ]}

@pytest.mark.asyncio
@pytest.mark.parametrize('source',[
    'Здравствуйте, {first_name}!\n<no-email><b>INTERNAL-SECRET {code}</b></no-email>\nPUBLIC',
    'Здравствуйте, {first_name}!<no-email>INTERNAL-SECRET<no-email>{code}</no-email>end</no-email>PUBLIC',
    'Здравствуйте, {first_name}! PUBLIC<no-email>INTERNAL-SECRET {code}',
])
async def test_personal_plan_and_both_mime_parts_exclude_fragments_and_all_buttons(db_session,source):
    broadcast=Broadcast(title='Test',content=source,created_by_id=999,email_actor_id=999,email_enabled=True,status='sent',targets=[],buttons=[])
    db_session.add(broadcast)
    await db_session.flush()
    snapshot={'title':'Test','content':source,'targets':[
        {'type':'person','id':10,'variables':{'code':'PRIVATE-A'},'row':2},
        {'type':'person','id':11,'variables':{'code':'PRIVATE-B'},'row':3},
    ],'buttons':[
        {'kind':'link','text':'BUTTON-LABEL','url':'https://button.invalid/PRIVATE-URL'},
        {'kind':'callback','text':'CALLBACK-LABEL','url':None},
    ],'individual_email_targets':True,'group_selection_version':1}
    job=EmailDispatch(broadcast_id=broadcast.id,actor_id=999,dispatch_key=f'audit:{broadcast.id}',status='planning',snapshot=snapshot)
    db_session.add(job)
    await db_session.flush()
    await plan_dispatch(db_session,ScopedFakeUsers(),job)
    rows=list(await db_session.scalars(select(EmailDelivery).where(EmailDelivery.dispatch_id==job.id)))
    assert len(rows)==3
    assert {row.address for row in rows}=={'a.work@example.test','a.private@example.test','b.work@example.test'}
    for row in rows:
        message=build_message(recipient=row.address,subject='Test',content=row.content,message_id=row.message_id)
        plain=message.get_body(preferencelist=('plain',)).get_content()
        html=message.get_body(preferencelist=('html',)).get_content()
        for body in (plain,html):
            assert 'PUBLIC' in body
            assert ('Анна' if row.profile_id==10 else 'Иван') in body
            assert ('Иван' if row.profile_id==10 else 'Анна') not in body
            for excluded in ('INTERNAL-SECRET','PRIVATE-A','PRIVATE-B','BUTTON-LABEL','CALLBACK-LABEL','button.invalid','no-email'):
                assert excluded not in body
    values=TemplateEngine.variables(first_name='Анна',custom_variables={'code':'PRIVATE-A'})
    messenger=TemplateEngine.apply_html(source,values)
    assert 'INTERNAL-SECRET' in messenger and 'PRIVATE-A' in messenger
    assert '<no-email' not in messenger and '</no-email' not in messenger


def test_escaped_recipient_variable_marker_is_plain_content_not_a_filter():
    from src.services.email_outbox import rendered_content
    public='<no-email>PUBLIC-LITERAL</no-email>'
    content=rendered_content({'content':'{value}','buttons':[]},{},{'value':public})
    msg=build_message(recipient='recipient@example.test',subject='Test',content=content,message_id='<audit-literal@mirea.ru>')
    assert public in msg.get_body(preferencelist=('plain',)).get_content()
    assert '&lt;no-email&gt;PUBLIC-LITERAL&lt;/no-email&gt;' in msg.get_body(preferencelist=('html',)).get_content()
