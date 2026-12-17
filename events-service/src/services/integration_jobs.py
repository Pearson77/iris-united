"""Committed outbox, retried cloud synchronization and IRIS bot delivery. No AI."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from html import escape
import json
import logging

import httpx
from sqlalchemy import select

from src.db.models import Event, EventIntegrationJob, as_utc
from src.services.cloud_folder import ensure_event_folder, resolve_department, allocate_folder

logger = logging.getLogger(__name__)


def queue_integration(session, event: Event, *, kind='sync', actor='', filename='', generate_templates=False,
    upgrade_templates=False, update_memo=False, cleanup_templates=False,
    update_selection=False, selection_version=None):
    if update_selection:
        metadata = json.loads(event.templates_json or '{}')
        metadata['student_selection_sync'] = {'version': selection_version, 'status': 'pending', 'error': ''}
        event.templates_json = json.dumps(metadata, ensure_ascii=False)
    if update_memo:
        metadata = json.loads(event.templates_json or '{}')
        memo = metadata.get('memo') or {}
        if memo.get('version', 0) >= 2:
            memo['requisites_status'] = 'pending'
            memo['requisites_error'] = ''
            event.templates_json = json.dumps(metadata,ensure_ascii=False)
    job = EventIntegrationJob(event_id=event.id,
        payload_json=json.dumps({'kind':kind,'actor':actor,'filename':filename,'generate_templates':generate_templates,
            'upgrade_templates':upgrade_templates,'update_memo':update_memo,'cleanup_templates':cleanup_templates,
            'update_selection':update_selection,'selection_version':selection_version,
            **({'accepted_reviewed_at':as_utc(event.reviewed_at).isoformat()}
               if kind == 'review_accepted' and event.reviewed_at else {})},ensure_ascii=False))
    session.add(job)
    return job


class IntegrationWorker:
    def __init__(self, database, settings, files_client, users_client, ai_client=None):
        self.database, self.settings = database, settings
        self.files, self.users = files_client, users_client
        self.ai = ai_client
        self.task = None
        self.documentary_tasks = []

    def start(self):
        if self.settings.cloud_folders_enabled or self.settings.notify_profile_id or self.ai is not None:
            self.task = asyncio.create_task(self.run())
            if self.ai is not None:
                self.documentary_tasks = [asyncio.create_task(self.run(documentary=True)) for _ in range(2)]

    async def close(self):
        tasks = ([self.task] if self.task else []) + self.documentary_tasks
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks, return_exceptions=True)
        self.task = None
        self.documentary_tasks = []

    async def run(self, *, documentary=False):
        while True:
            try:
                processed = await self.tick(documentary=documentary)
                if processed:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception('Event integration worker failed; will retry')
            await asyncio.sleep(2)

    async def tick(self, *, documentary=False):
        async with self.database.session() as session:
            now = datetime.now(timezone.utc)
            documentary_kind = EventIntegrationJob.payload_json.contains('"kind": "documentary_recognition"')
            job = await session.scalar(select(EventIntegrationJob)
                .where(EventIntegrationJob.done_at.is_(None), EventIntegrationJob.next_attempt_at <= now,
                       ~EventIntegrationJob.payload_json.contains('"kind": "curator_reports"'),
                       ~EventIntegrationJob.payload_json.contains('"kind": "event_news"'),
                       documentary_kind if documentary else ~documentary_kind)
                .order_by(EventIntegrationJob.id).limit(1).with_for_update(skip_locked=True))
            if job is None:
                return False
            payload = json.loads(job.payload_json)
            if payload.get('kind') == 'documentary_recognition':
                from src.services.documentary_recognition_jobs import process_job
                return await process_job(self, session, job, now)
            # Never recreate a folder while deletion or an upload holds its
            # event lock. SKIP LOCKED avoids a job/event lock-order deadlock.
            event = await session.scalar(select(Event).where(Event.id == job.event_id).with_for_update(skip_locked=True))
            if event is None:
                if await session.scalar(select(Event.id).where(Event.id == job.event_id)) is not None:
                    return False
                job.done_at = now
                return True
            payload = json.loads(job.payload_json)
            if payload.get("kind") == "curator_reports":
                return False
            if payload.get('kind') == 'review_accepted':
                actual_review = as_utc(event.reviewed_at).isoformat() if event.reviewed_at else None
                if (event.review_status != 'accepted' or not actual_review
                        or payload.get('accepted_reviewed_at') != actual_review):
                    job.done_at = now
                    job.last_error = ''
                    return True  # Superseded review never deletes drafts or sends stale acceptance.
            try:
                memo_error = None
                cleanup_error = None
                selection_error = None
                selection_conflict = False
                if payload.get('update_selection'):
                    current = json.loads(event.templates_json or '{}').get('student_selection_v1') or {}
                    if current.get('version', 0) != payload.get('selection_version'):
                        job.done_at = now
                        job.last_error = ''
                        return True  # Superseded jobs never apply a stale Save.
                    if not self.settings.cloud_folders_enabled:
                        metadata = json.loads(event.templates_json or '{}')
                        metadata['student_selection_sync'] = {'version': payload.get('selection_version'),
                            'status': 'blocked', 'error': 'Выбор студентов сохранён; обновление Word недоступно, пока облачное хранилище отключено'}
                        event.templates_json = json.dumps(metadata, ensure_ascii=False)
                        job.done_at = now
                        return True
                if self.settings.cloud_folders_enabled and payload['kind'] != 'order_submission':
                    if not payload.get('update_selection'):
                        if not event.subdivision_short_name:
                            await resolve_department(event,self.users)
                        await allocate_folder(session,event)
                        if not await ensure_event_folder(event,self.files,enabled=True):
                            raise RuntimeError('Папка или редактируемая ссылка мероприятия не готовы')
                    if payload.get('generate_templates') and event.review_status != 'accepted' and event.status != 'cancelled':
                        from src.services.event_templates import ensure_event_templates
                        await ensure_event_templates(event, self.files, self.users, upgrade_legacy=payload.get('upgrade_templates',False))
                        metadata=json.loads(event.templates_json or '{}')
                        metadata['template_preparation_v1']={'status':'ready','error':''}
                        event.templates_json=json.dumps(metadata,ensure_ascii=False)
                    if payload.get('update_memo'):
                        from src.services.event_templates import sync_memo_requisites
                        try:
                            await sync_memo_requisites(event, self.files)
                        except Exception as exc:
                            # A blocked editor must not suppress the independent
                            # notification that the signed scan was uploaded.
                            memo_error = exc
                    if payload.get('update_selection'):
                        from src.services.event_templates import sync_memo_student_selection, MemoSelectionConflict
                        try:
                            await sync_memo_student_selection(event, self.files,
                                selection_version=payload.get('selection_version'))
                        except MemoSelectionConflict as exc:
                            selection_error, selection_conflict = exc, True
                        except Exception as exc:
                            selection_error = exc
                    if payload.get('cleanup_templates'):
                        from src.services.event_templates import cleanup_signed_templates
                        try:
                            await cleanup_signed_templates(session, event, self.files)
                        except Exception as exc:
                            cleanup_error = exc
                    if not payload.get('update_selection') and (event.news_url.strip() or payload['kind'] == 'news'):
                        await self.files.write_news(event.cloud_folder_path,
                            event.news_url.strip() + '\n' if event.news_url.strip() else 'Ссылка на новость удалена.\n')
                if (payload['kind'] != 'sync' and self.settings.notify_profile_id
                        and (payload['kind'] != 'ready' or event.is_complete)):
                    await self.notify(event,payload,job)
                if memo_error is not None:
                    raise memo_error
                if cleanup_error is not None:
                    raise cleanup_error
                if selection_error is not None:
                    if selection_conflict:
                        # Stop permanent conflicts instead of blindly retrying
                        # a staff-edited list forever. Draft stays saved and the
                        # card displays the precise blocked reason.
                        job.done_at = now
                        job.last_error = str(selection_error)[:1000]
                        return True
                    raise selection_error
                job.done_at = now
                job.last_error = ''
            except Exception as exc:
                if payload.get('generate_templates') and event.review_status != 'accepted' and event.status != 'cancelled':
                    metadata=json.loads(event.templates_json or '{}')
                    metadata['template_preparation_v1']={'status':'retrying','error':'Проекты готовятся автоматически; временная ошибка облака, подготовка будет повторена'}
                    event.templates_json=json.dumps(metadata,ensure_ascii=False)
                if payload.get('update_selection'):
                    metadata = json.loads(event.templates_json or '{}')
                    metadata['student_selection_sync'] = {'version': payload.get('selection_version'),
                        'status': 'pending', 'error': 'Список на сайте сохранён. Word временно занят или изменён; система перечитает его и повторит безопасное обновление.'}
                    event.templates_json = json.dumps(metadata, ensure_ascii=False)
                if payload.get('update_memo'):
                    metadata = json.loads(event.templates_json or '{}')
                    if 'memo' in metadata:
                        metadata['memo']['requisites_status'] = 'pending'
                        metadata['memo']['requisites_error'] = (str(exc) if isinstance(exc,ValueError) else
                            'Реквизиты СЗ пока не обновлены. Если проект открыт, сохраните и закройте его; система повторит попытку.')
                        event.templates_json = json.dumps(metadata,ensure_ascii=False)
                job.attempts += 1
                job.last_error = str(exc)[:1000]
                job.next_attempt_at = now + timedelta(seconds=min(300,2 ** min(job.attempts,8)))
                logger.warning('Event integration job %s failed (attempt %s): %s',job.id,job.attempts,job.last_error)
            return True

    async def notify(self,event,payload,job):
        headers = {'X-Internal-Token':self.settings.internal_service_token}
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(f'{self.settings.users_service_url}/internal/profiles/{self.settings.notify_profile_id}/context',headers=headers)
            response.raise_for_status()
            person = response.json()
            channels = [c.strip() for c in self.settings.notify_channels.split(',') if c.strip()]
            if payload['kind'] in {'order_submission', 'review_accepted'}:
                channels = ['max']
            targets = {c:person.get(f'{c}_user_id') for c in channels if c in ('max','telegram')}
            targets = {c:uid for c,uid in targets.items() if uid}
            if not targets:
                raise RuntimeError('У получателя не привязан ни один выбранный мессенджер')
            ready = 'Все материалы собраны — мероприятие готово к приёмке.' if event.is_complete else 'Проверьте материалы и сопоставление участников.'
            what = ('Мероприятие принято дирекцией' if payload['kind'] == 'review_accepted' else
                'Проект распоряжения отправлен на подписание директору' if payload['kind'] == 'order_submission' else
                'Материалы подтверждены — мероприятие готово к приёмке' if payload['kind'] == 'ready' else
                'Добавлена или изменена новость' if payload['kind'] == 'news' else f"Загружен документ: {payload.get('filename','')}")
            base = self.settings.public_base_url.rstrip('/') or 'https://irip24.ru'
            if payload['kind'] == 'order_submission':
                ready = 'Скачайте проект, подпишите у директора и загрузите подписанный скан в карточку мероприятия.'
            if payload['kind'] == 'review_accepted':
                ready = 'Материалы приняты. Подтверждения кураторской работы формируются автоматически.'
            action = 'Открыть мероприятие' if payload['kind'] in {'order_submission', 'review_accepted'} else 'Открыть мероприятие и принять'
            text = (f'<b>ИРИС · Мероприятия</b>\n{escape(what)}\n'
                f'<b>{escape(event.title)}</b>\nКафедра: {escape(event.subdivision_short_name or event.subdivision_name)}\n'
                f"Пользователь: {escape(payload.get('actor',''))}\n{ready}\n"
                f'<a href="{escape(event.cloud_folder_url,quote=True)}">Папка мероприятия и документы</a>\n'
                f'<a href="{base}/events/{event.id}">{action}</a>')
            delivered = payload.setdefault('delivered_channels',[])
            errors = []
            for channel,uid in targets.items():
                if channel in delivered:
                    continue
                try:
                    result = await client.post(f'{self.settings.bot_service_url}/internal/{channel}/messages',
                        headers=headers,json={'target':{'user_id':uid},'text':text})
                    result.raise_for_status()
                    if not result.json().get('responses'):
                        raise RuntimeError(f'{channel}: бот не подтвердил отправку')
                except Exception as exc:
                    errors.append(f'{channel}: {exc}')
                    continue
                delivered.append(channel)
                job.payload_json = json.dumps(payload,ensure_ascii=False)
            if errors:
                raise RuntimeError('; '.join(errors))
