"""Exact-ID broadcast roster import. Dry run by default; never edits roles/login.

Run inside users-service after schema migration. --apply additionally requires
the SHA256 of the reviewed plan. Import this function in isolated tests; do not
point tests at a deployed DATABASE_URL.
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.config import get_settings
from src.core.database import make_engine
from src.db.models import BroadcastEnrollment, Profile, StudyGroup, DataImportAudit
from src.services.broadcast_policy import group_rule_reason, STUDENT_ROLES

AUTO_REASON = "Учебный реестр: "


async def apply_plan(db, plan, *, apply=False):
    groups = list(await db.scalars(select(StudyGroup)))
    profiles = list(await db.scalars(select(Profile)))
    by_id = {p.id: p for p in profiles}
    by_title = {}
    for group in groups:
        by_title.setdefault(group.title.strip().upper(), []).append(group)
    true_ids = set(plan["proposed_education_override"]["true_profile_ids"])
    false_ids = set(plan["proposed_education_override"]["false_profile_ids"])
    if true_ids & false_ids or not true_ids | false_ids <= by_id.keys():
        raise ValueError("Пересекающиеся или неизвестные идентификаторы профилей")
    if any(set(by_id[pid].role_codes) - STUDENT_ROLES for pid in false_ids):
        raise ValueError("У исключаемого профиля появились служебные роли: требуется новая сверка")
    decisions = plan["source_confirmed_allowed_profiles"]
    if {row["profile_id"] for row in decisions} != true_ids:
        raise ValueError("Подтверждённые записи не совпадают с разрешёнными идентификаторами")
    source_sha = plan["sources"][0]["sha256"]
    if len(source_sha) != 64:
        raise ValueError("Не указан SHA256 исходного реестра")
    links, allowed_groups = set(), set()
    for row in decisions:
        for enrollment in row["allowed_source_records"]:
            found = by_title.get(enrollment["group"].strip().upper(), [])
            if len(found) != 1:
                raise ValueError("Допустимая группа отсутствует или неоднозначна: " + enrollment["group"])
            group = found[0]
            # Existing automatic suppression may be obsolete after a newer
            # source decision. Explicit/manual suppression is never erased.
            old_flag = group.broadcast_suppressed
            if group.broadcast_suppression_reason.startswith(AUTO_REASON):
                group.broadcast_suppressed = False
            reason = group_rule_reason(group)
            group.broadcast_suppressed = old_flag
            if reason:
                raise ValueError("Допустимая запись противоречит правилу группы: " + group.title)
            links.add((row["profile_id"], group.id))
            allowed_groups.add(group.id)
    if {pid for pid, _ in links} != true_ids:
        raise ValueError("У разрешённого профиля нет подтверждённой учебной связи")
    denied_groups = {}
    for row in [*plan["groups"], *plan["status_postgraduate_extension"]["groups"]]:
        matches = [g for g in groups if g.id == row["group_id"] and g.title == row["group"]]
        if len(matches) != 1 or row["group_id"] in allowed_groups:
            raise ValueError("Идентификатор исключённой группы изменился или пересекается с разрешёнными")
        denied_groups[row["group_id"]] = row["reason"]
    current_by_profile = {}
    for pid, gid in links:
        current_by_profile.setdefault(pid, set()).add(gid)
    primary_changes = [{"profile_id": pid, "from_group_id": by_id[pid].study_group_id,
                        "to_group_id": next(iter(gids))}
                       for pid, gids in sorted(current_by_profile.items())
                       if len(gids) == 1 and by_id[pid].study_group_id != next(iter(gids))]
    parallel_profiles = [{"profile_id": pid, "group_ids": sorted(gids)}
                         for pid, gids in sorted(current_by_profile.items()) if len(gids) > 1]
    result = {"primary_group_changes": primary_changes, "parallel_enrollments": parallel_profiles, "apply": apply, "allowed_profiles": len(true_ids), "denied_profiles": len(false_ids),
              "allowed_groups": len(allowed_groups), "denied_groups": len(denied_groups),
              "enrollments": len(links), "source_sha256": source_sha}
    if not apply:
        await db.rollback()
        return result
    if primary_changes:
        db.add(DataImportAudit(kind="primary_study_group", source_sha256=source_sha,
            payload={"changes": primary_changes, "parallel_unchanged": parallel_profiles}))
    for change in primary_changes:
        by_id[change["profile_id"]].study_group_id = change["to_group_id"]
    for profile in profiles:
        profile.broadcast_education_allowed = True if profile.id in true_ids else False if profile.id in false_ids else None
        if profile.broadcast_suppression_reason.startswith(AUTO_REASON):
            profile.broadcast_suppressed = False
            profile.broadcast_suppression_reason = ""
        if profile.id in false_ids and not profile.broadcast_suppressed:
            profile.broadcast_suppressed = True
            profile.broadcast_suppression_reason = AUTO_REASON + "нет разрешённой действующей учебной записи"
    for group in groups:
        group.broadcast_roster_verified = group.id in allowed_groups
        if group.broadcast_suppression_reason.startswith(AUTO_REASON):
            group.broadcast_suppressed = False
            group.broadcast_suppression_reason = ""
        if group.id in denied_groups and not group.broadcast_suppressed:
            group.broadcast_suppressed = True
            group.broadcast_suppression_reason = (AUTO_REASON + denied_groups[group.id])[:255]
    await db.execute(delete(BroadcastEnrollment))
    db.add_all(BroadcastEnrollment(profile_id=pid, study_group_id=gid, source_sha256=source_sha)
               for pid, gid in sorted(links))
    await db.flush()
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    args = parser.parse_args()
    content = args.plan.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if args.apply and args.expected_plan_sha256 != digest:
        raise ValueError("Для записи требуется SHA256 именно проверенного плана")
    engine = make_engine(get_settings().database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            result = await apply_plan(db, json.loads(content), apply=args.apply)
            if args.apply:
                await db.commit()
            print(json.dumps({**result, "plan_sha256": digest}, ensure_ascii=False))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
