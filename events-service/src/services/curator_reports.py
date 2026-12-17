"""Independent durable background confirmations of accepted curator work.

The source event, signed scans, participants, points and cloud event folder are
read-only. Each report is a derived document for an actual group and its curator.
"""
from __future__ import annotations
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone, date, time as clock_time
from zoneinfo import ZoneInfo
import hashlib
import json
import logging
from sqlalchemy import select
from src.db.models import Event, EventIntegrationJob, DOC_ORDER, REVIEW_ACCEPTED, as_utc
from src.repositories.event_repository import EventRepository
from src.services.curator_report_document import make_report_docx, safe_filename
from src.services.files_client import CuratorReportInputError
from src.services.actual_attendance import actual_attendance
from src.services.event_reporting import reporting_enabled, reporting_lock, metadata_is_object

logger = logging.getLogger(__name__)
KEY = 'curator_reports_v1'
JOB_MARKER = '"kind": "curator_reports"'


def metadata(event):
    try:
        value = json.loads(event.templates_json or '{}')
    except (ValueError, TypeError):
        value = {}
    return value if isinstance(value, dict) else {}


def queue_curator_reports(session, event):
    """Called in the same transaction as acceptance or authorized backfill.

    Duplicate committed jobs are harmless: worker state and create-only cloud
    delivery independently guarantee that a report is never duplicated.
    """
    if not reporting_enabled(event):
        return None
    job = EventIntegrationJob(event_id=event.id, payload_json=json.dumps({'kind': 'curator_reports'}))
    session.add(job)
    return job


def report_status(event):
    return metadata(event).get(KEY) or {'status': 'not_queued', 'reports': [], 'error': ''}


def future_report_retry_at(event, now):
    """Keep accepted future-date confirmations durable until their Moscow date."""
    if event.review_status != REVIEW_ACCEPTED or event.status == 'cancelled' or not reporting_enabled(event):
        return None
    today=as_utc(now).astimezone(ZoneInfo('Europe/Moscow')).date()
    days=[event.held_on] if event.held_on else []
    from src.services.historical_source_details import actual_dates, HistoricalSourceMetadataError
    try:
        historical=actual_dates(event)
        if historical:days.extend(date.fromisoformat(d)for d in historical['dates'])
    except (HistoricalSourceMetadataError, ValueError, TypeError):
        pass  # Existing payload validation still blocks invalid evidence.
    future=[day for day in days if day>today]
    if not future:return None
    return datetime.combine(max(future),clock_time(0,5),tzinfo=ZoneInfo('Europe/Moscow')).astimezone(timezone.utc)


def report_filename(payload, fingerprint):
    prefix = payload['held_on'].replace('-', '') + ' '
    suffix = f' (м{payload["event_id"]} г{payload["group_id"]} к{payload["curator_id"]} {fingerprint[:12]}).pdf'
    # Cloud storage may append transfer/encryption suffixes before final rename.
    budget = 180 - len((prefix + suffix).encode('utf-8'))
    if budget < 4:
        raise ValueError('Идентификаторы подтверждения не помещаются в безопасное имя файла')
    title = safe_filename(payload['event_title']).encode('utf-8')[:budget].decode('utf-8', errors='ignore').rstrip(' .')
    return prefix + (title or 'М') + suffix


async def persist_state(session, event, state, snapshot_time, job, now):
    """Merge only our report key under a short lock, after all remote work.

    Concurrent edits of documents/selection are never overwritten by an old
    templates_json snapshot. A changed event is recomputed by the durable job.
    """
    current = await session.scalar(select(Event).where(Event.id == event.id).with_for_update()
        .execution_options(populate_existing=True))
    if current is None:
        job.done_at = now
        return
    value = metadata(current)
    previous = value.get(KEY) or {}
    if as_utc(current.updated_at) != as_utc(snapshot_time):
        previous.update(status='pending', error='Данные мероприятия изменились; подтверждения будут сверены повторно')
        value[KEY] = previous
        current.templates_json = json.dumps(value, ensure_ascii=False)
        job.done_at = None
        job.next_attempt_at = now
        return
    records = {f'{r["curator_id"]}:{r["group_id"]}': r for r in previous.get('reports', [])}
    for record in state.get('reports', []):
        key = f'{record["curator_id"]}:{record["group_id"]}'
        existing = records.get(key) or {}
        # Another report worker may already have committed a newer revision.
        if existing.get('created_at', '') > record.get('created_at', ''):
            continue
        records[key] = record
    state['reports'] = list(records.values())
    if as_utc(current.updated_at) != as_utc(snapshot_time):
        state.update(status='pending', error='Данные мероприятия изменились; подтверждения будут сверены повторно')
        job.done_at = None
        job.next_attempt_at = now
    value[KEY] = state
    cleanup=value.get('curator_report_cleanup_v1')
    if isinstance(cleanup,dict):
        active={str(r.get('curator_id'))+':'+str(r.get('group_id')):r for r in state.get('reports',[]) if r.get('status')=='done'}
        for old in cleanup.get('items',[]):
            newer=active.get(str(old.get('curator_id'))+':'+str(old.get('group_id')))
            if newer and newer.get('url')!=old.get('url'):
                old.update(status='ready_for_owned_cleanup',replacement_url=newer['url'],replacement_fingerprint=newer['fingerprint'])
            elif newer and newer.get('url')==old.get('url') and newer.get('fingerprint')==old.get('fingerprint'):
                old.update(status='not_required_same_fingerprint',replacement_url=newer['url'])
            elif newer is None and old.get('removed_from_group') and state.get('status')=='done' and active:
                old.update(status='ready_for_owned_cleanup',replacement_urls=[r['url']for r in active.values()if r.get('url')])
        value['curator_report_cleanup_v1']=cleanup
    current.templates_json = json.dumps(value, ensure_ascii=False)


