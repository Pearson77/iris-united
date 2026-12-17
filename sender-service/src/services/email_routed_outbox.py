"""One immutable payload bucket -> verified aliases plus canonical direct mail."""
import hashlib
import uuid
from datetime import UTC
from src.db.models import EmailDelivery
from src.services.email_transport import normalize_address
from src.services.mail_alias_routing import AliasCandidate, choose_alias_cover


def email_items(snapshot):
    from src.services.email_outbox import audience_items
    targets = snapshot["targets"]
    items = audience_items(targets)
    items.extend({"type": "study_group", "ids": [t["group_id"]]}
                 for t in targets if t["type"] == "conversation" and t.get("group_id"))
    return items


def alias_candidates(rows):
    return [AliasCandidate(address=r["address"], canonical_recipients=frozenset(r["canonical_recipients"]),
        verified=r.get("verified") is True, account=r.get("account", ""),
        expected_physical_sha256=r.get("expected_physical_sha256", ""),
        observed_physical_sha256=r.get("observed_physical_sha256", ""),
        leaf_group_ids=tuple(r.get("leaf_group_ids") or []), kind=r.get("kind", "")) for r in rows]


def new_delivery(job, key, *, address="", content="", **kwargs):
    return EmailDelivery(dispatch_id=job.id, recipient_key=key, address=address, content=content,
        message_id=f"<irip-{job.id}-{uuid.uuid4().hex}@mirea.ru>", **kwargs)


async def plan_routed_dispatch(db, users, job):
    from src.services.email_outbox import LeaseLostError, rendered_content
    snapshot, lease = job.snapshot, job.lease_until
    targets = snapshot["targets"]
    people = (await users.resolve_email_audience(email_items(snapshot), job.actor_id))["recipients"]
    catalog = await users.resolve_mailing_catalog(job.actor_id)
    aliases = catalog["aliases"]
    candidates = alias_candidates(aliases)
    by_alias = {a["address"]: a for a in aliases}
    buckets, deliveries, occurrences = {}, [], {}
    for person in people:
        pid = int(person["profile_id"])
        matches = [t for t in targets if t["type"] == "person" and t["id"] == pid]
        if not matches:
            current_groups = set(person.get("study_group_ids") or [person.get("study_group_id")])
            matches = [t for t in targets if t["type"] == "conversation" and t.get("group_id") in current_groups]
        variants = {}
        for target in matches or [{"row": None, "variables": {}}]:
            row = target.get("row") or 0
            content = rendered_content(snapshot, person, target.get("variables") or {})
            # Distinct verified group contexts can render different letters for
            # one parallel-enrolled student. Identical chat copies deduplicate;
            # repeated Excel rows still preserve intentional occurrences.
            key = (row, content) if target.get("type") == "conversation" else (row, "")
            if key in variants and variants[key] != content:
                raise ValueError("У одного получателя разные подстановки для одной строки")
            variants[key] = content
        ambiguous = {str(v).strip().casefold() for v in person.get("ambiguous_emails", [])}
        addresses, invalid = set(), False
        for raw in person.get("emails", []):
            try:
                address = normalize_address(raw).casefold()
                if address in ambiguous:
                    invalid = True
                else:
                    addresses.add(address)
            except (ValueError, TypeError, AttributeError):
                invalid = True
        if not addresses or invalid:
            deliveries.append(new_delivery(job, f"profile:{pid}:unavailable", profile_id=pid,
                recipient_name=person.get("full_name", ""), status="failed" if invalid else "skipped",
                error="Некорректный или неоднозначный email" if invalid else "Email в карточке отсутствует"))
        for row, content in sorted(variants.items()):
            for address in sorted(addresses):
                # Different students on different Excel rows may share one
                # identical payload. An intentional repeated address retains
                # its second occurrence, independently of worksheet row IDs.
                identity = (pid, address, content)
                ordinal = occurrences.get(identity, 0)
                occurrences[identity] = ordinal + 1
                bucket = buckets.setdefault((ordinal, content), {})
                record = bucket.setdefault(address, {"address": address, "profile_id": pid,
                    "profile_ids": [], "name": person.get("full_name", "")})
                if pid not in record["profile_ids"]:
                    record["profile_ids"].append(pid)
    all_minimum, expanded_states = True, 0
    for (row, content), recipients in sorted(buckets.items(), key=lambda v: (v[0][0], v[0][1])):
        structural = bool(targets) and all(t["type"] in {
            "department", "direction", "study_group", "course", "all_students", "conversation"
        } for t in targets)
        if structural:
            from src.services.group_mail_routing import choose_group_alias_cover
            route = choose_group_alias_cover(recipients, candidates)
        else:
            route = choose_alias_cover(recipients, candidates)
        all_minimum &= route.proven_minimum
        expanded_states += route.explored_states
        bucket_key = hashlib.sha256(f"{row}\0{content}".encode()).hexdigest()
        for address in route.aliases:
            alias = by_alias[address]
            covered = [recipients[a] for a in sorted(set(alias["canonical_recipients"]) & recipients.keys())]
            deliveries.append(new_delivery(job, f"bucket:{bucket_key}:alias:{address}",
                address=address, alias_address=address, alias_fingerprint=alias["fingerprint"],
                covered_recipients=covered, recipient_name=address, content=content))
        for address in route.direct_addresses:
            person = recipients[address]
            deliveries.append(new_delivery(job, f"bucket:{bucket_key}:direct:{address}",
                profile_id=person["profile_id"], recipient_name=person["name"], address=address, content=content, covered_recipients=[person]))
    unlinked = set()
    for target in targets:
        key = f"chat:{target['id']}:{target.get('row') or 0}:unlinked"
        if target["type"] == "conversation" and not target.get("group_id") and key not in unlinked:
            unlinked.add(key)
            deliveries.append(new_delivery(job, key, status="skipped",
                error="Чат не привязан к подтверждённой учебной группе"))
    if lease is not None:
        await db.refresh(job, with_for_update=True)
        if job.status != "planning" or job.lease_until is None or job.lease_until.replace(tzinfo=UTC) != lease.replace(tzinfo=UTC):
            raise LeaseLostError("Почтовое задание уже перехвачено другим процессом")
    db.add_all(deliveries)
    job.snapshot = {**snapshot, "routing_summary": {"proven_minimum": all_minimum,
        "explored_states": expanded_states, "catalog_version": catalog.get("version"),
        "smtp_recipient_count": sum(d.status in {None, "pending"} for d in deliveries)}}
    job.status, job.error, job.lease_until = "ready", "" if deliveries else "Нет разрешённых получателей после проверки правил рассылки", None
    await db.flush()
