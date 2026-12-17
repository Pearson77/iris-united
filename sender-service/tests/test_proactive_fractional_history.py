import httpx
import pytest

from src.services.proactive_client import ProactiveClient


@pytest.mark.asyncio
async def test_personal_history_accepts_fractional_points():
    def response(request):
        return httpx.Response(200, json={"profile_id": 11, "earned": 6.76,
            "items": [{"id": 1, "points": 3.38}], "next_before_id": None})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
        client = ProactiveClient("http://proactive", "test", client=http)
        result = await client.personal_initiative_history(11)
    assert result["earned"] == 6.76
    assert result["items"][0]["points"] == 3.38
