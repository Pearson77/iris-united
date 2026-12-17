"""Apply exact reviewed source group metadata; never alter a shared program.

Dry run is default. Missing/ambiguous source fields stay unchanged. The command
requires the reviewed plan SHA for writes and records old/new values atomically.
"""
import argparse
import asyncio
import hashlib
import json
import re
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.config import get_settings
from src.core.database import make_engine
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES
from src.db.models import StudyGroup, Direction, DirectionProfile, Subdivision, DataImportAudit
from src.services.mailing_catalog import document_digest


def normalized(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


async def import_structure(db, plan, *, apply=False):
    rows = plan["groups"]
    ids = [int(row["group_id"]) for row in rows]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Пустой или повторяющийся список групп")
    groups = {g.id: g for g in await db.scalars(select(StudyGroup).where(StudyGroup.id.in_(ids)).with_for_update(of=StudyGroup))}
    if groups.keys() != set(ids):
        raise ValueError("Состав групп изменился")
    updates, review = [], []
    for row in rows:
        group, expected, proposed, source = groups[row["group_id"]], row["expected_current"], row["proposed_fields"], row["authoritative"]
        if group.title != expected["title"] or group.slug != expected["slug"] or normalized(group.title) != normalized(row["group"]):
            raise ValueError("Идентичность группы изменилась")
        allowed = {"course", "education_level", "subdivision_id", "profile_id", "direction_id"}
        if set(proposed) - allowed:
            raise ValueError("Недопустимое поле импорта")
        for field in allowed:
            current = getattr(group, field)
            if current != expected.get(field) and current != proposed.get(field, expected.get(field)):
                raise ValueError("Текущие поля группы изменились после сверки")
        if "course" in proposed and (source["courses"] != [proposed["course"]] or not isinstance(proposed["course"], int) or proposed["course"] < 1):
            raise ValueError("Курс не подтверждён единственным значением исходного Excel")
        if "education_level" in proposed and source["education_levels"] != [proposed["education_level"]]:
            raise ValueError("Уровень образования неоднозначен")
        for field, model in (("profile_id", DirectionProfile), ("direction_id", Direction)):
            if field not in proposed:
                continue
            target = await db.get(model, proposed[field])
            code = getattr(target, "direction_code" if field == "profile_id" else "code", None)
            if target is None or source["direction_codes"] != [code] or len(source["programs"]) != 1 or normalized(target.name) != normalized(source["programs"][0]):
                raise ValueError("Программа/направление изменились после сверки")
        if "subdivision_id" in proposed:
            department = await db.get(Subdivision, proposed["subdivision_id"])
            source_name = re.sub(r"\s*\(Кафедра\)\s*$", "", source["department"])
            if department is None or department.type not in SUBDIVISION_DEPARTMENT_TYPES or normalized(department.name) != normalized(source_name):
                raise ValueError("Кафедра изменилась после сверки")
        changes = {field: {"old": getattr(group, field), "new": value} for field, value in proposed.items() if getattr(group, field) != value}
        if changes:
            updates.append({"group_id": group.id, "fields": changes})
        if row.get("review_reasons"):
            review.append({"group_id": group.id, "reasons": row["review_reasons"]})
    if apply:
        for update in updates:
            for field, values in update["fields"].items():
                setattr(groups[update["group_id"]], field, values["new"])
        db.add(DataImportAudit(kind="group_structure", source_sha256=document_digest(plan),
            payload={"sources": plan["sources"], "updates": updates, "unresolved_unchanged": review}))
        await db.flush()
    return {"apply": apply, "groups": len(rows), "updates": updates, "unresolved_unchanged": review}


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    args = parser.parse_args()
    raw = args.plan.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if args.apply and args.expected_plan_sha256 != digest:
        raise ValueError("Нужен SHA256 проверенного плана структуры")
    engine = make_engine(get_settings().database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            result = await import_structure(db, json.loads(raw), apply=args.apply)
            if args.apply:
                await db.commit()
            else:
                await db.rollback()
            print(json.dumps({**result, "plan_sha256": digest}, ensure_ascii=False))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
