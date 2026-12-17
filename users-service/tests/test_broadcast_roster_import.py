import copy
import pytest
from sqlalchemy import select
from scripts.apply_broadcast_roster import apply_plan
from src.db.models import BroadcastEnrollment, Profile, StudyGroup
from tests.test_broadcast_suppression_independent import suppression_scene  # noqa: F401
from tests.test_email_audience_independent import email_scene  # noqa: F401


def plan(scene):
    return {"proposed_education_override": {"true_profile_ids": [200], "false_profile_ids": []},
            "source_confirmed_allowed_profiles": [{"profile_id": 200, "allowed_source_records": [{"group": "ЭНБО-01-26"}]}],
            "sources": [{"sha256": "a" * 64}], "groups": [], "status_postgraduate_extension": {"groups": []}}


@pytest.mark.asyncio
async def test_dry_run_does_not_change_roster_or_accounts(suppression_scene):
    scene = suppression_scene
    result = await apply_plan(scene["db"], plan(scene))
    assert result["apply"] is False and result["allowed_profiles"] == 1
    person = await scene["profiles"].get_by_id(999)
    assert person.is_active and person.account.is_active and person.broadcast_education_allowed is None


@pytest.mark.asyncio
async def test_import_idempotent_retains_old_group_and_roles(suppression_scene):
    scene = suppression_scene
    for _ in range(2):
        await apply_plan(scene["db"], plan(scene), apply=True)
        await scene["db"].commit()
        scene["db"].expire_all()
    person = await scene["profiles"].get_by_id(200)
    assert person.study_group_id == scene["groups"][0] and person.role_codes == ["student"]
    assert person.is_active and person.broadcast_education_allowed
    links = list(await scene["db"].scalars(select(BroadcastEnrollment)))
    assert len(links) == 1 and links[0].profile_id == 200
    other = await scene["db"].get(StudyGroup, scene["groups"][1])
    assert not other.broadcast_roster_verified


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["staff", "missing_profile", "missing_group", "overlap"])
async def test_changed_identity_or_conflicting_plan_is_rejected(suppression_scene, error):
    scene = suppression_scene
    value = copy.deepcopy(plan(scene))
    if error == "staff": value["proposed_education_override"]["false_profile_ids"] = [999]
    if error == "missing_profile": value["proposed_education_override"]["false_profile_ids"] = [100000]
    if error == "missing_group": value["source_confirmed_allowed_profiles"][0]["allowed_source_records"][0]["group"] = "ЭНБО-99-26"
    if error == "overlap": value["proposed_education_override"]["false_profile_ids"] = [200]
    with pytest.raises(ValueError):
        await apply_plan(scene["db"], value, apply=True)


@pytest.mark.asyncio
async def test_unique_transfer_updates_primary_group_with_atomic_old_value_journal(suppression_scene):
    from src.db.models import DataImportAudit
    scene = suppression_scene; db = scene["db"]
    value = plan(scene)
    value["source_confirmed_allowed_profiles"][0]["allowed_source_records"] = [{"group": "РВБО-01-26"}]
    result = await apply_plan(db, value, apply=True)
    await db.commit(); db.expire_all()
    assert (await scene["profiles"].get_by_id(200)).study_group_id == scene["groups"][1]
    audit = await db.scalar(select(DataImportAudit))
    assert audit.payload["changes"] == [{"profile_id": 200, "from_group_id": scene["groups"][0], "to_group_id": scene["groups"][1]}]


@pytest.mark.asyncio
async def test_parallel_enrollments_do_not_choose_arbitrary_primary_and_are_serialized(suppression_scene):
    from src.api.serialization import serialize_profile
    from src.repositories.profile_repository import ProfileRepository, ProfileQuery
    scene = suppression_scene; db = scene["db"]
    value = plan(scene)
    value["source_confirmed_allowed_profiles"][0]["allowed_source_records"].append({"group": "РВБО-01-26"})
    result = await apply_plan(db, value, apply=True)
    await db.commit(); db.expire_all()
    profile = await scene["profiles"].get_by_id(200)
    assert profile.study_group_id == scene["groups"][0] and not result["primary_group_changes"]
    assert {g["id"] for g in serialize_profile(profile)["current_study_groups"]} == set(scene["groups"])
    conditions = ProfileRepository._conditions(ProfileQuery(study_group_ids=[scene["groups"][1]]))
    assert 200 in set(await db.scalars(select(Profile.id).where(*conditions)))
