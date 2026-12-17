import json

import httpx
import pytest

from src.config import Settings
from src.services.dialog_notifier import notify_dialog_binding_changes


@pytest.mark.asyncio
async def test_dialog_binding_notification_uses_internal_contract():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"status": "ok"})

    settings = Settings(
        SENDER_SERVICE_INTERNAL_URL="http://sender-service:8007",
        INTERNAL_SERVICE_TOKEN="shared-secret",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        delivered = await notify_dialog_binding_changes(
            settings,
            profile_id=7,
            full_name="Иванов Иван",
            changes=[
                {
                    "channel": "max",
                    "old_user_id": 10,
                    "new_user_id": 11,
                }
            ],
            client=client,
        )

    assert delivered is True
    assert len(requests) == 1
    request = requests[0]
    assert request.url == "http://sender-service:8007/internal/dialog-bindings/changed"
    assert request.headers["x-internal-token"] == "shared-secret"
    assert json.loads(request.content) == {
        "profile_id": 7,
        "full_name": "Иванов Иван",
        "changes": [
            {"channel": "max", "old_user_id": 10, "new_user_id": 11}
        ],
    }
