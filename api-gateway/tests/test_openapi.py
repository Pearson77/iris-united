import httpx
import pytest
from src.config import Settings
from src.openapi import OpenAPIAggregator
from src.routing import build_service_routes
from src.store import GatewayStore


@pytest.mark.asyncio
async def test_openapi_is_merged_namespaced_and_internal_paths_are_hidden() -> None:
    source = {
        "openapi": "3.1.0",
        "info": {"title": "service", "version": "1"},
        "paths": {
            "/items": {
                "get": {
                    "operationId": "list_items",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Item"}
                                }
                            },
                        }
                    },
                }
            },
            "/internal/ingest": {"post": {"responses": {"204": {"description": "ok"}}}},
        },
        "components": {"schemas": {"Item": {"type": "object"}}},
    }

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=source)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    store = GatewayStore("redis://unused")
    routes = build_service_routes(Settings())
    aggregator = OpenAPIAggregator(
        client,
        store,
        routes,
        lambda: {
            "openapi": "3.1.0",
            "info": {"title": "gateway", "version": "1"},
            "paths": {},
        },
        60,
    )

    schema = await aggregator.aggregate()

    assert "/api/priem/items" in schema["paths"]
    assert "/api/priem/internal/ingest" not in schema["paths"]
    assert "priem__Item" in schema["components"]["schemas"]
    ref = schema["paths"]["/api/priem/items"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/priem__Item"
    await client.aclose()
