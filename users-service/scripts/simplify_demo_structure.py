"""Simplify hack_users only. Dry run by default; create database backups first.

Run with the demo users-service environment and --output plan.json. Use --verify
to exercise every write and roll back all six databases. Apply the
reviewed plan with --apply --expected-plan-sha256 <printed digest>. This is an
operator command, deliberately not a migration applied to every installation.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

ADMINISTRATION = {"администрация сайта", "директорат", "учебный отдел"}
SCIENTIFIC_CODE = re.compile(r"^[1-9]\.\d+\.\d+$")


def normalized(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def postgraduate_group(group):
    title = re.sub(r"[\s‐‑–—]", "-", group["title"].upper())
    return group.get("education_level") == "postgraduate" or bool(
        re.fullmatch(r"[А-ЯЁA-Z]{2}[АA][ОO]-\d{2}-\d{2}", title)
    )


def make_plan(units, directions, catalog, programs, groups, people, memberships, curators, admins):
    by_unit = {u["id"]: u for u in units}
    keep = {
        u["id"] for u in units
        if normalized(u["name"]) in ADMINISTRATION
        or (u["type"] == "department" and not re.search(r"базов\w*\s+кафедр", normalized(u["name"])))
    }
    if {normalized(by_unit[i]["name"]) for i in keep} & ADMINISTRATION != ADMINISTRATION:
        raise ValueError("All three administrative subdivisions must exist")
    removed_units = set(by_unit) - keep
    removed_codes = {d["code"] for d in catalog if SCIENTIFIC_CODE.fullmatch(d["code"] or "")}
    removed_programs = {p["id"] for p in programs if p["direction_code"] in removed_codes}
    removed_directions = {
        d["id"] for d in directions
        if d["subdivision_id"] in removed_units
        or SCIENTIFIC_CODE.fullmatch(d["code"] or "")
        or d.get("catalog_profile_id") in removed_programs
    }
    removed_groups = {
        g["id"] for g in groups
        if postgraduate_group(g) or g["direction_id"] in removed_directions
        or g.get("subdivision_id") in removed_units
        or g.get("profile_id") in removed_programs
    }
    academic_office = next(u["id"] for u in units if normalized(u["name"]) == "учебный отдел")
    office_children = set()
    for uid in removed_units:
        parent, seen = by_unit[uid].get("parent_id"), set()
        while parent is not None and parent not in seen:
            if parent == academic_office:
                office_children.add(uid)
                break
            seen.add(parent)
            parent = by_unit.get(parent, {}).get("parent_id")
    transfer_people = {m["profile_id"] for m in memberships if m["subdivision_id"] in office_children}
    bound_removed = {m["profile_id"] for m in memberships if m["subdivision_id"] in removed_units}
    bound_removed |= {c["profile_id"] for c in curators if c["study_group_id"] in removed_groups}
    bound_retained = {m["profile_id"] for m in memberships if m["subdivision_id"] in keep}
    bound_retained |= {c["profile_id"] for c in curators if c["study_group_id"] not in removed_groups}
    removed_people = {
        p["id"] for p in people
        if p["id"] not in admins and (
            p["study_group_id"] in removed_groups
            or (p["study_group_id"] is None and p["id"] in bound_removed - bound_retained - transfer_people)
        )
    }
    parent_updates = []
    for uid in sorted(keep):
        old = parent = by_unit[uid].get("parent_id")
        seen = {uid}
        while parent is not None and parent not in keep:
            if parent in seen:
                raise ValueError("Subdivision hierarchy contains a cycle")
            seen.add(parent)
            parent = by_unit.get(parent, {}).get("parent_id")
        if parent == uid:
            raise ValueError("Self-parent subdivision")
        if old != parent:
            parent_updates.append({"id": uid, "parent_id": parent})
    return {
        "retained_subdivision_ids": sorted(keep),
        "removed_subdivisions": [{k: by_unit[i][k] for k in ("id", "name", "type")} for i in sorted(removed_units)],
        "removed_direction_ids": sorted(removed_directions),
        "removed_catalog_codes": sorted(removed_codes),
        "removed_program_ids": sorted(removed_programs),
        "removed_groups": [{"id": g["id"], "title": g["title"]} for g in groups if g["id"] in removed_groups],
        "removed_profile_ids": sorted(removed_people),
        "postgraduate_group_count": sum(postgraduate_group(g) for g in groups),
        "removed_student_count": sum(p["study_group_id"] in removed_groups for p in people),
        "academic_office_id": academic_office,
        "office_child_ids": sorted(office_children),
        "office_transfer_profile_ids": sorted(transfer_people - removed_people),
        "parent_updates": parent_updates,
        "remaining": {"subdivisions": len(keep), "directions": len(directions)-len(removed_directions),
                      "groups": len(groups)-len(removed_groups), "profiles": len(people)-len(removed_people)},
    }


async def inspect(conn):
    async def rows(table, columns):
        return [dict(r) for r in await conn.fetch(f"SELECT {columns} FROM users.{table} ORDER BY 1")]
    admins = set(await conn.fetchval("SELECT array_agg(DISTINCT pr.profile_id) FROM users.profile_roles pr JOIN users.roles r ON r.id=pr.role_id WHERE r.code='admin'") or [])
    return make_plan(
        await rows("subdivisions", "id,name,type,parent_id"),
        await rows("directions", "id,code,subdivision_id,catalog_profile_id"),
        await rows("catalog_directions", "code"),
        await rows("direction_profiles", "id,direction_code"),
        await rows("study_groups", "id,title,education_level,direction_id,subdivision_id,profile_id"),
        await rows("profiles", "id,study_group_id"),
        await rows("profile_subdivisions", "profile_id,subdivision_id"),
        await rows("curator_groups", "profile_id,study_group_id"), admins,
    )


async def delete_refs(conn, schema, table, column, ids):
    if not ids:
        return
    exists = await conn.fetchval("SELECT EXISTS(SELECT FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2 AND column_name=$3)", schema, table, column)
    if exists:
        await conn.execute(f'DELETE FROM "{schema}"."{table}" WHERE "{column}"=ANY($1::bigint[])', list(ids))


async def clean_related(conn, name, plan):
    people = plan["removed_profile_ids"]
    groups = [g["id"] for g in plan["removed_groups"]]
    units = [u["id"] for u in plan["removed_subdivisions"]]
    if name == "events":
        await conn.execute("DELETE FROM events.event_subdivisions WHERE subdivision_id=ANY($1::bigint[])", units)
        await conn.execute("DELETE FROM events.events e WHERE e.subdivision_id=ANY($1::bigint[]) AND NOT EXISTS(SELECT FROM events.event_subdivisions s WHERE s.event_id=e.id)", units)
        for column, ids in (("profile_id", people), ("study_group_id", groups)):
            await delete_refs(conn, "events", "event_participants", column, ids)
    elif name == "science":
        for table in ("publication_authors", "staff_identifiers", "found_publications"):
            await delete_refs(conn, "science", table, "profile_id", people)
        # Remove only demo publications whose complete author list was removed.
        await conn.execute("DELETE FROM science.publications p WHERE p.annotation='Синтетическая публикация для демонстрации раздела науки.' AND NOT EXISTS(SELECT FROM science.publication_authors a WHERE a.publication_id=p.id)")
        await conn.execute("UPDATE science.publications p SET authors=s.names,author_count=s.n FROM (SELECT publication_id,string_agg(full_name, ', ' ORDER BY id) names,count(*) n FROM science.publication_authors GROUP BY publication_id) s WHERE p.id=s.publication_id")
    elif name == "requests":
        await delete_refs(conn, "requests", "requests", "author_profile_id", people)
        await conn.execute("UPDATE requests.requests SET assignee_profile_id=NULL,assignee_name='' WHERE assignee_profile_id=ANY($1::bigint[])", people)
    elif name == "proactive":
        for table in ("point_transactions", "achievements", "prize_reservations", "semester_results", "approved_profile_aliases"):
            await delete_refs(conn, "proactive", table, "profile_id", people)
            await delete_refs(conn, "proactive", table, "study_group_id", groups)
    elif name == "files":
        # No original file objects are imported into this demo; retain shared files.
        await conn.execute("UPDATE files.stored_files SET owner_profile_id=NULL WHERE owner_profile_id=ANY($1::bigint[])", people)


async def apply_users(conn, plan):
    people, groups = plan["removed_profile_ids"], [g["id"] for g in plan["removed_groups"]]
    for pid in plan["office_transfer_profile_ids"]:
        await conn.execute("INSERT INTO users.profile_subdivisions(profile_id,subdivision_id) VALUES($1,$2) ON CONFLICT DO NOTHING", pid, plan["academic_office_id"])
    for update in plan["parent_updates"]:
        await conn.execute("UPDATE users.subdivisions SET parent_id=$1,updated_at=now() WHERE id=$2", update["parent_id"], update["id"])
    for table, column in (("profile_aliases", "canonical_profile_id"), ("approved_secondary_messenger_bindings", "canonical_profile_id"), ("approved_secondary_messenger_bindings", "owner_profile_id")):
        await delete_refs(conn, "users", table, column, people)
    await conn.execute("DELETE FROM users.profiles WHERE id=ANY($1::bigint[])", people)
    await conn.execute("DELETE FROM users.study_groups WHERE id=ANY($1::bigint[])", groups)
    await conn.execute("DELETE FROM users.directions WHERE id=ANY($1::bigint[])", plan["removed_direction_ids"])
    await conn.execute("DELETE FROM users.direction_profiles WHERE id=ANY($1::bigint[])", plan["removed_program_ids"])
    await conn.execute("DELETE FROM users.catalog_directions WHERE code=ANY($1::text[])", plan["removed_catalog_codes"])
    await conn.execute("DELETE FROM users.subdivisions WHERE id=ANY($1::bigint[])", [u["id"] for u in plan["removed_subdivisions"]])
    raw = json.dumps(plan, sort_keys=True, ensure_ascii=False)
    await conn.execute("INSERT INTO users.data_import_audits(kind,source_sha256,payload,created_at) VALUES('simplify_demo_structure',$1,$2::json,now())", hashlib.sha256(raw.encode()).hexdigest(), raw)


async def main():
    import asyncpg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--verify", action="store_true", help="Execute all changes and roll them back")
    parser.add_argument("--expected-plan-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.apply and args.verify:
        raise ValueError("Choose either apply or rollback verification")
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    if urlsplit(dsn).path != "/hack_users":
        raise ValueError("This command is restricted to the hack_users demo database")
    conn = await asyncpg.connect(dsn)
    transactions = []
    try:
        transaction = conn.transaction()
        await transaction.start()
        try:
            # Only lock the structure while reviewing/applying, not production.
            if args.apply or args.verify:
                await conn.execute("LOCK TABLE users.subdivisions,users.directions,users.study_groups,users.profiles IN SHARE ROW EXCLUSIVE MODE")
            plan = await inspect(conn)
            raw = json.dumps(plan, sort_keys=True, ensure_ascii=False)
            digest = hashlib.sha256(raw.encode()).hexdigest()
            if args.apply or args.verify:
                if digest != args.expected_plan_sha256:
                    raise ValueError("Current data no longer matches the reviewed plan")
                for schema, database in (("events","hack_events"),("science","hack_science"),("requests","hack_requests"),("proactive","hack_proactive_students"),("files","hack_files")):
                    related = await asyncpg.connect(dsn.rsplit('/', 1)[0]+'/'+database)
                    related_transaction = related.transaction()
                    await related_transaction.start()
                    transactions.append((related, related_transaction))
                    await clean_related(related, schema, plan)
                await apply_users(conn, plan)
                after = await inspect(conn)
                if after['remaining'] != plan['remaining'] or after['removed_subdivisions'] or after['removed_groups'] or after['removed_catalog_codes']:
                    raise ValueError("Cleanup did not reach the reviewed final structure")
            if args.apply:
                for related, related_transaction in transactions:
                    await related_transaction.commit()
                await transaction.commit()
            else:
                for related, related_transaction in transactions:
                    await related_transaction.rollback()
                await transaction.rollback()
            result = {"applied": args.apply, "verified_with_rollback": args.verify, "plan_sha256": digest, "plan": plan}
            if args.output:
                args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({k:v for k,v in result.items() if k!='plan'} | {"removed_units":len(plan['removed_subdivisions']),"removed_groups":len(plan['removed_groups']),"removed_profiles":len(plan['removed_profile_ids']),"remaining":plan['remaining']}, ensure_ascii=False))
        except BaseException:
            for related, related_transaction in transactions:
                if related.is_in_transaction():
                    await related_transaction.rollback()
            if conn.is_in_transaction():
                await transaction.rollback()
            raise
    finally:
        for related, _ in transactions:
            await related.close()
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
