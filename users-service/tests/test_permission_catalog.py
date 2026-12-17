"""Проверяет каталог разрешений и матрицу миграции ролей."""

from __future__ import annotations

import pytest

from src.permissions.catalog import (
    ALL_PERMISSION_CODES,
    ASSIGNABLE_PERMISSION_CODES,
    CATEGORIES,
    DOMAIN_ADMISSION,
    DOMAIN_PROACTIVE,
    DOMAINS,
    PERM_ACCOUNT_MANAGE_SELF,
    PERM_ACCOUNTS_MANAGE_UNIT,
    PERM_ADMISSION_DATA_MANAGE,
    PERM_ADMISSION_VIEW,
    PERM_BOTS_MANAGE_GLOBAL,
    PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL,
    PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT,
    PERM_PROACTIVE_MANAGE_GLOBAL,
    PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL,
    PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,
    PERM_PROACTIVE_REPORTS_VIEW_UNIT,
    PERM_PROACTIVE_VIEW_OWN,
    PERM_PROFILE_AVATAR_UPDATE_SELF,
    PERM_PROFILE_CONTACTS_UPDATE_SELF,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_PROFILES_VIEW_GLOBAL,
    PERM_PROFILES_VIEW_UNIT,
    PERM_SYSTEM_ADMIN,
    PERMISSION_BY_CODE,
    PERMISSION_DEFINITIONS,
    CatalogError,
    PermissionDefinition,
    capability_map,
    closure,
    implied_by,
    validate_catalog,
    widest_scope,
)
from src.permissions.legacy import LEGACY_TO_NEW, translate
from src.permissions.roles import (
    ADMIN_ROLE,
    INTENTIONAL_ADDITIONS,
    ROLE_DEFAULT_PERMISSIONS,
    prune_redundant,
)
from src.services.policy import ACT_VIEW, RES_PROFILES


LEGACY_ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "student": ("bot.interact",),
    "employee": ("bot.interact", "stats.admission.view"),
    "curator": (
        "bot.interact",
        "stats.admission.view",
        "stats.curated.view",
        "broadcast.group.send",
    ),
    "deputy_department_head": (
        "bot.interact",
        "stats.admission.view",
        "stats.curated.view",
        "curators.manage",
        "broadcast.department.send",
    ),
    "department_head": (
        "bot.interact",
        "stats.admission.view",
        "stats.curated.view",
        "curators.manage",
        "broadcast.department.send",
    ),
    "academic_office": (
        "bot.interact",
        "stats.admission.view",
        "stats.view_all",
        "broadcast.institute.send",
        "logs.view",
        "profiles.view_all",
    ),
    "deputy_director": (
        "bot.interact",
        "stats.admission.view",
        "stats.view_all",
        "broadcast.institute.send",
        "curators.manage",
        "profiles.view_all",
        "users.manage",
        "structure.manage",
        "logs.view_all",
        "files.manage",
    ),
    "director": (
        "bot.interact",
        "stats.admission.view",
        "stats.view_all",
        "broadcast.institute.send",
        "curators.manage",
        "profiles.view_all",
        "users.manage",
        "structure.manage",
        "logs.view_all",
        "files.manage",
    ),
    "admin": ("system.admin",),
}


def test_catalog_is_well_formed():
    validate_catalog()
    assert len(set(ALL_PERMISSION_CODES)) == len(ALL_PERMISSION_CODES)
    for definition in PERMISSION_DEFINITIONS:
        assert definition.category in CATEGORIES
        assert definition.description


def test_duplicate_code_is_rejected():
    duplicate = (
        PERMISSION_BY_CODE[PERM_ADMISSION_VIEW],
        PERMISSION_BY_CODE[PERM_ADMISSION_VIEW],
    )
    with pytest.raises(CatalogError, match="Дублирующийся"):
        validate_catalog(duplicate)


def test_cycle_in_implies_is_rejected():
    a = PermissionDefinition(
        "a.x", "global", "admin", "a", "x", "global", "A", ("b.x",)
    )
    b = PermissionDefinition(
        "b.x", "global", "admin", "b", "x", "global", "B", ("a.x",)
    )
    with pytest.raises(CatalogError, match="Цикл"):
        validate_catalog((a, b))


def test_unknown_implied_code_is_rejected():
    broken = (
        PermissionDefinition(
            "a.x", "global", "admin", "a", "x", "global", "A", ("nope",)
        ),
    )
    with pytest.raises(CatalogError, match="несуществующее"):
        validate_catalog(broken)


def test_closure_expands_transitively():
    assert closure({PERM_ACCOUNTS_MANAGE_UNIT}) == {
        PERM_ACCOUNTS_MANAGE_UNIT,
        PERM_PROFILES_UPDATE_UNIT,
        PERM_PROFILES_VIEW_UNIT,
    }


def test_self_account_management_includes_avatar_and_contacts():
    assert closure({PERM_ACCOUNT_MANAGE_SELF}) == {
        PERM_ACCOUNT_MANAGE_SELF,
        PERM_PROFILE_AVATAR_UPDATE_SELF,
        PERM_PROFILE_CONTACTS_UPDATE_SELF,
    }


