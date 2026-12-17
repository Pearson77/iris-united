"""Bounded event student directory: column projections, no contact/ORM fanout.

Only the trusted events-service may call this directory for an authorized event manager. Mailing
opt-outs and messenger bindings never restrict event participation. Primary
education plus verified additional associations are available as explicit choices.
"""
from __future__ import annotations
import hashlib
import json
import re
import time
from sqlalchemy import select, exists, func, or_, case, tuple_, union
from src.db.models import (Profile, ProfileAlias, ProfileRole, Role, BroadcastEnrollment,
                           StudyGroup, Direction, DirectionProfile, CatalogDirection, Subdivision)


def _statement(department_ids):
    role = exists(select(ProfileRole.profile_id).join(Role, Role.id == ProfileRole.role_id)
                  .where(ProfileRole.profile_id == Profile.id, Role.code.in_(["student", "student_curator"])))
    canonical = ~exists(select(ProfileAlias.profile_id).where(ProfileAlias.profile_id == Profile.id))
    eligible = (Profile.is_active.is_(True), role, canonical)
    primary = select(Profile.id.label("profile_id"), Profile.study_group_id.label("group_id")).where(
        *eligible, Profile.study_group_id.is_not(None))
    verified = select(BroadcastEnrollment.profile_id.label("profile_id"), BroadcastEnrollment.study_group_id.label("group_id")).join(
        Profile, Profile.id == BroadcastEnrollment.profile_id).where(*eligible, func.length(BroadcastEnrollment.source_sha256) == 64)
    edges = union(primary, verified).subquery()
    department = func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id)
    program = func.coalesce(StudyGroup.profile_id, Direction.catalog_profile_id)
    statement = (select(Profile.id.label("profile_id"), Profile.full_name,
        StudyGroup.id.label("study_group_id"), StudyGroup.title.label("study_group_title"),
        department.label("subdivision_id"), Subdivision.name.label("subdivision_name"), Subdivision.short_name.label("subdivision_short_name"),
        StudyGroup.education_level, StudyGroup.course, Direction.id.label("direction_id"),
        func.coalesce(CatalogDirection.name, Direction.name).label("direction_name"),
        func.coalesce(func.nullif(DirectionProfile.direction_code, ""), Direction.code, "").label("direction_code"),
        program.label("program_id"), func.coalesce(DirectionProfile.name, "").label("program_name"))
        .select_from(edges).join(Profile, Profile.id == edges.c.profile_id)
        .join(StudyGroup, StudyGroup.id == edges.c.group_id).join(Direction, Direction.id == StudyGroup.direction_id)
        .join(Subdivision, Subdivision.id == department)
        .outerjoin(DirectionProfile, DirectionProfile.id == program)
        .outerjoin(CatalogDirection, CatalogDirection.code == DirectionProfile.direction_code)
        )
    return statement.where(department.in_(sorted(set(department_ids)))) if department_ids else statement


_catalog_cache = {}


def _cache_key(session, department_ids):
    # No cross-database/test cache; production catalog contains no personal data.
    return (id(session.bind), tuple(sorted(set(department_ids)))) if session.bind.dialect.name == "postgresql" else None


def natural_key(value):
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value.casefold().replace("ё", "е")))


