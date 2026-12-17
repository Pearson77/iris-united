"""Pure unittest suite; runnable without DB, pytest, network or SMTP.

Run: python -m unittest tests.test_mail_alias_routing -v
Real-catalog fixtures below synthesize verification evidence for algorithms ONLY;
the DRAFT physical catalog is not declared production-verified by these tests.
"""
from dataclasses import replace
from hashlib import sha256
import itertools
import json
from pathlib import Path
import random
import time
import unittest

from src.services.mail_alias_routing import (
    AliasCandidate, CONTROL_ADDRESS, canonical_address, choose_alias_cover,
)


def student(number):
    return f"student{number}@example.test"


def candidate(name, members, **changes):
    members = frozenset(student(n) if isinstance(n, int) else n for n in members)
    fingerprint = sha256("\n".join(sorted(members)).encode()).hexdigest()
    return replace(AliasCandidate(
        address=f"{name}-iripnews@mirea.ru", canonical_recipients=members, verified=True,
        expected_physical_sha256=fingerprint, observed_physical_sha256=fingerprint,
    ), **changes)


def brute_force_cost(desired, aliases):
    desired = set(desired)
    students = desired - {CONTROL_ADDRESS}
    best = len(desired)
    for bits in range(1 << len(aliases)):
        chosen = [alias for i, alias in enumerate(aliases) if bits & (1 << i)]
        covered, observer, valid = set(), False, True
        for alias in chosen:
            coverage = set(alias.canonical_recipients) - {CONTROL_ADDRESS}
            if not coverage <= students or covered & coverage:
                valid = False
                break
            covered |= coverage
            observer |= CONTROL_ADDRESS in alias.canonical_recipients
        if valid:
            direct = len(students - covered) + int(CONTROL_ADDRESS in desired and not observer)
            best = min(best, len(chosen) + direct)
    return best


def assert_exact(test, desired, aliases, plan):
    lookup = {a.address: a for a in aliases}
    students = set(desired) - {CONTROL_ADDRESS}
    seen = set()
    for address in plan.aliases:
        coverage = set(lookup[address].canonical_recipients) - {CONTROL_ADDRESS}
        test.assertFalse(seen & coverage, "A student must not occur in two chosen aliases")
        test.assertLessEqual(coverage, students)
        seen |= coverage
    directs = set(plan.direct_addresses) - {CONTROL_ADDRESS}
    test.assertFalse(seen & directs, "An alias recipient must not also receive direct mail")
    test.assertEqual(seen | directs, students)