def test_system_admin_is_a_wildcard():
    assert closure({PERM_SYSTEM_ADMIN}) == set(ALL_PERMISSION_CODES)


def test_system_admin_is_not_editable_in_the_role_editor():
    assert PERM_SYSTEM_ADMIN not in ASSIGNABLE_PERMISSION_CODES
    assert PERM_SYSTEM_ADMIN in ALL_PERMISSION_CODES


def test_implied_by_names_the_reason():
    reasons = implied_by({PERM_ACCOUNTS_MANAGE_UNIT})
    assert reasons[PERM_PROFILES_VIEW_UNIT] == [PERM_ACCOUNTS_MANAGE_UNIT]
    assert PERM_ACCOUNTS_MANAGE_UNIT not in reasons


def test_widest_scope_prefers_global_over_unit():
    both = {PERM_PROFILES_VIEW_UNIT, PERM_PROFILES_VIEW_GLOBAL}
    assert widest_scope(both, RES_PROFILES, ACT_VIEW) == "global"
    assert widest_scope({PERM_PROFILES_VIEW_UNIT}, RES_PROFILES, ACT_VIEW) == "unit"
    assert widest_scope(set(), RES_PROFILES, ACT_VIEW) is None


def test_admission_has_exactly_two_grants():
    codes = {d.code for d in PERMISSION_DEFINITIONS if d.domain == DOMAIN_ADMISSION}
    assert codes == {PERM_ADMISSION_VIEW, PERM_ADMISSION_DATA_MANAGE}


def test_admission_data_manage_reveals_admission_view():
    assert PERM_ADMISSION_VIEW in closure({PERM_ADMISSION_DATA_MANAGE})


def test_admission_view_does_not_reach_data_or_bots():
    effective = closure({PERM_ADMISSION_VIEW})
    assert PERM_ADMISSION_DATA_MANAGE not in effective
    assert PERM_BOTS_MANAGE_GLOBAL not in effective


def test_admission_grants_never_allow_sending_a_max_report():
    assert PERM_BOTS_MANAGE_GLOBAL not in closure(
        {PERM_ADMISSION_DATA_MANAGE, PERM_ADMISSION_VIEW}
    )


# Сужения, сделанные намеренно: приёмную кампанию видят только роли приёмной
# комиссии и руководство (access_boundaries.ADMISSION_ROLES).
INTENTIONAL_REMOVALS: dict[str, tuple[str, ...]] = {
    "curator": (PERM_ADMISSION_VIEW,),
    "employee": (PERM_ADMISSION_VIEW,),
}


@pytest.mark.parametrize("role_code", sorted(LEGACY_ROLE_PERMISSIONS))
def test_no_role_loses_access(role_code):
    old = capability_map(translate(set(LEGACY_ROLE_PERMISSIONS[role_code])))
    new = capability_map(set(ROLE_DEFAULT_PERMISSIONS[role_code]))
    removed = capability_map(set(INTENTIONAL_REMOVALS.get(role_code, ())))
    lost = {
        key: rank
        for key, rank in old.items()
        if new.get(key, 0) < rank and key not in removed
    }
    assert not lost, lost


@pytest.mark.parametrize("role_code", sorted(LEGACY_ROLE_PERMISSIONS))
def test_no_unexplained_access_expansion(role_code):
    old = capability_map(translate(set(LEGACY_ROLE_PERMISSIONS[role_code])))
    new = capability_map(set(ROLE_DEFAULT_PERMISSIONS[role_code]))
    allowed = capability_map(set(INTENTIONAL_ADDITIONS.get(role_code, ())))
    widened = {
        key: rank
        for key, rank in new.items()
        if rank > old.get(key, 0) and rank > allowed.get(key, 0)
    }
    assert not widened, widened


def test_legacy_map_only_targets_known_codes():
    for old_code, new_codes in LEGACY_TO_NEW.items():
        for code in new_codes:
            assert code in PERMISSION_BY_CODE, f"{old_code} -> {code}"


def test_bot_interact_and_curated_stats_are_not_access_grants():
    assert LEGACY_TO_NEW["bot.interact"] == ()
    assert LEGACY_TO_NEW["stats.curated.view"] == ()


def test_prune_redundant_drops_narrower_scope_of_same_action():
    kept = prune_redundant({PERM_PROFILES_VIEW_UNIT, PERM_PROFILES_VIEW_GLOBAL})
    assert kept == {PERM_PROFILES_VIEW_GLOBAL}


def test_admin_role_holds_only_the_wildcard():
    assert ROLE_DEFAULT_PERMISSIONS[ADMIN_ROLE] == (PERM_SYSTEM_ADMIN,)


# Итоги по всему институту -- у дирекции и учебного отдела; руководство кафедр
# видит итоги только своих кафедр, преподаватели и кураторы -- ничего.
PROACTIVE_REPORT_ROLES = (
    "academic_office",
    "academic_office_head",
    "deputy_director",
    "director",
)
PROACTIVE_DIRECTION_CODES = {
    PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL,
    PERM_PROACTIVE_MANAGE_GLOBAL,
    PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL,
}


