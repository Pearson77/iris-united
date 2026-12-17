"""Unit tests for the multi-type audience helpers (пул целей «Поиск студентов и групп»)."""

import pytest

from src.services.broadcast_service import BroadcastService


def test_normalize_prefers_targets_and_drops_empty_id_items():
    items = BroadcastService._normalize_target_items(
        "search",
        [],
        [
            {"type": "study_group", "ids": [1, 2]},
            {"type": "person", "ids": []},
            {"type": "all_students", "ids": []},
        ],
    )
    assert items == [
        {"type": "study_group", "ids": [1, 2]},
        {"type": "all_students", "ids": []},
    ]


def test_normalize_falls_back_to_single_descriptor():
    assert BroadcastService._normalize_target_items("department", [5, 6], None) == [
        {"type": "department", "ids": [5, 6]}
    ]
    assert BroadcastService._normalize_target_items("all_students", [], None) == [
        {"type": "all_students", "ids": []}
    ]


def test_items_for_resolve_strips_ids_from_bulk():
    resolve = BroadcastService._items_for_resolve(
        [
            {"type": "study_group", "ids": [1]},
            {"type": "all_students", "ids": []},
        ]
    )
    assert resolve == [
        {"type": "study_group", "ids": [1]},
        {"type": "all_students"},
    ]


def test_validate_rejects_empty_selection_and_missing_ids():
    svc = BroadcastService.__new__(BroadcastService)
    with pytest.raises(ValueError):
        svc._validate_target_items([])
    with pytest.raises(ValueError, match="получателя"):
        svc._validate_target_items([{"type": "study_group", "ids": []}])

    svc._validate_target_items([{"type": "study_group", "ids": [1]}])
    svc._validate_target_items([{"type": "all_students", "ids": []}])