class ExactAliasRoutingTests(unittest.TestCase):
    def test_all_and_department_choose_parent_without_redundant_child(self):
        aliases = [candidate("g1", [1, 2]), candidate("g2", [3, 4]),
                   candidate("department", [1, 2, 3, 4]), candidate("all", [1, 2, 3, 4, 5, 6])]
        for target, name in ((range(1, 7), "all"), (range(1, 5), "department")):
            plan = choose_alias_cover(map(student, target), aliases)
            self.assertEqual(plan.aliases, (f"{name}-iripnews@mirea.ru",))
            self.assertEqual(plan.direct_addresses, ())
            self.assertTrue(plan.proven_minimum)

    def test_two_cohorts_share_only_authorized_observer(self):
        aliases = [candidate("bak2025", [1, 2, CONTROL_ADDRESS]),
                   candidate("bak2026", [3, 4, CONTROL_ADDRESS]),
                   candidate("all", [1, 2, 3, 4, 5, CONTROL_ADDRESS])]
        desired = {student(i) for i in range(1, 5)} | {CONTROL_ADDRESS}
        plan = choose_alias_cover(desired, aliases)
        self.assertEqual(plan.aliases, ("bak2025-iripnews@mirea.ru", "bak2026-iripnews@mirea.ru"))
        self.assertFalse(plan.direct_addresses)
        self.assertEqual(plan.smtp_recipient_count, 2)
        self.assertTrue(plan.proven_minimum)
        assert_exact(self, desired, aliases, plan)

    def test_partial_selection_never_expands_to_unselected_student(self):
        aliases = [candidate("department", [1, 2, 3, 4]), candidate("group", [1, 2])]
        desired = {student(1), student(2), student(3)}
        plan = choose_alias_cover(desired, aliases)
        self.assertEqual(plan.aliases, ("group-iripnews@mirea.ru",))
        self.assertEqual(plan.direct_addresses, (student(3),))
        assert_exact(self, desired, aliases, plan)

    def test_nonobserver_overlap_does_not_deliver_student_twice(self):
        aliases = [candidate("first", [1, 2, 3, CONTROL_ADDRESS]),
                   candidate("second", [3, 4, 5, CONTROL_ADDRESS])]
        desired = {student(i) for i in range(1, 6)}
        plan = choose_alias_cover(desired, aliases)
        self.assertEqual(len(plan.aliases), 1)
        self.assertEqual(len(plan.direct_addresses), 2)
        self.assertEqual(plan.smtp_recipient_count, 3)
        assert_exact(self, desired, aliases, plan)

    def test_greedy_largest_counterexample_finds_true_minimum(self):
        aliases = [candidate("a", [1, 2, 3, 4]), candidate("b", [1, 2, 5]), candidate("c", [3, 4, 6])]
        desired = {student(i) for i in range(1, 7)}
        plan = choose_alias_cover(desired, aliases)
        self.assertEqual(plan.aliases, ("b-iripnews@mirea.ru", "c-iripnews@mirea.ru"))
        self.assertFalse(plan.direct_addresses)
        self.assertTrue(plan.proven_minimum)

    def test_exact_solver_matches_independent_brute_force_on_random_small_sets(self):
        rng = random.Random(41029)
        for case in range(180):
            desired = {student(i) for i in range(rng.randint(1, 8))}
            if case % 3 == 0:
                desired.add(CONTROL_ADDRESS)
            addresses = sorted(desired - {CONTROL_ADDRESS})
            aliases = []
            for index in range(rng.randint(1, 9)):
                members = rng.sample(addresses, rng.randint(1, len(addresses)))
                if rng.choice([True, False]):
                    members.append(CONTROL_ADDRESS)
                aliases.append(candidate(f"case{case}list{index}", members))
            plan = choose_alias_cover(desired, aliases)
            with self.subTest(case=case):
                self.assertTrue(plan.proven_minimum)
                self.assertEqual(plan.smtp_recipient_count, brute_force_cost(desired, aliases))
                assert_exact(self, desired, aliases, plan)

    def test_input_order_and_membership_order_do_not_change_result(self):
        aliases = [candidate("a", [1, 2, 3, 4]), candidate("b", [1, 2, 5]), candidate("c", [3, 4, 6])]
        desired = [student(i) for i in range(1, 7)]
        expected = choose_alias_cover(desired, aliases)
        for permutation in itertools.permutations(aliases):
            self.assertEqual(choose_alias_cover(reversed(desired), permutation), expected)

    def test_budget_exhaustion_is_deterministic_safe_and_never_claims_proven_minimum(self):
        # Every pair overlaps. Proving that no pair is possible requires search;
        # the coverage bound alone still permits two disjoint three-member sets.
        aliases = [candidate("a", [1, 2, 3]), candidate("b", [3, 4, 5]), candidate("c", [5, 6, 1])]
        desired = {student(i) for i in range(1, 7)}
        plan = choose_alias_cover(desired, aliases, max_states=0)
        self.assertFalse(plan.proven_minimum)
        self.assertEqual(plan.explored_states, 0)
        assert_exact(self, desired, aliases, plan)
        self.assertEqual(plan, choose_alias_cover(reversed(sorted(desired)), reversed(aliases), max_states=0))

    def test_zero_budget_can_report_a_mathematically_tight_bound(self):
        aliases = [candidate("all", [1, 2, 3])]
        plan = choose_alias_cover([student(1), student(2), student(3)], aliases, max_states=0)
        self.assertTrue(plan.proven_minimum)
        self.assertEqual(plan.smtp_recipient_count, 1)

    def test_unverified_sha_mismatch_wrong_owner_and_duplicate_aliases_fail_closed(self):
        base = candidate("group", [1, 2])
        invalid = [
            replace(base, verified=False),
            replace(base, observed_physical_sha256="0" * 64),
            replace(base, expected_physical_sha256="", observed_physical_sha256=""),
            replace(base, account="solovev_aa@mirea.ru"),
            replace(base, address="group-solovev_aa@mirea.ru"),
        ]
        for alias in invalid:
            plan = choose_alias_cover([student(1), student(2)], [alias])
            self.assertFalse(plan.aliases)
            self.assertEqual(len(plan.direct_addresses), 2)
            self.assertTrue(plan.rejected_aliases)
        plan = choose_alias_cover([student(1), student(2)], [base, replace(base, address=base.address.upper())])
        self.assertFalse(plan.aliases)
        self.assertIn((base.address, "duplicate_alias_address"), plan.rejected_aliases)

    def test_extra_contact_or_suppression_change_invalidates_candidate(self):
        alias = candidate("group", [1, 2, 3])
        plan = choose_alias_cover([student(1), student(2)], [alias])
        self.assertFalse(plan.aliases)
        self.assertEqual(plan.direct_addresses, (student(1), student(2)))
        self.assertIn((alias.address, "outside_desired_audience"), plan.rejected_aliases)

    def test_identical_covers_use_one_deterministic_alias(self):
        aliases = [candidate("z", [1, 2]), candidate("a", [1, 2])]
        plan = choose_alias_cover([student(1), student(2)], aliases)
        self.assertEqual(plan.aliases, ("a-iripnews@mirea.ru",))

    def test_normalization_is_idna_casefold_but_not_implicit_gmail_mapping(self):
        self.assertEqual(canonical_address(" Student@ПРИМЕР.РФ "), "student@xn--e1afmkfd.xn--p1ai")
        self.assertNotEqual(canonical_address("a.b@gmail.com"), canonical_address("ab@gmail.com"))
        aliases = [candidate("mapped", ["a.b@gmail.com", student(1)])]
        plan = choose_alias_cover(["A.B@GMAIL.COM", student(1)], aliases)
        self.assertEqual(plan.aliases, ("mapped-iripnews@mirea.ru",))

    def test_known_portal_omissions_remain_direct_in_hybrid_all(self):
        desired = {student(i) for i in range(1, 11)}
        for omitted_count in (2, 4):
            alias = candidate("all", list(range(1, 11 - omitted_count)) + [CONTROL_ADDRESS])
            plan = choose_alias_cover(desired, [alias])
            self.assertEqual(plan.aliases, ("all-iripnews@mirea.ru",))
            self.assertEqual(len(plan.direct_addresses), omitted_count)
            self.assertEqual(plan.smtp_recipient_count, omitted_count + 1)
            self.assertTrue(plan.proven_minimum)
            assert_exact(self, desired, [alias], plan)

    def test_observer_is_one_logical_recipient_when_explicitly_targeted(self):
        desired = [student(1), CONTROL_ADDRESS]
        alias = candidate("group", desired)
        plan = choose_alias_cover(desired, [alias])
        self.assertEqual(plan.smtp_recipient_count, 1)
        self.assertFalse(plan.direct_addresses)
        direct = choose_alias_cover([CONTROL_ADDRESS], [alias])
        self.assertEqual(direct.direct_addresses, (CONTROL_ADDRESS,))
        empty = choose_alias_cover([], [alias])
        self.assertEqual(empty.smtp_recipient_count, 0)

    def test_personal_payload_bucket_need_not_contain_every_alias_member(self):
        # Integration calls once per final MIME payload. Different rendered
        # values split these users: neither subset can use the all-members list.
        aliases = [candidate("all", [1, 2, 3, 4])]
        same_payload = choose_alias_cover([student(i) for i in range(1, 5)], aliases)
        different_a = choose_alias_cover([student(1), student(2)], aliases)
        different_b = choose_alias_cover([student(3), student(4)], aliases)
        self.assertEqual(same_payload.smtp_recipient_count, 1)
        self.assertFalse(different_a.aliases or different_b.aliases)
        self.assertEqual(different_a.smtp_recipient_count + different_b.smtp_recipient_count, 4)

    def test_disjoint_283_group_scale_has_bounded_search(self):
        aliases = [candidate(f"group{group:03d}", range(group * 40, (group + 1) * 40)) for group in range(283)]
        desired = {student(i) for i in range(283 * 40)}
        started = time.monotonic()
        plan = choose_alias_cover(desired, aliases)
        self.assertEqual(plan.smtp_recipient_count, 283)
        self.assertTrue(plan.proven_minimum)
        self.assertLessEqual(plan.explored_states, 1)
        self.assertLess(time.monotonic() - started, 15)

    def test_invalid_target_and_budget_fail_instead_of_dropping_recipient(self):
        for address in ("bad", "a@example.test\r\nBcc:b@example.test"):
            with self.assertRaises(ValueError):
                choose_alias_cover([address], [])
        for limit in (-1, 1.5, True):
            with self.assertRaises(ValueError):
                choose_alias_cover([], [], max_states=limit)


