"""Verify logical roster and observed physical portal composition separately.

No claim is inferred from a Save click or recipient count. The imported portal
observation is a dated snapshot; changing the source roster invalidates its
affected leaves and ancestors until another exact export is imported.
"""
import hashlib
import json
import re
from sqlalchemy import select
from src.db.models import MailingCatalogState, MailingCatalogVersion, StudyGroup
from src.repositories.profile_repository import ProfileRepository
from src.services.broadcast_policy import CONTROL_EMAIL, education_groups, group_reason, profile_reason

OWNER = "iripnews@mirea.ru"


def normalized(value):
    value = str(value or "").strip().casefold()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) or len(value) > 254:
        raise ValueError("Некорректный адрес каталога")
    return value


def member_digest(values):
    return hashlib.sha256("\n".join(sorted(set(values))).encode()).hexdigest()


def document_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate_catalog(definition, observation, group_map, current_members):
    """Return only exact, current, verified aliases and non-PII failure reasons.

    group_map is title -> group ID for policy-approved current groups;
    current_members maps group ID -> canonical current student email addresses.
    The verifier accepts the browser export shape used by home_old_lists.json.
    """
    nodes, observed, errors, results = {}, {}, {}, {}
    if definition.get("owner") != OWNER or observation.get("account") != OWNER or observation.get("source") != "independent_browser_ui_readback":
        return [], {"catalog": "Неверный почтовый аккаунт"}
    try:
        for node in definition.get("lists", []):
            address = normalized(node["address"])
            if not address.endswith("-iripnews@mirea.ru") or address in nodes:
                raise ValueError("Неоднозначный адрес списка")
            nodes[address] = node
        for row in observation.get("lists", []):
            address = normalized(row["address"])
            if address in observed:
                raise ValueError("Повтор адреса в наблюдении")
            observed[address] = row
    except (ValueError, KeyError, TypeError):
        return [], {"catalog": "Неоднозначная или некорректная структура каталога"}
    mappings, documented_omissions = {}, {}
    for entry in definition.get("delivery_equivalences", []):
        try:
            original, delivery = normalized(entry["original"]), normalized(entry["delivery"])
            ol, od = original.split("@"); dl, dd = delivery.split("@")
            if od != "gmail.com" or dd != od or ol.replace(".", "") != dl.replace(".", "") or not entry.get("source"):
                raise ValueError
            mappings[(normalized(entry["list"]), original)] = delivery
        except (ValueError, KeyError, TypeError):
            return [], {"catalog": "Недоказанная эквивалентность почтовых адресов"}
    for entry in definition.get("portal_rejections", []):
        try:
            if entry.get("owner") != OWNER or entry.get("status") != "must_deliver_direct_smtp" or not entry.get("reason") or not entry.get("observed_at"):
                raise ValueError
            documented_omissions.setdefault(normalized(entry["list"]), set()).add(normalized(entry["address"]))
        except (ValueError, KeyError, TypeError):
            return [], {"catalog": "Неподтверждённое исключение из почтового списка"}

    def visit(address, visiting):
        if address in results:
            return results[address]
        if address in errors:
            return None
        if address in visiting or address not in nodes:
            errors[address] = "Цикл или неизвестный дочерний список"
            return None
        node, actual = nodes[address], observed.get(address)
        if not actual or actual.get("account") != OWNER or actual.get("source") != "independent_browser_ui_readback" or not (actual.get("exported_at") or actual.get("observed_at")):
            errors[address] = "Нет прочитанного сохранённого состава списка"
            return None
        try:
            physical = {normalized(v) for v in node["members"]}
            actual_physical = {normalized(v) for v in actual.get("recipients", actual.get("members", []))}
            if physical != actual_physical:
                raise ValueError("Сохранённый физический состав отличается от ожидаемого")
            group_ids, coverage, child_fingerprints = set(), set(), []
            if node["kind"] == "group":
                gid = group_map.get(str(node["group"]).strip().upper())
                if gid is None:
                    raise ValueError("Группа отсутствует в разрешённом учебном реестре")
                logical = {normalized(v) for v in node["canonical_members"]}
                current = {normalized(v) for v in current_members.get(gid, set())} | {CONTROL_EMAIL}
                if logical != current:
                    raise ValueError("Канонический состав группы изменился")
                omissions = {normalized(v) for v in node.get("direct_smtp_leftovers", [])}
                if not omissions <= logical or omissions != documented_omissions.get(address, set()):
                    raise ValueError("Пропущенные адреса не подтверждены отдельным журналом")
                transformed = {mappings.get((address, v), v) for v in logical - omissions}
                if transformed != physical:
                    raise ValueError("Физический состав не объясняется реестром и доказанными исключениями")
                group_ids.add(gid)
                coverage = logical - omissions - {CONTROL_EMAIL}
            else:
                if node["kind"] not in {"department", "education_level", "cohort", "all"}:
                    raise ValueError("Неизвестный вид списка")
                if not physical:
                    raise ValueError("Пустой вложенный список")
                for child_address in sorted(physical):
                    child = visit(child_address, visiting | {address})
                    if child is None:
                        raise ValueError("Дочерний список не подтверждён")
                    group_ids.update(child["leaf_group_ids"])
                    coverage.update(child["canonical_recipients"])
                    child_fingerprints.append(child["fingerprint"])
            expected_sha, observed_sha = member_digest(physical), member_digest(actual_physical)
            fingerprint = document_digest({"address": address, "physical": expected_sha,
                "coverage": sorted(coverage), "groups": sorted(group_ids), "children": child_fingerprints})
            result = {"address": address, "kind": node["kind"], "account": OWNER, "verified": True,
                      "canonical_recipients": sorted(coverage | {CONTROL_EMAIL}), "leaf_group_ids": sorted(group_ids),
                      "expected_physical_sha256": expected_sha, "observed_physical_sha256": observed_sha,
                      "fingerprint": fingerprint}
            results[address] = result
            return result
        except (ValueError, KeyError, TypeError) as exc:
            errors[address] = str(exc) if isinstance(exc, ValueError) else "Некорректные данные состава"
            return None

    for address in sorted(nodes):
        visit(address, set())
    return list(results.values()), errors


