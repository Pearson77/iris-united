"""Personal audience expansion and durable MIME attachment regressions."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.services.email_outbox import capture_dispatch, plan_dispatch
from src.db.models import BroadcastTarget
from tests.test_email_independent import FakeUsers, deliveries, make_job, person, target, worker_for


class PersonalUsers(FakeUsers):
    async def resolve_email_audience(self, items, actor_id):
        if any(i['type'] in {'direction', 'department', 'course'} for i in items):
            return {'authorized': True, 'recipients': self.recipients}
        return await super().resolve_email_audience(items, actor_id)

    async def resolve_selected_group_email_audience(self, *args):
        pytest.fail('Personalized messages must not be collapsed to a mailing list')


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['study_group', 'direction', 'department', 'course', 'all_students'])
async def test_personal_group_and_program_targets_send_each_student_template(db_session, kind):
    broadcast, disposable = await make_job(db_session, content='Hello {full_name}')
    await db_session.delete(disposable)
    broadcast.targets = [BroadcastTarget(target_type=kind, target_id=7)]
    service = SimpleNamespace(broadcast_repo=SimpleNamespace(session=db_session), files_client=None)
    job = await capture_dispatch(service, broadcast)
    assert job.snapshot['individual_email_targets'] is True
    users = PersonalUsers([person(pid, emails=[f'student{pid}@example.test', f'private{pid}@example.test']) for pid in (42, 43)])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert {r.address for r in rows} == {'student42@example.test', 'student43@example.test', 'private42@example.test', 'private43@example.test'}
    assert all(r.group_id is None for r in rows)
    assert {r.content for r in rows} == {'Hello Студент 42', 'Hello Студент 43'}


@pytest.mark.asyncio
async def test_excel_rows_keep_separate_values_and_each_students_addresses(db_session):
    _, job = await make_job(db_session, targets=[
        target(42, row=2, values={'место': 'A-10'}),
        target(43, row=3, values={'место': 'B-20'}),
        target(42, row=4, values={'место': 'C-30'}),
    ], content='{full_name}: {место}')
    job.snapshot = job.snapshot | {'group_selection_version': 1, 'individual_email_targets': True}
    users = PersonalUsers([person(42, emails=['work42@mirea.ru', 'private42@example.test']), person(43)])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert len(rows) == 5
    assert {r.content for r in rows if r.profile_id == 42} == {'Студент 42: A-10', 'Студент 42: C-30'}
    assert {r.content for r in rows if r.profile_id == 43} == {'Студент 43: B-20'}


@pytest.mark.asyncio
async def test_chat_plus_personal_emails_expand_students_and_keep_row_variables(db_session):
    _, job = await make_job(db_session, targets=[target(80, kind='conversation', group=7, row=2, values={'место': 'A'})],
                            content='{full_name}: {место}')
    job.snapshot = job.snapshot | {'chat_personal_email': True, 'individual_email_targets': True}
    users = PersonalUsers([person(42), person(43)])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert len(rows) == 2 and all(r.group_id is None for r in rows)
    assert {r.content for r in rows} == {'Студент 42: A', 'Студент 43: A'}


class Files:
    def __init__(self, data):
        self.data = data
        self.calls = []
        self.closed = False

    async def open_content(self, file_id):
        self.calls.append(file_id)
        if self.data is None:
            raise FileNotFoundError('private-storage-detail-must-not-leak')
        return self

    async def aiter_bytes(self):
        yield self.data

    async def aclose(self):
        self.closed = True


async def captured_with_attachment(db, data, content_type, filename, *, advertised_size=None):
    broadcast, disposable = await make_job(db)
    await db.delete(disposable)
    broadcast.targets = [BroadcastTarget(target_type='person', target_id=42)]
    broadcast.attachment_file_id = 17
    broadcast.attachment_size = len(data or b'') if advertised_size is None else advertised_size
    broadcast.attachment_filename = filename
    broadcast.attachment_content_type = content_type
    files = Files(data)
    service = SimpleNamespace(broadcast_repo=SimpleNamespace(session=db), files_client=files)
    job = await capture_dispatch(service, broadcast)
    await db.commit()
    return broadcast, job, files


@pytest.mark.asyncio
@pytest.mark.parametrize('content_type,filename,data', [
    ('image/png', 'картинка.png', b'\x89PNG\r\noriginal'),
    ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'письмо.docx', b'PK\x03\x04original'),
    ('application/octet-stream', 'данные.bin', b'\x00\x01\xfforiginal'),
])
async def test_capture_freezes_exact_attachment_before_next_day_queue(db_session, content_type, filename, data):
    broadcast, job, files = await captured_with_attachment(db_session, data, content_type, filename)
    assert job.attachment == data and files.calls == [17] and files.closed
    # Editing/removing the source while a letter waits does not affect its blob.
    broadcast.attachment_filename = 'changed'
    broadcast.attachment_file_id = 999
    files.data = None
    users = PersonalUsers([person()])
    await plan_dispatch(db_session, users, job)
    row, = await deliveries(db_session, job)
    row.available_at = datetime.now(UTC) + timedelta(days=1)
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert not await worker.send_one()
    row.available_at = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()
    assert await worker.send_one()
    attachment, = submitted[0].iter_attachments()
    assert attachment.get_filename() == filename
    assert attachment.get_content_type() == content_type
    assert attachment.get_payload(decode=True) == data
    assert files.calls == [17]


@pytest.mark.asyncio
@pytest.mark.parametrize('data,size', [(None, 10), (b'x', 10 * 1024 * 1024 + 1), (b'x' * (10 * 1024 * 1024 + 1), 1)])
async def test_missing_or_oversized_attachment_is_explicit_failure_without_smtp(db_session, data, size):
    _, job, _ = await captured_with_attachment(db_session, data, 'application/octet-stream', 'file.bin', advertised_size=size)
    assert job.status == 'failed' and job.error
    assert 'private-storage-detail' not in job.error
    submitted = []
    worker = worker_for(db_session, PersonalUsers([person()]), submitted)
    assert not await worker.plan_one() and not await worker.send_one()
    assert submitted == []
