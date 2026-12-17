import json

import httpx
import pytest

from src.services.users_client import UsersClient, UsersServiceError


@pytest.mark.asyncio
async def test_derived_students_request_is_explicit_and_actor_scoped():
    bodies = []

    def respond(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"recipients": [], "summary": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = UsersClient("https://users.invalid", "test-token", http)
        items = [{"type": "study_group", "ids": [219, 220]}]
        await client.resolve_audience(items, actor_id=185, students_only=True)
        await client.resolve_audience(items, actor_id=186)
    assert bodies[0] == {"items": items, "actor_id": 185, "system_context": False, "students_only": True}
    assert "students_only" not in bodies[1]
    assert bodies[1]["actor_id"] == 186


@pytest.mark.asyncio
@pytest.mark.parametrize("status,payload,error", [
    (403, {}, PermissionError),
    (503, {}, UsersServiceError),
    (200, {"authorized": False, "groups": []}, UsersServiceError),
    (200, {"authorized": True}, UsersServiceError),
    (200, {"authorized": True, "groups": {}}, UsersServiceError),
])
async def test_group_email_dependency_never_turns_rejection_or_malformed_data_into_empty_success(status, payload, error):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(status, json=payload))) as http:
        with pytest.raises(error):
            await UsersClient("https://users.invalid", "test-token", http).resolve_group_email_audience([219], 185)


@pytest.mark.asyncio
async def test_group_email_payload_keeps_group_ids_and_actor():
    received = []
    payload = {"authorized": True, "groups": [{"group_id": 219, "title": "ЭНБО-01-26", "mailing_email": "group@example.invalid", "ambiguous": False}]}

    def respond(request):
        received.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        result = await UsersClient("https://users.invalid", "test-token", http).resolve_group_email_audience([219], 185)
    assert result == payload
    assert received == [("/internal/email/groups", {"group_ids": [219], "actor_id": 185})]
