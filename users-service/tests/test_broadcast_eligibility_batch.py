import pytest
from sqlalchemy import event
from src.api.routers.internal import BroadcastEligibilityIn, broadcast_delivery_eligibility
from tests.test_broadcast_suppression_independent import suppression_scene  # noqa: F401
from tests.test_email_audience_independent import email_scene  # noqa: F401


@pytest.mark.asyncio
async def test_batch_preserves_order_and_independent_decisions(suppression_scene):
    scene = suppression_scene
    targets = [
        {"profile_id": 200, "max_user_id": 100200, "student_audience": True},
        {"profile_id": 200, "max_user_id": 999999999},
        {"kind": "conversation", "group_id": scene["groups"][0]},
        {"profile_id": 999999999},
        {"email": "student@example.org", "profile_id": 200},
        {"kind": "entrant"},
        {"profile_id": 200, "email": "unknown@example.org"},
    ]
    expected = []
    for target in targets:
        result = await broadcast_delivery_eligibility(
            BroadcastEligibilityIn(actor_id=999, targets=[target]), scene["db"])
        expected.extend(result["results"])
    result = await broadcast_delivery_eligibility(
        BroadcastEligibilityIn(actor_id=999, targets=targets), scene["db"])
    assert result["results"] == expected
    assert [r["allowed"] for r in result["results"]] == [True, False, True, False, True, True, False]


@pytest.mark.asyncio
async def test_large_batch_does_not_query_per_target(suppression_scene):
    db = suppression_scene["db"]
    count = 0
    def counted(*args):
        nonlocal count
        count += 1
    engine = db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", counted)
    try:
        counts = []
        for size in (1, 500):
            db.expire_all()
            count = 0
            result = await broadcast_delivery_eligibility(BroadcastEligibilityIn(
                actor_id=999, targets=[{"profile_id": 200, "max_user_id": 100200}] * size), db)
            assert all(r["allowed"] for r in result["results"])
            counts.append(count)
        assert counts[1] <= counts[0] + 2
    finally:
        event.remove(engine, "before_cursor_execute", counted)
