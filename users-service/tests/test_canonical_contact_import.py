import copy
import pytest
from sqlalchemy import select, func
from scripts.import_canonical_contacts import import_contacts
from src.db.models import Contact, ProfileContact, DataImportAudit
from tests.test_email_audience_independent import email_scene  # noqa


async def plan_for(scene):
    profile = await scene["profiles"].get_by_id(200)
    return {"expected_profile_identities": {"200": {
        "full_name": profile.full_name, "personal_number": profile.personal_number,
        "study_group_id": profile.study_group_id}}, "accepted": [
        {"profile_id": 200, "email": "additional.personal@example.test", "classification": "confirmed",
         "email_provenance": [{"source_id": "synthetic-roster", "row": 3}],
         "existing_owner_profile_ids": [], "existing_contact_ids": []}],
        "quarantined": [{"email": "unresolved@example.test"}]}


@pytest.mark.asyncio
async def test_dry_run_then_idempotent_append_preserves_original_contacts_roles_accounts(email_scene):
    scene = email_scene; db = scene["db"]
    plan = await plan_for(scene)
    before = await db.scalar(select(func.count()).select_from(Contact))
    result = await import_contacts(db, plan)
    assert result["new_links"] == 1 and await db.scalar(select(func.count()).select_from(Contact)) == before
    first = await import_contacts(db, plan, apply=True)
    await db.commit()
    second = await import_contacts(db, plan, apply=True)
    await db.commit(); db.expire_all()
    assert first["new_links"] == 1 and second["new_links"] == 0
    profile = await scene["profiles"].get_by_id(200)
    assert {c.value for c in profile.contacts} == {"student@example.org", "additional.personal@example.test"}
    assert profile.role_codes == ["student"] and profile.is_active
    assert await db.scalar(select(func.count()).select_from(DataImportAudit)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["identity", "ownership", "duplicate_contact"])
async def test_live_identity_or_owner_changes_abort_without_partial_links(email_scene, changed):
    scene = email_scene; db = scene["db"]; plan = await plan_for(scene)
    if changed == "identity":
        plan["expected_profile_identities"]["200"]["personal_number"] = "changed-id"
    else:
        contact = Contact(type="email", value=plan["accepted"][0]["email"])
        db.add(contact); await db.flush()
        if changed == "ownership": db.add(ProfileContact(profile_id=185, contact_id=contact.id))
        else: db.add(Contact(type="email", value=contact.value))
        await db.commit()
    with pytest.raises(ValueError):
        await import_contacts(db, plan, apply=True)
    assert await db.scalar(select(func.count()).select_from(DataImportAudit)) == 0


@pytest.mark.asyncio
async def test_reviewed_missing_link_is_added_and_proof_binds_current_owners(email_scene):
    from src.db.models import BroadcastEmailOwnership
    from src.services.broadcast_email_policy import verified_email_edges
    scene = email_scene; db = scene["db"]
    await scene["add"](201, group=scene["groups"][1], addresses=["reviewed@example.test"])
    await db.commit(); db.expire_all()
    profile = await scene["profiles"].get_by_id(200)
    group_title = profile.broadcast_enrollments[0].study_group.title
    plan = await plan_for(scene)
    plan["sources"] = [{"path": "canonical_inventory.json", "sha256": "a" * 64}]
    plan["accepted"] = []
    plan["quarantined"] = [{"profile_id": 200, "email": "reviewed@example.test"}]
    proposal = {"summary": {"unresolved_pairs": 0, "approved_broadcast_only_pairs": 1,
        "canonical_inventory_sha256": "a" * 64}, "edges": [{"profile_id": 200,
        "email": "reviewed@example.test", "groups": [group_title], "old_contact_owner_profile_ids": [201],
        "resolution": "allow_broadcast_only_verified_owner_edge", "evidence": [{"source_id": "synthetic", "row": 3}]}]}
    preview = await import_contacts(db, plan, ownership_proposal=proposal)
    assert preview["new_links"] == 1 and preview["create_contacts"] == 0
    result = await import_contacts(db, plan, ownership_proposal=proposal, apply=True)
    await db.commit(); db.expire_all()
    assert result["new_links"] == 1
    profiles = await scene["profiles"].get_by_ids([200, 201])
    assert (200, "reviewed@example.test") in await verified_email_edges(db, profiles)
    assert (201, "reviewed@example.test") not in await verified_email_edges(db, profiles)
    assert all("reviewed@example.test" in {c.value for c in p.contacts} for p in profiles)
    again = await import_contacts(db, plan, ownership_proposal=proposal, apply=True)
    assert again["new_links"] == 0
