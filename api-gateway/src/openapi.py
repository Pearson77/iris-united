from __future__ import annotations

import asyncio
import copy
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx

from .routing import ServiceRoute
from .store import GatewayStore

logger = logging.getLogger(__name__)


class OpenAPIAggregator:
    def __init__(
        self,
        client: httpx.AsyncClient,
        store: GatewayStore,
        routes: tuple[ServiceRoute, ...],
        gateway_schema: Callable[[], dict[str, Any]],
        cache_ttl_seconds: int,
    ) -> None:
        self.client = client
        self.store = store
        self.routes = routes
        self.gateway_schema = gateway_schema
        self.cache_ttl_seconds = cache_ttl_seconds

    async def aggregate(self) -> dict[str, Any]:
        cached = await self.store.get("openapi:combined:v2")
        if cached is not None:
            return json.loads(cached)

        schema = copy.deepcopy(self.gateway_schema())
        schema.setdefault("components", {}).setdefault("securitySchemes", {})[
            "GatewaySession"
        ] = {
            "type": "apiKey",
            "in": "cookie",
            "name": "users_access",
            "description": "HttpOnly-сессия users-service, устанавливается POST /api/users/login.",
        }
        schema.get("paths", {}).get("/api/gateway/services/health", {}).get(
            "get", {}
        )["security"] = [{"GatewaySession": []}]
        schema["tags"] = [
            {"name": route.title, "description": f"Операции {route.name}-service"}
            for route in self.routes
        ] + list(schema.get("tags", []))

        unavailable: list[str] = []
        fetched = await asyncio.gather(
            *(self._fetch_service_schema(route) for route in self.routes)
        )
        for route, service_schema, exc in fetched:
            if exc is not None or service_schema is None:
                unavailable.append(route.name)
                logger.warning("OpenAPI unavailable for %s: %s", route.name, exc)
                continue
            self._merge_service(schema, route, service_schema)

        if unavailable:
            schema["x-unavailable-services"] = unavailable
        encoded = json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        await self.store.set(
            "openapi:combined:v2", encoded, self.cache_ttl_seconds
        )
        return schema

    async def _fetch_service_schema(
        self, route: ServiceRoute
    ) -> tuple[ServiceRoute, dict[str, Any] | None, Exception | None]:
        try:
            response = await self.client.get(f"{route.upstream}/openapi.json")
            response.raise_for_status()
            return route, response.json(), None
        except (httpx.HTTPError, ValueError) as exc:
            return route, None, exc

    def _merge_service(
        self,
        target: dict[str, Any],
        route: ServiceRoute,
        source: dict[str, Any],
    ) -> None:
        source = _namespace_references(copy.deepcopy(source), route.name)
        target_paths = target.setdefault("paths", {})
        for path, path_item in source.get("paths", {}).items():
            if path == "/internal" or path.startswith("/internal/"):
                continue
            public_path = f"{route.prefix}{path if path.startswith('/') else '/' + path}"
            for method, operation in path_item.items():
                if not isinstance(operation, dict) or method.lower() not in {
                    "get",
                    "put",
                    "post",
                    "delete",
                    "options",
                    "head",
                    "patch",
                    "trace",
                }:
                    continue
                operation["operationId"] = (
                    f"{route.name}__{operation.get('operationId', method + '_' + path)}"
                )
                original_tags = operation.get("tags", [])
                operation["tags"] = [route.title, *original_tags]
                if _documented_as_protected(route, path):
                    operation["security"] = [{"GatewaySession": []}]
            target_paths[public_path] = path_item

        target_components = target.setdefault("components", {})
        for section, values in source.get("components", {}).items():
            target_components.setdefault(section, {}).update(values)


def _documented_as_protected(route: ServiceRoute, path: str) -> bool:
    if route.name == "users":
        return path not in {"/health", "/login", "/refresh"}
    return route.requires_auth(f"{route.prefix}{path}")


def _namespace_references(value: Any, namespace: str) -> Any:
    if isinstance(value, dict):
        renamed: dict[str, Any] = {}
        for key, item in value.items():
            if key == "$ref" and isinstance(item, str) and item.startswith("#/components/"):
                parts = item.split("/")
                if len(parts) >= 4:
                    parts[3] = f"{namespace}__{parts[3]}"
                    item = "/".join(parts)
            renamed[key] = _namespace_references(item, namespace)
        components = renamed.get("components")
        if isinstance(components, dict):
            for section, items in list(components.items()):
                if isinstance(items, dict):
                    components[section] = {
                        f"{namespace}__{name}": item for name, item in items.items()
                    }
        return renamed
    if isinstance(value, list):
        return [_namespace_references(item, namespace) for item in value]
    return value
