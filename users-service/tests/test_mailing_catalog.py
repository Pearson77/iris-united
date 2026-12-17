"""Physical portal evidence is never inferred from logical/count equality."""
import copy
import pytest
from src.services.mailing_catalog import OWNER, CONTROL_EMAIL, validate_catalog


def catalog_fixture():
    leaf = "enbo0126-iripnews@mirea.ru"
    dept = "nanoelectronica-iripnews@mirea.ru"
    all_list = "all-iripnews@mirea.ru"
    original, mapped = "a.b@gmail.com", "ab@gmail.com"
    omitted = "very.long.but.valid@edu.mirea.ru"
    canonical = [original, omitted, "work@edu.mirea.ru", CONTROL_EMAIL]
    nodes = [
        {"address": leaf, "kind": "group", "group": "ЭНБО-01-26", "canonical_members": canonical,
         "members": [mapped, "work@edu.mirea.ru", CONTROL_EMAIL], "direct_smtp_leftovers": [omitted]},
        {"address": dept, "kind": "department", "members": [leaf]},
        {"address": all_list, "kind": "all", "members": [dept]},
    ]
    definition = {"owner": OWNER, "lists": nodes,
        "delivery_equivalences": [{"original": original, "delivery": mapped, "list": leaf, "source": "Google documented gmail dot equivalence"}],
        "portal_rejections": [{"owner": OWNER, "status": "must_deliver_direct_smtp", "list": leaf,
                               "address": omitted, "observed_at": "2026-10-20T12:00:00Z", "reason": "UI rejected and reload confirmed absent"}]}
    observation = {"account": OWNER, "source": "independent_browser_ui_readback", "complete": True,
        "lists": [{"account": OWNER, "source": "independent_browser_ui_readback", "address": n["address"], "members": list(n["members"]),
                   "observed_at": "2026-10-20T12:00:00Z", "observed_members_sha256": "ignored-untrusted-digest"} for n in nodes]}
    return definition, observation, {"ЭНБО-01-26": 7}, {7: set(canonical) - {CONTROL_EMAIL}}


def test_exact_physical_proof_keeps_omitted_canonical_for_direct_routing():
    definition, observation, titles, current = catalog_fixture()
    aliases, errors = validate_catalog(definition, observation, titles, current)
    assert not errors and len(aliases) == 3
    for alias in aliases:
        assert set(alias["canonical_recipients"]) == {"a.b@gmail.com", "work@edu.mirea.ru", CONTROL_EMAIL}
        assert alias["expected_physical_sha256"] == alias["observed_physical_sha256"] != "ignored-untrusted-digest"
        assert alias["leaf_group_ids"] == [7]


@pytest.mark.parametrize("change", ["extra", "missing", "wrong_account", "missing_account", "wrong_row_source", "missing_row_source", "missing_time", "roster_drift", "unproved_omit", "unproved_map", "wrong_source", "cycle"])
def test_invalid_leaf_or_evidence_invalidates_all_ancestors(change):
    definition, observation, titles, current = catalog_fixture()
    if change == "extra": observation["lists"][0]["members"].append("outsider@example.test")
    if change == "missing": observation["lists"][0]["members"].pop()
    if change == "wrong_account": observation["lists"][0]["account"] = "other@mirea.ru"
    if change == "missing_account": observation["lists"][0].pop("account")
    if change == "wrong_row_source": observation["lists"][0]["source"] = "writer_save_journal"
    if change == "missing_row_source": observation["lists"][0].pop("source")
    if change == "missing_time": observation["lists"][0].pop("observed_at")
    if change == "roster_drift": current[7].add("new@example.test")
    if change == "unproved_omit": definition["portal_rejections"] = []
    if change == "unproved_map": definition["delivery_equivalences"][0]["original"] = "a.b@mail.ru"
    if change == "wrong_source": observation["source"] = "writer_save_journal"
    if change == "cycle":
        definition["lists"][0] = {"kind": "department", "address": definition["lists"][0]["address"], "members": [definition["lists"][2]["address"]]}
        observation["lists"][0]["members"] = definition["lists"][0]["members"]
    aliases, errors = validate_catalog(definition, observation, titles, current)
    assert errors and aliases == []


def test_proof_changes_when_physical_or_canonical_ownership_changes():
    args = catalog_fixture()
    first, _ = validate_catalog(*args)
    definition, observation, titles, current = copy.deepcopy(args)
    titles["ЭНБО-01-26"] = 8
    current[8] = current.pop(7)
    second, errors = validate_catalog(definition, observation, titles, current)
    assert not errors
    assert {a["fingerprint"] for a in first}.isdisjoint(a["fingerprint"] for a in second)
