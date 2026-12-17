"""Select existing lists by disjoint study groups for structural audiences.

Department/course/group selections are a partition of study groups, even when
two student records happen to share a personal mailbox. Never combine a parent
list and one of its descendants. Personalized audiences retain address routing.
"""
from dataclasses import replace
from src.services.mail_alias_routing import (
    AliasPlan, CONTROL_ADDRESS, canonical_address, choose_alias_cover,
)


def choose_group_alias_cover(desired_addresses, aliases, *, max_states=100_000):
    desired = frozenset(canonical_address(a) for a in desired_addresses)
    source = list(aliases)
    validation = choose_alias_cover(desired, source, max_states=0)
    rejected = {address for address, _ in validation.rejected_aliases}
    valid = []
    for a in source:
        try:
            address = canonical_address(a.address)
            if address not in rejected:
                valid.append(replace(a, address=address, canonical_recipients=frozenset(
                    canonical_address(v) for v in a.canonical_recipients)))
        except (ValueError, TypeError, AttributeError):
            continue
    groups = {}
    for a in valid:
        if a.kind == 'group' and len(a.leaf_group_ids) == 1:
            gid = a.leaf_group_ids[0]
            if type(gid) is int and gid > 0 and a.canonical_recipients - {CONTROL_ADDRESS}:
                if gid not in groups or a.address < groups[gid].address:
                    groups[gid] = a
    if not groups:
        return choose_alias_cover(desired, source, max_states=max_states)
    token = lambda gid: f'group-{gid}@routing.invalid'
    candidates = [replace(a, canonical_recipients=frozenset(token(g) for g in a.leaf_group_ids))
                  for a in valid if a.leaf_group_ids and set(a.leaf_group_ids) <= groups.keys()]
    plan = choose_alias_cover([token(g) for g in groups], candidates, max_states=max_states)
    selected = set(plan.aliases)
    for gid, alias in groups.items():
        if token(gid) in plan.direct_addresses:
            selected.add(alias.address)
    coverage = set()
    for a in valid:
        if a.address in selected:
            coverage.update(canonical_address(v) for v in a.canonical_recipients)
    return AliasPlan(tuple(sorted(selected)), tuple(sorted(desired - coverage)),
                     plan.proven_minimum, plan.explored_states, validation.rejected_aliases)
