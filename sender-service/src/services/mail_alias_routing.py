"""Pure exact routing for ONE immutable, fully rendered email payload.

The caller groups by final subject, final HTML, immutable attachment identity,
and any intentional repeated Excel occurrence before calling this module.
Mode (personal/chat) and unrendered variables are not routing inputs.

Candidates must come from a recursive live verifier: physical membership,
explicit delivery equivalences/portal omissions, current authorized roster,
suppression, child fingerprints, account and save/readback evidence. A catalog
entry alone is never verified. This module defensively checks the verification
flag and exact physical SHA pair; it cannot replace that upstream verifier.

Optimization is weighted set packing: selecting a disjoint alias of k students
saves k-1 SMTP addresses versus direct delivery. Only the explicitly authorized
observer may overlap. Bounded branch-and-bound returns a safe, deterministic
plan and says whether the minimum was proved. It never labels greedy fallback
as a proved minimum. No database, SMTP, network, logging or external packages.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from email.headerregistry import Address
import re
from typing import Iterable

SHARED_ACCOUNT = "iripnews@mirea.ru"
CONTROL_ADDRESS = "control@example.org"
DEFAULT_MAX_STATES = 100_000
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def canonical_address(value: str) -> str:
    """Same ASCII local-part/IDNA domain policy as the SMTP boundary, casefolded.

    Gmail dot/plus equivalence is deliberately NOT inferred here. The verifier
    alone applies documented equivalences to physical coverage identities.
    """
    if not isinstance(value, str):
        raise ValueError("Email address must be a string")
    value = value.strip()
    if not value or len(value) > 254 or any(c in value for c in "\r\n\x00"):
        raise ValueError("Invalid email address")
    try:
        parsed = Address(addr_spec=value)
        if not parsed.username or not parsed.domain or "." not in parsed.domain:
            raise ValueError
        parsed.username.encode("ascii")
        domain = parsed.domain.encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid email address") from exc
    return f"{parsed.username}@{domain}".casefold()


@dataclass(frozen=True)
class AliasCandidate:
    address: str
    # Canonical identities ACTUALLY reached by the verified physical closure,
    # not the expected logical membership (which can contain portal omissions).
    canonical_recipients: frozenset[str]
    verified: bool = False
    expected_physical_sha256: str = ""
    observed_physical_sha256: str = ""
    account: str = SHARED_ACCOUNT
    leaf_group_ids: tuple[int, ...] = ()
    kind: str = ""


@dataclass(frozen=True)
class AliasPlan:
    aliases: tuple[str, ...]
    direct_addresses: tuple[str, ...]
    proven_minimum: bool
    explored_states: int
    rejected_aliases: tuple[tuple[str, str], ...]

    @property
    def smtp_recipient_count(self) -> int:
        return len(self.aliases) + len(self.direct_addresses)


@dataclass(frozen=True)
class _Option:
    address: str
    mask: int
    control: bool

    @property
    def saving(self) -> int:
        return self.mask.bit_count() - 1


def choose_alias_cover(
    desired_addresses: Iterable[str],
    aliases: Iterable[AliasCandidate],
    *,
    max_states: int = DEFAULT_MAX_STATES,
) -> AliasPlan:
    """Minimize alias + direct SMTP recipients without student overlap/expansion.

    All leftover addresses remain canonical direct recipients, including known
    portal rejections. A later submission MUST revalidate audience and alias
    evidence; this pure plan is not authorization to send stale membership.

    max_states bounds exact-search nodes, not a wall-clock guess. At exhaustion
    return the best feasible plan already found with proven_minimum=False.
    Duplicate aliases are all rejected; equal-coverage *different* addresses
    use the lexicographically first equivalent option. Input order is irrelevant.
    """
    if type(max_states) is not int or max_states < 0:
        raise ValueError("max_states must be a nonnegative integer")
    desired = frozenset(canonical_address(a) for a in desired_addresses)
    control_requested = CONTROL_ADDRESS in desired
    students = tuple(sorted(desired - {CONTROL_ADDRESS}))
    student_set = frozenset(students)
    indexes = {address: i for i, address in enumerate(students)}
    source = list(aliases)
    normalized = []
    rejected = []
    for alias in source:
        try:
            address = canonical_address(alias.address)
        except (ValueError, TypeError, AttributeError):
            rejected.append((str(getattr(alias, "address", "")), "invalid_alias_address"))
            continue
        normalized.append((address, alias))
    counts = Counter(a for a, _ in normalized)
    equivalent: dict[tuple[int, bool], _Option] = {}
    for address, alias in sorted(normalized, key=lambda pair: pair[0]):
        reason = ""
        try:
            account = canonical_address(alias.account)
        except (ValueError, TypeError, AttributeError):
            account = ""
        expected = alias.expected_physical_sha256
        observed = alias.observed_physical_sha256
        if counts[address] != 1:
            reason = "duplicate_alias_address"
        elif not address.endswith("-iripnews@mirea.ru") or account != SHARED_ACCOUNT:
            reason = "wrong_account"
        elif alias.verified is not True:
            reason = "unverified"
        elif (not isinstance(expected, str) or not isinstance(observed, str)
              or not _SHA256.fullmatch(expected) or expected != observed):
            reason = "physical_fingerprint_mismatch"
        if reason:
            rejected.append((address, reason))
            continue
        try:
            coverage = frozenset(canonical_address(a) for a in alias.canonical_recipients)
        except (ValueError, TypeError):
            rejected.append((address, "invalid_canonical_coverage"))
            continue
        student_coverage = coverage - {CONTROL_ADDRESS}
        if not student_coverage <= student_set:
            rejected.append((address, "outside_desired_audience"))
            continue
        if not student_coverage:
            continue  # Direct observer alone costs no more than an empty list.
        has_control = CONTROL_ADDRESS in coverage
        # One student via a list saves nothing. Retain it only if it also avoids
        # a separately requested observer delivery (one alias vs two directs).
        if len(student_coverage) == 1 and not (control_requested and has_control):
            continue
        mask = sum(1 << indexes[a] for a in student_coverage)
        # Observer presence only changes the objective if explicitly requested.
        # Otherwise it remains the authorized incidental observer, not a student.
        option = _Option(address, mask, has_control)
        key = (mask, has_control if control_requested else False)
        equivalent.setdefault(key, option)
    options = sorted(equivalent.values(), key=lambda option: option.address)
    n = len(options)
    conflicts = [0] * n
    for i in range(n):
        for j in range(i + 1, n):
            if options[i].mask & options[j].mask:
                conflicts[i] |= 1 << j
                conflicts[j] |= 1 << i

    def indices(bits):
        while bits:
            bit = bits & -bits
            yield bit.bit_length() - 1
            bits ^= bit

    def key_for(chosen):
        return tuple(options[i].address for i in sorted(chosen))

    best_score, best_chosen = 0, ()

    def consider(score, chosen):
        nonlocal best_score, best_chosen
        if score > best_score or (score == best_score and key_for(chosen) < key_for(best_chosen)):
            best_score, best_chosen = score, tuple(chosen)

    # Deterministic feasible incumbents. These improve bounded fallback, but
    # never establish optimality by themselves (the classic greedy trap tests it).
    for order in (
        sorted(range(n), key=lambda i: (-options[i].saving, options[i].address)),
        sorted(range(n), key=lambda i: (-(options[i].saving + 1) / (conflicts[i].bit_count() + 1), options[i].address)),
    ):
        covered, control_covered, score, chosen = 0, False, 0, []
        for i in order:
            option = options[i]
            if covered & option.mask:
                continue
            bonus = int(control_requested and option.control and not control_covered)
            if option.saving + bonus <= 0:
                continue
            covered |= option.mask
            score += option.saving + bonus
            control_covered |= option.control
            chosen.append(i)
        consider(score, chosen)

    states = 0
    exhausted = False
    memo: dict[tuple[int, bool], int] = {}

    def upper_bound(remaining, control_covered):
        union, largest, sum_savings, can_control = 0, 0, 0, False
        for i in indices(remaining):
            option = options[i]
            union |= option.mask
            largest = max(largest, option.mask.bit_count())
            sum_savings += option.saving
            can_control |= option.control
        if not largest:
            return 0
        total = union.bit_count()
        # A cover of K addresses needs at least ceil(K/largest) aliases;
        # K-ceil(K/largest) is monotone, so the full union gives a valid bound
        # even if the optimal solution deliberately leaves some direct.
        coverage_bound = total - (total + largest - 1) // largest
        bonus = int(control_requested and can_control and not control_covered)
        return min(sum_savings, coverage_bound) + bonus

    def search(remaining, score, chosen, control_covered):
        nonlocal states, exhausted
        if exhausted:
            return
        # A tight bound is a proof even with a zero search budget.
        if score + upper_bound(remaining, control_covered) <= best_score:
            return
        if states >= max_states:
            exhausted = True
            return
        states += 1
        # Isolated positive-saving aliases can always be included. This keeps
        # large disjoint group/cohort catalogs from causing exponential branches.
        for i in tuple(indices(remaining)):
            if conflicts[i] & remaining:
                continue
            option = options[i]
            bonus = int(control_requested and option.control and not control_covered)
            if option.saving + bonus > 0:
                score += option.saving + bonus
                control_covered |= option.control
                chosen += (i,)
            remaining &= ~(1 << i)
        consider(score, chosen)
        if not remaining or score + upper_bound(remaining, control_covered) <= best_score:
            return
        state_key = (remaining, control_covered if control_requested else False)
        if memo.get(state_key, -1) >= score:
            return
        memo[state_key] = score
        i = max(indices(remaining), key=lambda index: (
            options[index].saving + int(control_requested and options[index].control and not control_covered),
            (conflicts[index] & remaining).bit_count(), -index,
        ))
        option = options[i]
        rest = remaining & ~(1 << i)
        bonus = int(control_requested and option.control and not control_covered)
        search(rest & ~conflicts[i], score + option.saving + bonus,
               chosen + (i,), control_covered or option.control)
        search(rest, score, chosen, control_covered)

    search((1 << n) - 1, 0, (), False)
    covered_mask, observer_covered = 0, False
    for i in best_chosen:
        covered_mask |= options[i].mask
        observer_covered |= options[i].control
    direct = {a for i, a in enumerate(students) if not covered_mask & (1 << i)}
    if control_requested and not observer_covered:
        direct.add(CONTROL_ADDRESS)
    return AliasPlan(
        aliases=key_for(best_chosen), direct_addresses=tuple(sorted(direct)),
        proven_minimum=not exhausted, explored_states=states,
        rejected_aliases=tuple(sorted(set(rejected))),
    )