async def directory_catalog(session, department_ids):
    key = _cache_key(session, department_ids)
    cached = _catalog_cache.get(key) if key else None
    if cached and cached[0] > time.monotonic():
        return cached[1]
    base = _statement(department_ids).subquery()
    rows = (await session.execute(select(base.c.study_group_id.label("id"), base.c.study_group_title.label("title"),
        base.c.subdivision_id, base.c.subdivision_name, base.c.subdivision_short_name, base.c.education_level, base.c.course,
        base.c.direction_id, base.c.direction_name, base.c.direction_code, base.c.program_id, base.c.program_name)
        .distinct().order_by(base.c.study_group_title, base.c.study_group_id))).mappings().all()
    groups = [dict(row) for row in rows]
    digest = hashlib.sha256(json.dumps(groups, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    result = {"groups": groups, "version": digest}
    if key:
        if len(_catalog_cache) > 256:
            _catalog_cache.clear()
        _catalog_cache[key] = (time.monotonic() + 60, result)
    return result


def filtered_statement(body):
    statement = _statement(body.allowed_department_ids)
    if body.department_ids:
        statement = statement.where(func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id).in_(body.department_ids))
    if body.education_levels:
        statement = statement.where(StudyGroup.education_level.in_(body.education_levels))
    if body.courses:
        pairs = [item.rsplit(":", 1) for item in body.courses]
        statement = statement.where(or_(*[(StudyGroup.education_level == level) & (StudyGroup.course == int(course)) for level, course in pairs]))
    if body.direction_ids:
        statement = statement.where(Direction.id.in_(body.direction_ids))
    if body.program_ids:
        statement = statement.where(func.coalesce(StudyGroup.profile_id, Direction.catalog_profile_id).in_(body.program_ids))
    if body.group_ids:
        statement = statement.where(StudyGroup.id.in_(body.group_ids))
    if body.search.strip():
        escaped = body.search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(or_(Profile.full_name.ilike(f"%{escaped}%", escape="\\"), StudyGroup.title.ilike(f"%{escaped}%", escape="\\")))
    return statement


async def directory_candidates(session, body):
    statement = filtered_statement(body)
    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    name = func.replace(func.lower(Profile.full_name), "ё", "е")
    if body.sort == "group":
        catalog = await directory_catalog(session, body.allowed_department_ids)
        groups = sorted(catalog["groups"], key=lambda item: (natural_key(item["title"]), item["id"]))
        group_rank = case({item["id"]: index for index, item in enumerate(groups)}, value=StudyGroup.id, else_=len(groups)) if groups else StudyGroup.id
    else:
        group_rank = StudyGroup.id
    selected_pairs = [(item.profile_id, item.study_group_id) for item in body.selected_rows]
    key = {"full_name": name, "group": group_rank,
           "selected": case((tuple_(Profile.id, StudyGroup.id).in_(selected_pairs), 1), else_=0)}[body.sort]
    ordering = key.desc() if body.order == "desc" else key.asc()
    rows = (await session.execute(statement.order_by(ordering, name, Profile.id, StudyGroup.id)
        .offset((body.page - 1) * body.page_size).limit(body.page_size))).mappings().all()
    return {"items": [dict(row) for row in rows], "total": total or 0, "page": body.page, "page_size": body.page_size}


async def directory_bulk(session, body):
    """One bounded query; one real enrollment per canonical student in this host.

    Prefer an already selected enrollment if it still meets all filters. Clearing
    selections only returns matching selected pairs; it never clears another host.
    """
    statement = filtered_statement(body)
    pairs = [(item.profile_id, item.study_group_id) for item in body.selected_rows]
    if body.selected_only:
        if not pairs:
            return {"items": [], "too_many": False, "limit": 2000}
        statement = statement.where(tuple_(Profile.id, StudyGroup.id).in_(pairs))
    preferred = case((tuple_(Profile.id, StudyGroup.id).in_(pairs), 0), else_=1)
    ranked = statement.add_columns(func.row_number().over(
        partition_by=Profile.id, order_by=(preferred, StudyGroup.id)).label("_rank")).subquery()
    rows = (await session.execute(select(ranked).where(ranked.c._rank == 1)
        .order_by(ranked.c.full_name, ranked.c.profile_id).limit(2001))).mappings().all()
    too_many = len(rows) > 2000
    return {"items": [] if too_many else [{k: v for k, v in row.items() if k != "_rank"} for row in rows],
            "too_many": too_many, "limit": 2000}


async def resolve_selection(session, department_ids, rows):
    pairs = sorted({(item.profile_id, item.study_group_id) for item in rows})
    if not pairs:
        return {"items": [], "invalid": []}
    found = (await session.execute(_statement(department_ids).where(tuple_(Profile.id, StudyGroup.id).in_(pairs)))).mappings().all()
    found_pairs = {(item["profile_id"], item["study_group_id"]) for item in found}
    return {"items": [dict(item) for item in found],
            "invalid": [{"profile_id": pid, "study_group_id": gid} for pid, gid in pairs if (pid, gid) not in found_pairs]}
