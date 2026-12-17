
from src.api.authorization import SenderContext


def broadcast(
    *, owner: int | None = None, subdivisions=(), status: str = "draft"
) -> dict:
    return {
        "id": 1,
        "status": status,
        "created_by_id": owner,
        "subdivision_ids": list(subdivisions),
        "author_subdivision_id": None,
    }


def ctx(permissions, *, actor_id: int | None = 10, subdivisions=()) -> SenderContext:
    return SenderContext(
        actor_id=actor_id,
        permissions=set(permissions),
        subdivision_ids=set(subdivisions),
    )


# --- own scope -------------------------------------------------------------------------


def test_own_scope_opens_only_ones_own_broadcast():
    actor = ctx({"broadcasts.view.own", "broadcasts.manage.own"}, actor_id=10)
    assert actor.can_view_broadcast(broadcast(owner=10))
    assert actor.can_manage_broadcast(broadcast(owner=10))
    assert not actor.can_view_broadcast(broadcast(owner=11))


def test_own_scope_does_not_open_a_colleague_broadcast_of_the_same_kind():
    """Two curators of the same кафедра still cannot edit each other's drafts."""
    actor = ctx(
        {"broadcasts.create.curated", "broadcasts.manage.own", "broadcasts.view.own"},
        actor_id=10,
    )
    assert not actor.can_manage_broadcast(broadcast(owner=11, subdivisions=[5]))


# --- unit scope ------------------------------------------------------------------------


def test_unit_view_reaches_the_subdivision_and_stops_there():
    actor = ctx({"broadcasts.view.unit"}, actor_id=10, subdivisions=[5])
    assert actor.can_view_broadcast(broadcast(owner=11, subdivisions=[5]))
    assert not actor.can_view_broadcast(broadcast(owner=11, subdivisions=[6]))


def test_unit_view_is_not_unit_manage():
    actor = ctx({"broadcasts.view.unit"}, actor_id=10, subdivisions=[5])
    foreign = broadcast(owner=11, subdivisions=[5])
    assert actor.can_view_broadcast(foreign)
    assert not actor.can_manage_broadcast(foreign)


def test_unit_manage_reaches_a_colleague_broadcast():
    actor = ctx({"broadcasts.manage.unit"}, actor_id=10, subdivisions=[5])
    assert actor.can_manage_broadcast(broadcast(owner=11, subdivisions=[5]))


def test_unit_grant_without_membership_reaches_nothing_but_ones_own():
    actor = ctx({"broadcasts.manage.unit"}, actor_id=10, subdivisions=[])
    assert not actor.can_manage_broadcast(broadcast(owner=11, subdivisions=[5]))
    assert actor.can_manage_broadcast(broadcast(owner=10))


def test_global_scope_reaches_everything():
    actor = ctx({"broadcasts.manage.global", "broadcasts.view.global"}, actor_id=10)
    assert actor.can_view_broadcast(broadcast(owner=11, subdivisions=[6]))
    assert actor.can_manage_broadcast(broadcast(owner=11, subdivisions=[6]))


def test_system_admin_is_treated_as_global_even_unexpanded():
    actor = ctx({"system.admin"}, actor_id=1)
    assert actor.can_manage_broadcast(broadcast(owner=999, subdivisions=[6]))


def test_a_broadcast_with_no_resolvable_subdivision_stays_with_its_author():
    orphan = broadcast(owner=11, subdivisions=[])
    unit_manager = ctx({"broadcasts.manage.unit"}, actor_id=10, subdivisions=[5])
    assert not unit_manager.can_view_broadcast(orphan)
    assert ctx({"system.admin"}, actor_id=1).can_view_broadcast(orphan)


def test_the_author_snapshot_is_used_when_no_link_rows_exist():
    legacy = {
        "id": 1,
        "status": "draft",
        "created_by_id": 11,
        "author_subdivision_id": 5,
    }
    assert ctx(
        {"broadcasts.view.unit"}, actor_id=10, subdivisions=[5]
    ).can_view_broadcast(legacy)
    assert not ctx(
        {"broadcasts.view.unit"}, actor_id=10, subdivisions=[6]
    ).can_view_broadcast(legacy)


# --- anonymous ---------------------------------------------------------------------------


def test_an_unidentified_actor_reaches_nothing_without_a_global_grant():
    anonymous = ctx({"broadcasts.manage.unit"}, actor_id=None, subdivisions=[])
    assert not anonymous.can_view_broadcast(broadcast(owner=None))
    assert not anonymous.can_manage_broadcast(broadcast(owner=11, subdivisions=[5]))


def test_capabilities_follow_status_as_well_as_scope():
    owner = ctx({"broadcasts.manage.own", "broadcasts.view.own"}, actor_id=10)
    draft = owner.broadcast_capabilities(broadcast(owner=10, status="draft"))
    assert draft["can_edit"] and draft["can_send"] and not draft["can_cancel"]

    sent = owner.broadcast_capabilities(broadcast(owner=10, status="sent"))
    assert not sent["can_edit"] and not sent["can_send"]
    assert sent["can_edit_sent_message"]

    partially_failed = owner.broadcast_capabilities(
        broadcast(owner=10, status="partial_failed")
    )
    assert not partially_failed["can_edit"] and not partially_failed["can_send"]
    assert partially_failed["can_edit_sent_message"]

    scheduled = owner.broadcast_capabilities(broadcast(owner=10, status="scheduled"))
    assert scheduled["can_cancel"]


def test_capabilities_of_a_foreign_broadcast_are_all_closed():
    viewer = ctx({"broadcasts.view.unit"}, actor_id=10, subdivisions=[5])
    caps = viewer.broadcast_capabilities(broadcast(owner=11, subdivisions=[5]))
    assert caps["can_view"] and caps["can_export"]
    assert not any(
        caps[key] for key in ("can_edit", "can_delete", "can_send", "can_duplicate")
    )