def report_payloads(event, context):
    from src.services.historical_source_details import actual_dates, HistoricalSourceMetadataError
    if not reporting_enabled(event):
        return [], 'Мероприятие исключено из отчётов кураторов'
    if event.review_status != REVIEW_ACCEPTED or event.status == 'cancelled':
        return [], 'Мероприятие не принято дирекцией'
    if not event.held_on or not event.news_url.strip():
        return [], 'Нет подтверждённой даты проведения или новости'
    if event.held_on > datetime.now(ZoneInfo('Europe/Moscow')).date():
        return [], 'Дата проведения ещё не наступила; подтверждение пока не формируется'
    try:
        historical_dates = actual_dates(event)
    except HistoricalSourceMetadataError as exc:
        return [], str(exc)
    if historical_dates and max(historical_dates['dates']) > datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat():
        return [], 'Не все фактические даты мероприятия наступили; подтверждение пока не формируется'
    order = event.latest_documents.get(DOC_ORDER)
    if order is None or not order.has_requisites or not (order.file_id or order.cloud_url):
        return [], 'Нет подписанного основания с проверенными номером и датой'
    grouped = defaultdict(list)
    for participant in actual_attendance(event.participants):
        grouped[participant['study_group_id']].append(participant)
    output = []
    groups = {row['group_id']: row for row in context.get('items', [])}
    for gid in sorted(grouped):
        group = groups.get(gid)
        if not group:
            continue
        people = sorted(grouped[gid], key=lambda p: (p['full_name'].casefold().replace('ё', 'е'), p['profile_id'] or 0))
        for curator in sorted(group.get('curators', []), key=lambda p: p['profile_id']):
            output.append({'event_id': event.id, 'event_title': event.title, 'held_on': event.held_on.isoformat(),
                'location': event.venue, 'news_url': event.news_url.strip(),
                'order': {'number': order.doc_number, 'date': order.doc_date.isoformat(), 'type': order.order_type,
                    'url': order.cloud_url or ''},
                'group_id': gid, 'group_title': group['title'], 'curator_id': curator['profile_id'],
                'curator_name': curator['full_name'], 'curator_position': curator.get('position') or '',
                'curator_subdivision': curator.get('subdivision_name') or '',
                'target_share_url': curator.get('group_folder_url') or '',
                'participants': [{'profile_id': p['profile_id'], 'full_name': p['full_name']} for p in people]})
    if historical_dates:
        for payload in output:
            payload['historical_actual_dates'] = historical_dates
    return output, '' if output else 'Нет фактических участников с действующим куратором учебной группы'


