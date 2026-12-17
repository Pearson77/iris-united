"""Import only a complete, independently read-back portal catalog.

Dry run by default. --activate requires the combined reviewed SHA256 printed
by the dry run. No real messages, SMTP calls or browser writes are performed.
"""
import argparse
import asyncio
import json
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.config import get_settings
from src.core.database import make_engine
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES
from src.db.models import MailingCatalogState, MailingCatalogVersion, StudyGroup, Subdivision, DataImportAudit
from src.services.mailing_catalog import current_roster_members, document_digest, validate_catalog


async def department_assignments(db, definition):
    """One source department per leaf; NEVER move a whole shared direction."""
    departments = list(await db.scalars(select(Subdivision)))
    groups = list(await db.scalars(select(StudyGroup)))
    by_title = {g.title.strip().upper(): g for g in groups}
    by_alias = {n["address"]: n for n in definition["lists"]}
    assigned, department_aliases, changes = {}, {}, []
    for node in definition["lists"]:
        if node["kind"] != "department":
            continue
        candidates = [s for s in departments if s.type in SUBDIVISION_DEPARTMENT_TYPES and
                      s.short_name.strip().casefold() == node.get("abbreviation", "").strip().casefold()]
        if len(candidates) != 1:
            raise ValueError("Кафедра списка не сопоставлена однозначно")
        department = candidates[0]
        if department.id in department_aliases:
            raise ValueError("Два списка одной кафедры")
        department_aliases[department.id] = (department, node["address"])
        for address in node["members"]:
            leaf = by_alias.get(address)
            if not leaf or leaf["kind"] != "group":
                raise ValueError("Кафедральный список должен содержать учебные группы")
            group = by_title.get(leaf["group"].strip().upper())
            if not group or group.id in assigned:
                raise ValueError("Группа отсутствует или назначена нескольким кафедрам")
            assigned[group.id] = (group, department.id)
            if group.effective_subdivision_id != department.id:
                changes.append({"group_id": group.id, "group": group.title,
                    "direction_id": group.direction_id, "from_department_id": group.effective_subdivision_id,
                    "to_department_id": department.id})
    expected = {by_title[n["group"].strip().upper()].id for n in definition["lists"] if n["kind"] == "group"}
    if set(assigned) != expected:
        raise ValueError("Не каждая группа имеет подтверждённую кафедру")
    return assigned, department_aliases, changes


async def import_catalog(db, definition, observation, *, activate=False, expected_digest=None):
    digest = document_digest({"definition": definition, "observation": observation})
    titles, members = await current_roster_members(db)
    aliases, errors = validate_catalog(definition, observation, titles, members)
    assignments, department_aliases, changes = await department_assignments(db, definition)
    result = {"group_department_changes": changes, "activate": activate, "version": digest, "verified": len(aliases),
              "expected": len(definition.get("lists", [])), "errors": errors}
    if not activate:
        return result
    if expected_digest != digest:
        raise ValueError("Нужен SHA256 проверенной пары каталог/наблюдение")
    if not aliases or observation.get("complete") is not True or errors or len(aliases) != len(definition.get("lists", [])):
        raise ValueError("Активация требует полного точного чтения всех сохранённых списков и текущего учебного реестра")
    if not await db.get(MailingCatalogVersion, digest):
        db.add(MailingCatalogVersion(id=digest, definition=definition, observation=observation))
        await db.flush()
    state = await db.get(MailingCatalogState, 1)
    if state:
        state.version_id = digest
    else:
        db.add(MailingCatalogState(id=1, version_id=digest))
    by_title = {g.title.strip().upper(): g for g in await db.scalars(select(StudyGroup))}
    old_fields = {g.id: {"mailing_email": g.mailing_email, "subdivision_id": g.subdivision_id} for g in by_title.values()}
    for group in by_title.values():
        if (group.mailing_email or "").strip().casefold().endswith("-solovev_aa@mirea.ru"):
            group.mailing_email = ""
    for node in definition["lists"]:
        if node["kind"] == "group":
            by_title[node["group"].strip().upper()].mailing_email = node["address"]
    for group, department_id in assignments.values():
        group.subdivision_id = department_id
    for subdivision, address in department_aliases.values():
        subdivision.mailing_email = address
    db.add(DataImportAudit(kind="mailing_catalog", source_sha256=digest,
        payload={"old_group_fields": old_fields, "group_department_changes": changes,
                 "version": digest, "definition_source": definition.get("source_manifest", [])}))
    await db.flush()
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("definition", type=Path)
    parser.add_argument("observation", type=Path)
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    definition = json.loads(args.definition.read_text(encoding="utf-8-sig"))
    observation = json.loads(args.observation.read_text(encoding="utf-8-sig"))
    engine = make_engine(get_settings().database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            result = await import_catalog(db, definition, observation, activate=args.activate, expected_digest=args.expected_sha256)
            if args.activate:
                await db.commit()
            else:
                await db.rollback()
            print(json.dumps(result, ensure_ascii=False))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