CATALOG = next((parent / "data" / name for parent in Path(__file__).resolve().parents
                for name in ("mailing_lists_physical_v2.json", "mailing_lists_physical.json")
                if (parent / "data" / name).is_file()), Path("/missing-migration-catalog.json"))


@unittest.skipUnless(CATALOG.is_file(), "Physical catalog fixture is available only in migration workspace")
class PhysicalCatalogRoutingTests(unittest.TestCase):
    def test_actual_283_node_fixture_has_exact_all_plus_four_direct_plan(self):
        data = json.loads(CATALOG.read_text(encoding="utf-8"))
        nodes = {node["address"]: node for node in data["lists"]}
        equivalences = {entry["delivery"]: entry["original"] for entry in data["delivery_equivalences"]}
        desired = set()
        for node in nodes.values():
            if node["kind"] == "group":
                desired.update(node["canonical_members"])
        desired.discard(CONTROL_ADDRESS)

        def actual_coverage(address):
            node = nodes[address]
            if node["kind"] == "group":
                return {equivalences.get(member, member) for member in node["members"]}
            result = set()
            for child in node["members"]:
                result.update(actual_coverage(child))
            return result

        aliases = []
        for address, node in nodes.items():
            fingerprint = sha256("\n".join(sorted(node["members"])).encode()).hexdigest()
            aliases.append(AliasCandidate(
                address, frozenset(actual_coverage(address)), verified=True,
                expected_physical_sha256=fingerprint, observed_physical_sha256=fingerprint,
            ))
        started = time.monotonic()
        plan = choose_alias_cover(desired, aliases)
        self.assertEqual(len(aliases), 283)
        self.assertEqual(len(desired), 10771)
        self.assertEqual(plan.aliases, ("all-iripnews@mirea.ru",))
        self.assertEqual(set(plan.direct_addresses), {entry["address"] for entry in data["portal_rejections"]})
        self.assertEqual(plan.smtp_recipient_count, 5)
        self.assertTrue(plan.proven_minimum)
        self.assertLess(time.monotonic() - started, 15)
        assert_exact(self, desired, aliases, plan)


if __name__ == "__main__":
    unittest.main()
