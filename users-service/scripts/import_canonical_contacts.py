"""Append reviewed canonical contacts; retain all original contacts and roles.

Dry run by default, no SMTP/network. CLI apply requires exact reviewed file SHA.
An ownership or identity change aborts the entire transaction, never half-imports.
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.config import get_settings
from src.core.database import make_engine
from src.db.models import Contact, ProfileContact, Profile, DataImportAudit, BroadcastEmailOwnership
from src.services.mailing_catalog import normalized, document_digest


async def import_contacts(db, plan, *, apply=False, ownership_proposal=None):
    if apply and db.bind.dialect.name == "postgresql":
        # Contact table has no normalized-value unique constraint. A short
        # transaction table lock also blocks ordinary editor ownership changes.
        await db.execute(text("LOCK TABLE users.contacts, users.profile_contacts IN SHARE ROW EXCLUSIVE MODE"))
    expected = plan["expected_profile_identities"]
    profiles = list(await db.scalars(select(Profile).where(Profile.id.in_([int(v) for v in expected])).with_for_update(of=Profile)))
    by_id = {p.id: p for p in profiles}
    if set(by_id) != {int(v) for v in expected}:
        raise ValueError("Состав профилей изменился; нужна новая сверка")
    for profile in profiles:
        original = expected[str(profile.id)]
        if any(getattr(profile, field) != original[field] for field in ("full_name", "personal_number")):
            raise ValueError("Идентификационные данные профиля изменились; нужна новая сверка")
        # Primary group can already have been updated by the separately audited
        # roster importer; stable personal number + name remain mandatory.
    contacts = list(await db.scalars(select(Contact).where(Contact.type == "email")))
    by_email = {}
    for contact in contacts:
        try:
            by_email.setdefault(normalized(contact.value), []).append(contact)
        except ValueError:
            pass
    links = list((await db.execute(select(ProfileContact.profile_id, ProfileContact.contact_id))).all())
    owners = {}
    for pid, cid in links:
        owners.setdefault(cid, set()).add(pid)
    pending, seen = [], set()
    for row in plan["accepted"]:
        pid, address = int(row["profile_id"]), normalized(row["email"])
        if pid not in by_id or row.get("classification") != "confirmed" or not row.get("email_provenance"):
            raise ValueError("Контакт не имеет подтверждённого происхождения")
        if (pid, address) in seen:
            raise ValueError("Повтор контактной операции")
        seen.add((pid, address))
        found = by_email.get(address, [])
        current_owners = set().union(*(owners.get(c.id, set()) for c in found))
        expected_owners = set(row["existing_owner_profile_ids"])
        already = pid in current_owners
        if current_owners != expected_owners and not (already and current_owners == {pid} and not expected_owners):
            raise ValueError("Владельцы почтового адреса изменились; нужна новая сверка")
        if current_owners - {pid}:
            raise ValueError("Неоднозначный почтовый адрес не должен входить в принятый план")
        if already:
            continue
        if len(found) > 1 or {c.id for c in found} != set(row["existing_contact_ids"]):
            raise ValueError("Контактные записи изменились или неоднозначны")
        pending.append((pid, address, found[0] if found else None))
    approved = []
    if ownership_proposal is not None:
        summary = ownership_proposal["summary"]
        edges = ownership_proposal["edges"]
        if summary.get("unresolved_pairs") != 0 or summary.get("approved_broadcast_only_pairs") != len(edges):
            raise ValueError("План конфликтных контактов не проверен полностью")
        quarantined = {(int(r["profile_id"]), normalized(r["email"])): r for r in plan.get("quarantined", [])}
        if {(int(r["profile_id"]), normalized(r["email"])) for r in edges} != set(quarantined):
            raise ValueError("Проверенные исключения не совпадают с карантином контактов")
        for edge in edges:
            pid, address = int(edge["profile_id"]), normalized(edge["email"])
            if edge.get("resolution") != "allow_broadcast_only_verified_owner_edge" or not edge.get("evidence") or pid not in by_id:
                raise ValueError("Неподтверждённое разрешение почтового адреса")
            profile = by_id[pid]
            from src.services.broadcast_policy import profile_reason
            if profile_reason(profile, student_audience=True):
                raise ValueError("Для исключения нужна действующая подтверждённая учебная запись")
            canonical_sources = [r["sha256"] for r in plan.get("sources", []) if str(r.get("path", "")).replace("\\", "/").split("/")[-1] == "canonical_inventory.json"]
            if len(canonical_sources) != 1 or summary.get("canonical_inventory_sha256") != canonical_sources[0] or not profile.broadcast_enrollments or any(
                link.source_sha256 != canonical_sources[0] for link in profile.broadcast_enrollments
            ):
                raise ValueError("Учебный источник ownership review отличается от текущих связей")
            if not set(edge.get("groups", [])) <= {link.study_group.title for link in profile.broadcast_enrollments}:
                raise ValueError("Учебные группы ownership review изменились")
            found = by_email.get(address, [])
            current = set().union(*(owners.get(c.id, set()) for c in found))
            old = set(edge["old_contact_owner_profile_ids"])
            if current != old and current != old | {pid}:
                raise ValueError("Владельцы проверенного конфликтного адреса изменились")
            if pid not in current:
                if len(found) != 1:
                    raise ValueError("Нет единственной контактной записи для проверенной связи")
                pending.append((pid, address, found[0]))
            approved.append(edge)
    result = {"reviewed_ownership_edges": len(approved), "apply": apply, "accepted_pairs": len(seen), "already_linked": len(seen) + len(approved) - len(pending),
              "create_contacts": sum(contact is None for _, _, contact in pending),
              "new_links": len(pending), "quarantined_pairs": len(plan.get("quarantined", []))}
    if not apply:
        return result
    created = []
    for pid, address, contact in pending:
        if contact is None:
            contact = Contact(type="email", value=address)
            db.add(contact)
            await db.flush()
        db.add(ProfileContact(profile_id=pid, contact_id=contact.id))
        created.append({"profile_id": pid, "contact_id": contact.id})
    await db.flush()
    if approved:
        from src.services.broadcast_email_policy import email_owner_sets, ownership_fingerprint
        current_owners = await email_owner_sets(db, [e["email"] for e in approved])
        for pid in {e["profile_id"] for e in approved}:
            await db.refresh(by_id[pid], attribute_names=["contact_links", "broadcast_enrollments"])
        for edge in approved:
            pid, address = int(edge["profile_id"]), normalized(edge["email"])
            proof = await db.get(BroadcastEmailOwnership, (pid, address))
            if proof is None:
                proof = BroadcastEmailOwnership(profile_id=pid, email=address)
                db.add(proof)
            proof.proof_sha256 = ownership_fingerprint(by_id[pid], current_owners[address])
            proof.evidence = {"edge": edge, "review": ownership_proposal["summary"],
                              "proposal_sha256": document_digest(ownership_proposal)}
    audit = DataImportAudit(kind="canonical_contacts", source_sha256=document_digest(plan),
        payload={"reviewed_plan": plan, "ownership_proposal": ownership_proposal, "added_links": created})
    db.add(audit)
    await db.flush()
    return {**result, "audit_id": audit.id}


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--ownership-proposal", type=Path)
    parser.add_argument("--expected-ownership-sha256")
    parser.add_argument("--expected-plan-sha256")
    args = parser.parse_args()
    raw = args.plan.read_bytes(); digest = hashlib.sha256(raw).hexdigest()
    if args.apply and args.expected_plan_sha256 != digest:
        raise ValueError("Нужен SHA256 проверенного плана контактов")
    proposal = None
    if args.ownership_proposal:
        proposal_raw = args.ownership_proposal.read_bytes()
        proposal = json.loads(proposal_raw)
        if proposal["summary"].get("source_contact_plan_sha256") != digest:
            raise ValueError("Ownership review относится к другой версии контактного плана")
        if args.apply and hashlib.sha256(proposal_raw).hexdigest() != args.expected_ownership_sha256:
            raise ValueError("Нужен SHA256 проверенного ownership proposal")
    engine = make_engine(get_settings().database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            result = await import_contacts(db, json.loads(raw), apply=args.apply, ownership_proposal=proposal)
            if args.apply:
                await db.commit()
            else:
                await db.rollback()
            print(json.dumps({**result, "plan_sha256": digest}))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