def test_proactive_domain_is_in_the_catalog():
    assert DOMAIN_PROACTIVE in DOMAINS
    codes = {d.code for d in PERMISSION_DEFINITIONS if d.domain == DOMAIN_PROACTIVE}
    assert codes == {
        PERM_PROACTIVE_VIEW_OWN,
        PERM_PROACTIVE_REPORTS_VIEW_GLOBAL,
        PERM_PROACTIVE_REPORTS_VIEW_UNIT,
        *PROACTIVE_DIRECTION_CODES,
        PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT,
    }


def test_proactive_manage_implies_review_and_reports_but_not_prizes():
    effective = closure({PERM_PROACTIVE_MANAGE_GLOBAL})
    assert PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_GLOBAL in effective
    assert PERM_PROACTIVE_REPORTS_VIEW_GLOBAL in effective
    assert PERM_PROACTIVE_PRIZES_ISSUE_GLOBAL not in effective


@pytest.mark.parametrize("role_code", sorted(ROLE_DEFAULT_PERMISSIONS))
def test_proactive_grants_by_role(role_code):
    granted = {c for c in ROLE_DEFAULT_PERMISSIONS[role_code] if c.startswith("proactive.")}
    expected: set[str] = set()
    if role_code in ("student", "student_curator"):
        expected = {PERM_PROACTIVE_VIEW_OWN}
    elif role_code in ("deputy_director", "director"):
        expected = {PERM_PROACTIVE_REPORTS_VIEW_GLOBAL, *PROACTIVE_DIRECTION_CODES}
    elif role_code in PROACTIVE_REPORT_ROLES:
        expected = {PERM_PROACTIVE_REPORTS_VIEW_GLOBAL}
    if role_code in {"department_head", "deputy_department_head", "educational_work_responsible"}:
        expected |= {PERM_PROACTIVE_REPORTS_VIEW_UNIT, PERM_PROACTIVE_ACHIEVEMENTS_REVIEW_UNIT}
    assert granted == expected


SCIENCE_OWN_ROLES = ("employee", "teacher", "engineer", "laboratory_assistant")
SCIENCE_UNIT_ROLES = (
    "curator",
    "deputy_department_head",
    "department_head",
    "deputy_laboratory_head",
    "laboratory_head",
)
SCIENCE_GLOBAL_ROLES = (
    "academic_office",
    "academic_office_head",
    "deputy_director",
    "director",
)


def test_science_domain_is_in_the_catalog():
    from src.permissions.catalog import DOMAIN_SCIENCE

    assert DOMAIN_SCIENCE in DOMAINS
    codes = {d.code for d in PERMISSION_DEFINITIONS if d.domain == DOMAIN_SCIENCE}
    assert codes == {
        "science.publications.manage.own",
        "science.publications.view.unit",
        "science.publications.manage.unit",
        "science.publications.view.global",
        "science.publications.manage.global",
        "science.publications.search.global",
    }


def test_science_scopes_widen_monotonically():
    global_manage = closure({"science.publications.manage.global"})
    assert {
        "science.publications.view.global",
        "science.publications.manage.unit",
        "science.publications.view.unit",
        "science.publications.manage.own",
    } <= global_manage
    unit_view = closure({"science.publications.view.unit"})
    assert "science.publications.manage.unit" not in unit_view
    assert "science.publications.view.global" not in unit_view


@pytest.mark.parametrize("role_code", sorted(ROLE_DEFAULT_PERMISSIONS))
def test_science_grants_by_role(role_code):
    granted = {c for c in ROLE_DEFAULT_PERMISSIONS[role_code] if c.startswith("science.")}
    expected: set[str] = set()
    if role_code in SCIENCE_OWN_ROLES:
        expected = {"science.publications.manage.own"}
    elif role_code in SCIENCE_UNIT_ROLES:
        expected = {"science.publications.manage.unit"}
    elif role_code in SCIENCE_GLOBAL_ROLES:
        expected = {"science.publications.manage.global"}
    assert granted == expected


def test_students_never_reach_science():
    for role_code in ("student", "student_curator"):
        assert not any(
            c.startswith("science.")
            for c in closure(set(ROLE_DEFAULT_PERMISSIONS[role_code]))
        )


def test_science_migration_matches_role_defaults():
    import importlib.util
    from pathlib import Path

    path = next(Path("alembic/versions").glob("*_0038_science_permissions.py"))
    spec = importlib.util.spec_from_file_location("m0038", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for role_code, codes in module.ROLE_GRANTS.items():
        role_science = {
            c for c in ROLE_DEFAULT_PERMISSIONS[role_code] if c.startswith("science.")
        }
        assert role_science == set(codes), role_code
    catalog = {d.code: d.description for d in PERMISSION_DEFINITIONS}
    for code, description in module.PERMISSIONS:
        assert catalog[code] == description