class CuratorReportWorker:
    def __init__(self, database, settings, files_client, users_client):
        self.database, self.settings, self.files, self.users = database, settings, files_client, users_client
        self.task = None

    def start(self):
        if self.settings.cloud_folders_enabled:
            self.task = asyncio.create_task(self.run())

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    async def run(self):
        while True:
            try:
                if await self.tick():
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception('Curator report worker failed; will retry')
            await asyncio.sleep(3)

    async def tick(self):
        async with self.database.session() as session:
            now = datetime.now(timezone.utc)
            job = await session.scalar(select(EventIntegrationJob).where(EventIntegrationJob.done_at.is_(None),
                EventIntegrationJob.next_attempt_at <= now, EventIntegrationJob.payload_json.contains(JOB_MARKER))
                .order_by(EventIntegrationJob.id).limit(1).with_for_update(skip_locked=True))
            if job is None:
                return False
            if json.loads(job.payload_json).get('kind') != 'curator_reports':
                return False
            if not await reporting_lock(session, job.event_id):
                return False
            # The reporting advisory lock spans this tick through commit. A flag
            # change/owned cleanup cannot race upload or its ownership-state merge.
            # Only the outbox job is locked while conversion/cloud calls run.
            # Event edits remain responsive; result merges under a short lock.
            event = await session.scalar(select(Event).where(Event.id == job.event_id))
            if event is None:
                if await session.scalar(select(Event.id).where(Event.id == job.event_id)) is None:
                    job.done_at = now
                return False
            if not metadata_is_object(event):
                job.done_at = now
                job.last_error = 'Метаданные мероприятия требуют проверки; подтверждение не формировалось'
                return True
            if not reporting_enabled(event):
                job.done_at = now
                job.last_error = ''
                return True
            await EventRepository(session).load_relations(event)
            snapshot_time = event.updated_at
            value = metadata(event)
            state = value.get(KEY) or {'reports': []}
            try:
                group_ids = sorted({p['study_group_id'] for p in actual_attendance(event.participants)})
                context = await self.users.event_group_context(group_ids) if group_ids else {'items': []}
                payloads, reason = report_payloads(event, context)
                if reason:
                    retry_at=future_report_retry_at(event,now)
                    state.update(status='pending' if retry_at else 'blocked', error=reason)
                    job.done_at = None if retry_at else now
                    if retry_at:job.next_attempt_at=retry_at
                else:
                    records = {str(row['curator_id']) + ':' + str(row['group_id']): row for row in state.get('reports', [])}
                    processed_one = False
                    for payload in payloads:
                        key = str(payload['curator_id']) + ':' + str(payload['group_id'])
                        record = records.setdefault(key, {'curator_id': payload['curator_id'], 'group_id': payload['group_id']})
                        if not payload['target_share_url']:
                            record.update(status='blocked', error_code='destination_missing', error='Не подтверждена личная папка куратора для этой группы')
                            continue
                        content = make_report_docx(payload)
                        fingerprint = hashlib.sha256(content).hexdigest()
                        target_hash = hashlib.sha256(payload['target_share_url'].encode()).hexdigest()
                        if (record.get('fingerprint') == fingerprint and record.get('target_hash') == target_hash
                                and (record.get('status') == 'done' or record.get('status') == 'blocked' and record.get('error_code') == 'input')):
                            continue
                        if processed_one:
                            continue
                        # Exactly one PDF per tick keeps accepted-event locks bounded.
                        filename = report_filename(payload, fingerprint)
                        await session.refresh(event, attribute_names=['review_status', 'status', 'updated_at'])
                        if (event.review_status != REVIEW_ACCEPTED or event.status == 'cancelled'
                                or as_utc(event.updated_at) != as_utc(snapshot_time)):
                            break  # No publication from a stale or withdrawn basis.
                        try:
                            result = await self.files.store_curator_report(content=content, filename=filename,
                                target_share_url=payload['target_share_url'], fingerprint=fingerprint)
                        except CuratorReportInputError as exc:
                            record.update(status='blocked', error_code='input', error=str(exc), fingerprint=fingerprint, target_hash=target_hash)
                            processed_one = True
                            continue
                        if record.get('url') and record.get('fingerprint') != fingerprint:
                            history = record.setdefault('history', [])
                            history.append({k: record[k] for k in ('url', 'fingerprint', 'filename') if k in record})
                        record.update(status='done', error='', error_code='', fingerprint=fingerprint, target_hash=target_hash, url=result['url'], filename=filename,
                            participants=len(payload['participants']), created_at=now.isoformat(),
                            snapshot_event_updated_at=as_utc(snapshot_time).isoformat())
                        processed_one = True
                    state['reports'] = list(records.values())
                    pending = any(p['target_share_url'] and records[str(p['curator_id']) + ':' + str(p['group_id'])].get('status') not in ('done', 'blocked') for p in payloads)
                    # A changed payload not processed this tick must remain pending.
                    for p in payloads:
                        r = records[str(p['curator_id']) + ':' + str(p['group_id'])]
                        if p['target_share_url'] and (r.get('fingerprint') != hashlib.sha256(make_report_docx(p)).hexdigest()
                                or r.get('target_hash') != hashlib.sha256(p['target_share_url'].encode()).hexdigest()):
                            pending = True
                    blocked = any(records[str(p['curator_id']) + ':' + str(p['group_id'])].get('status') == 'blocked' for p in payloads)
                    state.update(status='pending' if pending else 'blocked' if blocked else 'done', error='Часть подтверждений требует проверки; причина указана в соответствующей записи' if blocked else '')
                    if not pending:
                        job.done_at = now
                    job.last_error = ''
                await persist_state(session, event, state, snapshot_time, job, now)
            except Exception as exc:
                state.update(status='pending', error='Подтверждение сохранено в очереди; временная ошибка формирования или облака')
                job.attempts += 1
                job.last_error = type(exc).__name__ + ': ' + str(exc)[:600]
                job.next_attempt_at = now + timedelta(seconds=min(900, 2 ** min(job.attempts + 1, 9)))
                await persist_state(session, event, state, snapshot_time, job, now)
                logger.warning('Curator report job %s failed: %s', job.id, job.last_error)
            return True
