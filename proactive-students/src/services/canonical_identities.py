"""Resolve reviewed person aliases locally; never grant messenger or site access."""
from sqlalchemy import select
from src.db.models import ApprovedProfileAlias


async def canonical_ids(session, profile_ids):
    ids = list(dict.fromkeys(int(pid) for pid in profile_ids))
    if not ids:
        return {}
    # Request-scoped only. Bulk event sync warms this once for all participants.
    # PostgreSQL write triggers still enforce identity if activation races a request.
    info = getattr(session, 'info', None)
    cache = info.setdefault('approved_person_ids', {}) if isinstance(info, dict) else {}
    missing = [pid for pid in ids if pid not in cache]
    if not missing:
        return {pid: cache[pid] for pid in ids}
    rows = (await session.execute(select(ApprovedProfileAlias.profile_id,
        ApprovedProfileAlias.canonical_profile_id).where(
            ApprovedProfileAlias.enabled.is_(True), ApprovedProfileAlias.profile_id.in_(missing)))).all()
    result = {pid: pid for pid in missing}
    aliases = dict(rows)
    if aliases:
        targets = set(aliases.values())
        chained = await session.scalar(select(ApprovedProfileAlias.profile_id).where(
            ApprovedProfileAlias.enabled.is_(True), ApprovedProfileAlias.profile_id.in_(targets)).limit(1))
        if chained is not None or any(old == new for old, new in aliases.items()):
            raise ValueError("Approved person aliases must be direct")
        result.update(aliases)
        result.update({pid: pid for pid in targets})
    cache.update(result)
    return {pid: cache[pid] for pid in ids}


async def canonical_id(session, profile_id):
    return (await canonical_ids(session, [profile_id]))[int(profile_id)]
