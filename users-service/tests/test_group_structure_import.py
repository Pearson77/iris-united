import copy
import pytest
from sqlalchemy import select
from src.db.models import StudyGroup, DataImportAudit
from scripts.import_group_structure import import_structure
from tests.test_broadcast_suppression_independent import suppression_scene  # noqa
from tests.test_email_audience_independent import email_scene  # noqa


async def structure_plan(scene):
    group = await scene["db"].get(StudyGroup, scene["groups"][0])
    department = group.direction.subdivision
    return {"sources": [{"path": "synthetic-source.xlsx", "sha256": "a" * 64}], "groups": [{
        "group_id": group.id, "group": group.title,
        "expected_current": {field: getattr(group, field) for field in ("title", "slug", "course", "education_level", "direction_id", "profile_id", "subdivision_id")},
        "authoritative": {"courses": [2], "education_levels": ["bachelor"], "department": department.name + " (Кафедра)",
            "direction_codes": [group.direction.code], "programs": [group.direction.name]},
        "proposed_fields": {"course": 2, "education_level": "bachelor", "subdivision_id": department.id, "direction_id": group.direction_id},
        "review_reasons": []}]}


@pytest.mark.asyncio
async def test_source_course_overrides_year_inference_and_journals_old_value(suppression_scene):
    scene = suppression_scene; db = scene["db"]; plan = await structure_plan(scene)
    group = await db.get(StudyGroup, scene["groups"][0]); old_course = group.course
    shared_department = group.direction.subdivision_id
    assert group.title.endswith("-26")  # a fresh cohort may contain a source course=2
    await import_structure(db, plan)
    assert group.course == old_course and group.subdivision_id is None
    result = await import_structure(db, plan, apply=True)
    await db.commit(); db.expire_all()
    group = await db.get(StudyGroup, scene["groups"][0])
    assert group.course == 2 and group.direction.subdivision_id == shared_department
    audit = await db.scalar(select(DataImportAudit))
    assert audit.kind == "group_structure" and audit.payload["updates"] == result["updates"]
    assert not (await import_structure(db, plan, apply=True))["updates"]


@pytest.mark.asyncio
async def test_ambiguous_source_course_preserves_current_with_review(suppression_scene):
    scene = suppression_scene; db = scene["db"]; plan = await structure_plan(scene)
    row = plan["groups"][0]; row["authoritative"]["courses"] = [1, 2]
    row["proposed_fields"].pop("course"); row["review_reasons"] = ["multiple_source_course_values"]
    group = await db.get(StudyGroup, scene["groups"][0]); old_course = group.course
    result = await import_structure(db, plan, apply=True)
    assert group.course == old_course and result["unresolved_unchanged"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["identity", "course", "department", "program", "drift"])
async def test_changed_metadata_is_rejected_before_any_write(suppression_scene, change):
    scene = suppression_scene; db = scene["db"]; plan = await structure_plan(scene)
    row = plan["groups"][0]
    if change == "identity": row["expected_current"]["slug"] = "other"
    if change == "course": row["authoritative"]["courses"] = [1, 2]
    if change == "department": row["authoritative"]["department"] = "Other"
    if change == "program": row["authoritative"]["programs"] = ["Other"]
    if change == "drift": (await db.get(StudyGroup, row["group_id"])).course = 7
    with pytest.raises(ValueError):
        await import_structure(db, plan, apply=True)
    assert await db.scalar(select(DataImportAudit)) is None