async def current_roster_members(db):
    groups = list(await db.scalars(select(StudyGroup)))
    eligible = [g for g in groups if not group_reason(g)]
    titles = {}
    for group in eligible:
        title = group.title.strip().upper()
        if title in titles:
            raise ValueError("Неоднозначная учебная группа")
        titles[title] = group.id
    members = {g.id: set() for g in eligible}
    from src.services.broadcast_email_policy import verified_email_edges, invalidated_email_edges, email_owner_sets
    profiles = await ProfileRepository(db).list()
    approved_edges = await verified_email_edges(db, profiles)
    invalidated = await invalidated_email_edges(db, profiles)
    owner_sets = await email_owner_sets(db, [c.value for p in profiles for c in p.contacts if c.type == "email"])
    for profile in profiles:
        if profile_reason(profile, student_audience=True):
            continue
        addresses = set()
        for contact in profile.contacts:
            if contact.type == "email":
                try:
                    address = normalized(contact.value)
                    if (profile.id, address) not in invalidated and (len(owner_sets.get(address, set())) <= 1 or (profile.id, address) in approved_edges):
                        addresses.add(address)
                except ValueError:
                    pass
        for group in education_groups(profile):
            if group.id in members:
                members[group.id].update(addresses)
    return titles, members


async def current_catalog(db):
    state = await db.get(MailingCatalogState, 1)
    if not state:
        return [], {}, None
    version = await db.get(MailingCatalogVersion, state.version_id)
    if not version:
        return [], {"catalog": "Версия каталога не найдена"}, None
    try:
        titles, members = await current_roster_members(db)
    except ValueError as exc:
        return [], {"catalog": str(exc)}, version.id
    aliases, errors = validate_catalog(version.definition, version.observation, titles, members)
    return aliases, errors, version.id
