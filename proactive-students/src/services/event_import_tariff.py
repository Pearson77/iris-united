"""Prepare an immutable zero tariff before an import's first attendance sync.

No roster/ledger/history writes here. The shared per-event lock serializes this
with normal participant sync and admin tariff changes, including absent rows.
"""
from sqlalchemy import select, text
from src.db.models import EventImportTariff, PointTransaction, SOURCE_EVENT, Semester, SEMESTER_ACTIVE, TrackedEvent


class ImportTariffConflict(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


async def lock_event(session, event_id):
    if session.bind.dialect.name == 'postgresql':
        await session.execute(text('SELECT pg_advisory_xact_lock(:namespace, :event_id)'),
                              {'namespace': 17012026, 'event_id': event_id})
    return await session.scalar(select(TrackedEvent).where(TrackedEvent.event_id == event_id).with_for_update().execution_options(populate_existing=True))


async def prepare_import_tariff(session, *, event_id, canonical_event_id, source_fingerprint, points):
    # Service validation also protects direct internal Python callers.
    if type(event_id) is not int or not 0 < event_id <= 2**31 - 1 or type(canonical_event_id) is not int or canonical_event_id != event_id:
        raise ValueError('canonical_event_id must equal the positive canonical path event ID')
    import re
    if type(points) is not int or points != 0 or not isinstance(source_fingerprint, str) or re.fullmatch('[0-9a-f]{64}', source_fingerprint) is None:
        raise ValueError('Only literal zero and an exact lowercase SHA256 fingerprint are permitted')
    tracked = await lock_event(session, event_id)
    binding = await session.get(EventImportTariff, event_id)
    has_ledger = await session.scalar(select(PointTransaction.id).where(PointTransaction.source == SOURCE_EVENT, PointTransaction.source_ref == str(event_id)).limit(1))
    if binding is not None:
        if binding.source_fingerprint != source_fingerprint:
            raise ImportTariffConflict('import_fingerprint_conflict')
        if tracked is None or tracked.points != 0 or has_ledger is not None:
            raise ImportTariffConflict('import_zero_policy_conflict')
        # A matching completed zero import may now be in a closed semester.
        # A retry is read-only and must not touch history or composition.
        return {'status': 'preserved', 'event_id': event_id, 'points': 0, 'source_fingerprint': source_fingerprint}
    if has_ledger is not None:
        raise ImportTariffConflict('existing_event_ledger')
    if tracked is not None:
        semester = await session.get(Semester, tracked.semester_id) if tracked.semester_id else None
        if semester is not None and semester.status != SEMESTER_ACTIVE:
            raise ImportTariffConflict('existing_closed_semester')
        if tracked.points != 0:
            raise ImportTariffConflict('existing_positive_or_default_tariff')
        if tracked.participants_count or tracked.participants or tracked.semester_id is not None or tracked.held_on is not None:
            raise ImportTariffConflict('existing_event_composition')
    else:
        tracked = TrackedEvent(event_id=event_id, points=0, participants=[], participants_count=0)
        session.add(tracked)
        await session.flush()
    session.add(EventImportTariff(event_id=event_id, source_fingerprint=source_fingerprint))
    await session.flush()
    return {'status': 'prepared', 'event_id': event_id, 'points': 0, 'source_fingerprint': source_fingerprint}
