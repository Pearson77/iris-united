import httpx
import pytest

from src.services import academic_statistics


@pytest.mark.asyncio
async def test_academic_summary_preserves_fractional_initiative_points(monkeypatch):
    transport = httpx.MockTransport(lambda request: httpx.Response(200,
        json={"items": [{"profile_id": 11, "earned": 6.76}]}))
    client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(academic_statistics.httpx, "AsyncClient", lambda **kwargs: client)
    assert await academic_statistics.initiative_totals([11]) == {11: 6.76}
