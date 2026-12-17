"""Reviewed broadcast-only email edges; never change login/contact ownership."""
import hashlib
import json
from sqlalchemy import select, func
from src.db.models import BroadcastEmailOwnership, ProfileContact, Contact
from src.services.broadcast_policy import profile_reason


async def email_owner_sets(db, addresses):
    addresses = {str(v).strip().casefold() for v in addresses}
    rows = await db.execute(select(Contact.value, ProfileContact.profile_id)
        .join(ProfileContact, ProfileContact.contact_id == Contact.id)
        .where(Contact.type == "email", func.lower(func.trim(Contact.value)).in_(addresses)))
    result = {address: set() for address in addresses}
    for value, pid in rows:
        result[value.strip().casefold()].add(pid)
    return result


def ownership_fingerprint(profile, owners):
    evidence = {
        "profile_id": profile.id, "full_name": profile.full_name, "personal_number": profile.personal_number,
        "owners": sorted(owners),
        "contacts": sorted({c.value.strip().casefold() for c in profile.contacts if c.type == "email"}),
        "enrollments": sorted((link.study_group_id, link.source_sha256) for link in profile.broadcast_enrollments),
    }
    return hashlib.sha256(json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def verified_email_edges(db, profiles):
    by_id = {p.id: p for p in profiles}
    if not by_id:
        return set()
    proofs = list(await db.scalars(select(BroadcastEmailOwnership).where(BroadcastEmailOwnership.profile_id.in_(by_id))))
    owners = await email_owner_sets(db, [p.email for p in proofs])
    valid = set()
    for proof in proofs:
        profile = by_id[proof.profile_id]
        if profile_reason(profile, student_audience=True):
            continue
        reviewed_sha = (proof.evidence or {}).get("review", {}).get("canonical_inventory_sha256")
        if not reviewed_sha or any(link.source_sha256 != reviewed_sha for link in profile.broadcast_enrollments):
            continue
        if proof.email not in {c.value.strip().casefold() for c in profile.contacts if c.type == "email"}:
            continue
        if ownership_fingerprint(profile, owners.get(proof.email, set())) == proof.proof_sha256:
            valid.add((profile.id, proof.email))
    return valid


async def invalidated_email_edges(db, profiles):
    profiles = list(profiles)
    known = {(p.profile_id, p.email) for p in await db.scalars(select(BroadcastEmailOwnership).where(
        BroadcastEmailOwnership.profile_id.in_([profile.id for profile in profiles])))}
    return known - await verified_email_edges(db, profiles)
