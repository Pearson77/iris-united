"""Read-only birthdays for current students and historical graduated cohorts."""
from __future__ import annotations

from calendar import isleap
from datetime import date
import re
from sqlalchemy import extract, select
from src.db.models import Profile, ProfileAlias, StudyGroup, CHANNEL_MAX
from src.services.broadcast_policy import education_groups, group_rule_reason, STUDENT_ROLES


def graduated_group(group, on: date) -> bool:
    """A completed admission cohort; stored final-course snapshots stay valid.

    This is birthday eligibility only. It never grants current education,
    reactivates profiles or changes the general broadcast audience.
    """
    if group is None or group_rule_reason(group):
        return False
    match = re.fullmatch(r"([А-ЯЁ]+)-[0-9]{2}-([0-9]{2})", (group.title or "").strip().upper())
    duration = {"bachelor": 4, "master": 2, "specialist": 6, "postgraduate": 4}.get(group.education_level)
    if match is None or duration is None:
        return False
    academic_year = on.year - (on.month < 9)
    started = 2000 + int(match.group(2))
    return academic_year - started >= duration


async def historical_alias_groups(session, canonical_ids):
    """Use retained group provenance of approved aliases; never greet shadows."""
    if not canonical_ids:
        return {}
    aliases = dict((await session.execute(select(ProfileAlias.profile_id, ProfileAlias.canonical_profile_id))).all())
    source_ids = []
    targets = {}
    for source in aliases:
        target, seen = source, set()
        while target in aliases and target not in seen:
            seen.add(target)
            target = aliases[target]
        if target in seen or target not in canonical_ids:
            continue
        source_ids.append(source)
        targets[source] = target
    if not source_ids:
        return {}
    rows = (await session.execute(select(Profile.id, StudyGroup)
        .join(StudyGroup, StudyGroup.id == Profile.study_group_id)
        .where(Profile.id.in_(source_ids)))).unique().all()
    result = {}
    for source_id, group in rows:
        result.setdefault(targets[source_id], []).append(group)
    return result


def birthday_on(born: date, on: date) -> bool:
    if born > on:
        return False
    month, day = born.month, born.day
    if month == 2 and day == 29 and not isleap(on.year):
        day = 28
    return (month, day) == (on.month, on.day)


def can_edit_birthday_greetings(context, profile) -> bool:
    return bool(context is not None and context.is_active and (
        context.profile_id == profile.id or context.can_update_profile(profile)))


async def canonical_profile_id(session, profile_id: int) -> int:
    seen = set()
    while profile_id not in seen:
        seen.add(profile_id)
        target = await session.scalar(select(ProfileAlias.canonical_profile_id)
            .where(ProfileAlias.profile_id == profile_id))
        if target is None:
            return profile_id
        profile_id = target
    raise RuntimeError("Profile alias cycle")


async def candidates(session, on: date, profile_id: int | None = None) -> list[dict]:
    conditions = [Profile.birthday_greetings_enabled.is_(True), Profile.birth_date.is_not(None),
        ~select(ProfileAlias.profile_id).where(ProfileAlias.profile_id == Profile.id)
            .correlate(Profile).exists()]
    days = [on.day]
    if on.month == 2 and on.day == 28 and not isleap(on.year):
        days.append(29)
    conditions += [extract('month', Profile.birth_date) == on.month,
        extract('day', Profile.birth_date).in_(days)]
    if profile_id is not None:
        conditions.append(Profile.id == await canonical_profile_id(session, profile_id))
    profiles = (await session.scalars(select(Profile).where(*conditions).order_by(Profile.id))).unique().all()
    # Only actual historical students enter the additional cohort branch.
    # Employee-only profiles cannot become students merely by being inactive.
    historical_students = {p.id for p in profiles if set(p.role_codes) & STUDENT_ROLES}
    alias_groups = await historical_alias_groups(session, historical_students)
    from src.services.birthday_historical_groups import historical_birthday_groups
    purpose_groups = await historical_birthday_groups(session, profiles, on, group_is_graduated=graduated_group)
    result = []
    for p in profiles:
        if not birthday_on(p.birth_date, on):
            continue
        account = next((a for a in p.messenger_accounts if a.channel == CHANNEL_MAX
            and a.user_id == p.max_user_id), None)
        groups = {g.id: g for g in education_groups(p)} if p.is_active else {}
        if p.id in historical_students:
            historical = [p.study_group, *(link.study_group for link in p.broadcast_enrollments),
                          *alias_groups.get(p.id, []), *purpose_groups.get(p.id, [])]
            groups.update({g.id: g for g in historical if graduated_group(g, on)})
        for g in sorted(groups.values(), key=lambda group: group.id):
            result.append({'profile_id': p.id, 'first_name': p.first_name,
                'last_name': p.surname, 'birth_date': p.birth_date.isoformat(),
                'birthday_greetings_enabled': True, 'study_group_id': g.id,
                'study_group_name': g.title,
                'max_user_id': str(p.max_user_id) if p.max_user_id is not None else None,
                'max_first_name': account.first_name if account else '',
                'max_last_name': account.last_name if account else ''})
    return result
