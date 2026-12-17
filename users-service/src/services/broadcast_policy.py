"""Broadcast eligibility only: never use this for login or service messages."""
import hashlib
import re

EXCLUDED_PREFIXES = frozenset({"ЭПБО", "ЭПМО", "ТЛБО", "ТЛМО", "ЭМБО", "ЭММО"})
STUDENT_ROLES = frozenset({"student", "student_curator"})
CONTROL_EMAIL = "control@example.org"


def group_rule_reason(group) -> str:
    if group is None:
        return "Учебная группа не подтверждена"
    if getattr(group, "broadcast_suppressed", False):
        return getattr(group, "broadcast_suppression_reason", "") or "Группа исключена из рассылок"
    match = re.fullmatch(r"([А-ЯЁ]+)-\d{2}-\d{2}", (group.title or "").strip().upper())
    if not match:
        return "Учебная группа не подтверждена"
    prefix = match.group(1)
    if group.education_level == "postgraduate" or prefix.endswith("АО"):
        return "Аспирантура исключена из рассылок"
    if not prefix.endswith("О") or prefix in EXCLUDED_PREFIXES:
        return "Учебная группа исключена из рассылок ИРИП"
    return ""


def group_reason(group) -> str:
    reason = group_rule_reason(group)
    if reason:
        return reason
    if not getattr(group, "broadcast_roster_verified", False):
        return "Группа не подтверждена действующим учебным реестром"
    return ""


def education_groups(profile) -> list:
    override = getattr(profile, "broadcast_education_allowed", None)
    if override is not True:
        return []
    groups = [link.study_group for link in profile.broadcast_enrollments]
    return sorted({g.id: g for g in groups if g is not None and not group_reason(g)}.values(), key=lambda g: g.id)


def profile_reason(profile, *, student_audience=False) -> str:
    if profile is None:
        return "Получатель не подтверждён"
    if getattr(profile, "broadcast_suppressed", False):
        return getattr(profile, "broadcast_suppression_reason", "") or "Получатель исключён из рассылок"
    if not profile.is_active:
        return "Профиль получателя неактивен"
    roles = set(profile.role_codes)
    if not roles:
        return "Роль получателя не подтверждена"
    needs_education = student_audience or (bool(roles & STUDENT_ROLES) and not roles - STUDENT_ROLES)
    if needs_education and not education_groups(profile):
        return "Нет разрешённой действующей учебной записи"
    return ""


def membership_fingerprint(group, profiles) -> str:
    """Digest of exact allowed leaf members, including the requested control.

    Portal import must independently verify those addresses before storing this
    digest. A changed/suppressed profile invalidates an existing verification.
    """
    members = {CONTROL_EMAIL}
    for profile in profiles:
        if profile_reason(profile, student_audience=True):
            continue
        if group.id not in {g.id for g in education_groups(profile)}:
            continue
        members.update(c.value.strip().casefold() for c in profile.contacts
                       if c.type == "email" and c.value and "@" in c.value)
    payload = "\n".join([str(group.id), (group.mailing_email or "").strip().casefold(), *sorted(members)])
    return hashlib.sha256(payload.encode()).hexdigest()


def broadcast_subdivision_ids(profile):
    ids = set(profile.subdivision_ids) if set(profile.role_codes) - STUDENT_ROLES else set()
    ids.update(group_subdivision_id(g) for g in education_groups(profile) if group_subdivision_id(g) is not None)
    return ids


def group_subdivision_id(group):
    override = getattr(group, "subdivision_id", None)
    return override if override is not None else (group.direction.subdivision_id if group.direction else None)