def test_broadcast_management_never_confers_chat_management():
    actor = ctx({"broadcasts.manage.global"}, actor_id=10)
    assert actor.chat_manage_scope == ""
    assert actor.chat_view_scope == ""


def test_chat_grants_do_not_confer_broadcast_management():
    actor = ctx({"chats.manage.global"}, actor_id=10)
    assert actor.manage_scope == ""


# --- переписка с ботом ------------------------------------------------------------------
#
# Область видимости здесь считается по собеседнику, а не по автору сообщения: куратор
# отвечает своим студентам, руководство кафедры -- её людям.


def dialog(*, group: int | None = None, subdivisions=()) -> dict:
    return {"study_group_id": group, "subdivision_ids": list(subdivisions)}


def dialog_ctx(permissions, *, subdivisions=(), groups=()) -> SenderContext:
    context = ctx(permissions, subdivisions=subdivisions)
    context.curated_group_ids = set(groups)
    return context


def test_curator_reaches_only_the_dialogs_of_curated_groups():
    actor = dialog_ctx(
        {"dialogs.write.curated", "dialogs.view.curated"}, groups={10}
    )
    assert actor.can_view_dialog(dialog(group=10))
    assert actor.can_write_dialog(dialog(group=10))
    assert not actor.can_view_dialog(dialog(group=11))
    # Подразделение куратору доступа не даёт: его область -- группы.
    assert not actor.can_view_dialog(dialog(subdivisions=[3]))


def test_unit_scope_reaches_the_dialogs_of_its_subdivision():
    actor = dialog_ctx(
        {"dialogs.write.unit", "dialogs.view.unit", "dialogs.write.curated", "dialogs.view.curated"},
        subdivisions={3},
    )
    assert actor.can_view_dialog(dialog(subdivisions=[3]))
    assert not actor.can_view_dialog(dialog(subdivisions=[4]))


def test_global_scope_reaches_a_thread_without_a_profile():
    actor = dialog_ctx({"dialogs.view.global"})
    # У незарегистрированного нет ни группы, ни подразделения -- он доступен только
    # глобальной области, иначе был бы виден всем подряд.
    assert actor.can_view_dialog(dialog())
    assert not dialog_ctx({"dialogs.view.unit"}, subdivisions={3}).can_view_dialog(dialog())


def test_broadcast_rights_do_not_open_the_dialogs_section():
    actor = dialog_ctx({"broadcasts.view.global", "broadcasts.manage.global"})
    assert not actor.can_reach_dialogs
    assert actor.dialog_view_scope == ""
    assert not actor.can_view_dialog(dialog(group=1))


def test_system_admin_reaches_every_dialog():
    actor = dialog_ctx({"system.admin"})
    assert actor.can_view_dialog(dialog())
    assert actor.can_write_dialog(dialog(group=99))


# --- ранг автора: рассылки дирекции у руководства кафедры --------------------------


def targeted(*items, owner: int = 11, subdivisions=(5,)) -> dict:
    payload = broadcast(owner=owner, subdivisions=subdivisions)
    payload["targets"] = [
        {"type": kind, "ids": list(ids)} for kind, ids in items
    ]
    return payload


DEPUTY_DIRECTOR = 59
DEPARTMENT_HEAD = 40


def head_ctx():
    return ctx({"broadcasts.view.unit"}, actor_id=10, subdivisions=[5])


def test_colleague_broadcast_is_visible_whatever_its_audience():
    """Ранг сверяется только у дирекции — коллега по кафедре виден всегда."""
    actor = head_ctx()
    assert actor.can_view_broadcast(
        targeted(("all_students", [])), DEPARTMENT_HEAD
    )


def test_institute_wide_broadcast_of_top_management_is_hidden():
    actor = head_ctx()
    assert not actor.can_view_broadcast(
        targeted(("all_students", [])), DEPUTY_DIRECTOR
    )
    assert not actor.can_view_broadcast(targeted(("role", [3])), DEPUTY_DIRECTOR)


def test_top_management_broadcast_addressed_to_the_department_is_visible():
    actor = head_ctx()
    assert actor.can_view_broadcast(
        targeted(("department", [5])), DEPUTY_DIRECTOR
    )


def test_top_management_broadcast_to_another_department_is_hidden():
    actor = head_ctx()
    assert not actor.can_view_broadcast(
        targeted(("department", [5, 6])), DEPUTY_DIRECTOR
    )


def test_narrow_audience_of_top_management_reaches_the_department():
    """Аудитория из людей и групп институт не охватывает — прятать нечего."""
    actor = head_ctx()
    assert actor.can_view_broadcast(
        targeted(("study_group", [7]), ("person", [42])), DEPUTY_DIRECTOR
    )


def test_own_broadcast_is_never_filtered_by_rank():
    actor = ctx({"broadcasts.view.unit"}, actor_id=10, subdivisions=[5])
    mine = targeted(("all_students", []), owner=10)
    assert actor.can_view_broadcast(mine, DEPUTY_DIRECTOR)


def test_global_reader_is_not_filtered_by_rank():
    actor = ctx({"broadcasts.view.global"}, actor_id=10, subdivisions=[5])
    assert actor.can_view_broadcast(
        targeted(("all_students", [])), DEPUTY_DIRECTOR
    )


def test_broadcast_without_targets_from_top_management_is_hidden():
    """Пустая аудитория кафедрой не ограничена — её нельзя признать своей."""
    actor = head_ctx()
    assert not actor.can_view_broadcast(
        broadcast(owner=11, subdivisions=[5]), DEPUTY_DIRECTOR
    )
