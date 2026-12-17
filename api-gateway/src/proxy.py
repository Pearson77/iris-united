from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from .config import Settings
from .routing import ServiceRoute
from .security import AuthVerifier, Identity, anonymous_principal, client_ip
from .store import CachedResponse, GatewayStore, RateLimitResult

_HOP_BY_HOP = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"te",
    b"trailer",
    b"transfer-encoding",
    b"upgrade",
}
_SPOOFABLE = {
    b"host",
    b"x-real-ip",
    b"x-forwarded-for",
    b"x-forwarded-host",
    b"x-forwarded-proto",
    b"x-user-id",
    b"x-user-name",
    b"x-user-roles",
    b"x-user-highest-role",
    b"x-user-permissions",
}
_CACHE_HEADERS = {
    "content-type",
    "content-disposition",
    "cache-control",
    "etag",
    "last-modified",
}
_SESSION_HEADERS = {b"authorization", b"cookie"}


class ProxyService:
    def __init__(
        self,
        client: httpx.AsyncClient,
        store: GatewayStore,
        verifier: AuthVerifier,
        settings: Settings,
    ) -> None:
        self.client = client
        self.store = store
        self.verifier = verifier
        self.settings = settings

    async def forward(self, request: Request, route: ServiceRoute) -> Response:
        identity = await self.verifier.verify(request) if route.requires_auth(request.url.path) else None
        rate = await self._check_rate_limit(request, route, identity)
        if not rate.allowed:
            return JSONResponse(
                {"detail": "Слишком много запросов. Повторите попытку позже."},
                status_code=429,
                headers=self._rate_headers(rate),
            )

        cache_key: str | None = None
        if self._cache_candidate(request, route):
            cache_key = await self._cache_key(request, route, identity)
            cached = await self.store.get(cache_key)
            if cached is not None:
                response = self._cached_response(CachedResponse.deserialize(cached), "HIT")
                self._apply_rate_headers(response, rate)
                return response

        upstream = await self._send(request, route, identity)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and upstream.status_code < 400:
            await self.store.invalidate(route.name)

        if cache_key is not None:
            buffered = await self._buffer_cacheable(upstream)
            if buffered is not None:
                cached_response, fits_cache = buffered
                if fits_cache:
                    await self.store.set(
                        cache_key,
                        cached_response.serialize(),
                        route.cache_ttl_seconds,
                    )
                response = self._cached_response(
                    cached_response, "MISS" if fits_cache else "BYPASS"
                )
                self._apply_rate_headers(response, rate)
                return response

        response = self._streaming_response(upstream)
        response.headers["X-Gateway-Cache"] = "BYPASS"
        self._apply_rate_headers(response, rate)
        return response

    async def _send(
        self, request: Request, route: ServiceRoute, identity: Identity | None
    ) -> httpx.Response:
        # The route gate has already rejected ambiguous encoded separators and dot
        # segments. Forward Starlette's decoded path so no later hop can interpret
        # a second, more privileged path than the one we authorized.
        path = route.upstream_path(request.url.path)
        query = request.scope.get("query_string", b"").decode("ascii")
        url = f"{route.upstream}{path}{'?' + query if query else ''}"
        headers = self._upstream_headers(request, route, identity)
        upstream_request = self.client.build_request(
            request.method,
            url,
            headers=headers,
            content=self._request_body(request),
        )
        try:
            return await self.client.send(upstream_request, stream=True)
        except httpx.TimeoutException:
            return httpx.Response(
                504,
                content=b'{"detail":"Upstream request timed out"}',
                headers={"content-type": "application/json"},
                request=upstream_request,
            )
        except httpx.HTTPError:
            return httpx.Response(
                502,
                content=b'{"detail":"Upstream service is unavailable"}',
                headers={"content-type": "application/json"},
                request=upstream_request,
            )

    async def _request_body(self, request: Request) -> AsyncIterator[bytes]:
        async for chunk in request.stream():
            yield chunk

    def _upstream_headers(
        self, request: Request, route: ServiceRoute, identity: Identity | None
    ) -> list[tuple[bytes, bytes]]:
        excluded = _HOP_BY_HOP | _SPOOFABLE | {b"accept-encoding"}
        if identity is not None and route.name != "users":
            # Downstream services authorize the trusted X-User-* identity. They do
            # not need reusable browser credentials, so do not leak the session.
            excluded |= _SESSION_HEADERS
        headers = [
            (name, value)
            for name, value in request.headers.raw
            if name.lower() not in excluded
        ]
        forwarded_proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        forwarded_host = request.headers.get("host", "")
        # client_ip is already validated, so this is a bare address and the chain
        # handed downstream has exactly one element: whatever the client sent under
        # these names was dropped above as spoofable and is not carried over.
        observed_ip = client_ip(request)
        if observed_ip:
            ip = observed_ip.encode("ascii")
            headers.extend([(b"x-real-ip", ip), (b"x-forwarded-for", ip)])
        headers.extend(
            [
                (b"x-forwarded-proto", forwarded_proto.encode("ascii")),
                (
                    b"x-forwarded-host",
                    forwarded_host.encode("latin-1", errors="replace"),
                ),
                (b"x-forwarded-prefix", route.prefix.encode("ascii")),
                (b"accept-encoding", b"identity"),
            ]
        )
        if identity is not None:
            headers.extend(
                (name.encode("ascii"), value.encode("latin-1", errors="replace"))
                for name, value in identity.upstream_headers().items()
            )
        return headers

    async def _check_rate_limit(
        self, request: Request, route: ServiceRoute, identity: Identity | None
    ) -> RateLimitResult:
        path = route.upstream_path(request.url.path)
        limit = self.settings.rate_limit_requests
        bucket = route.name
        if route.name == "users" and path in {"/login", "/refresh"}:
            limit = self.settings.auth_rate_limit_requests
            bucket = "auth"
        elif route.name == "bot" and path in {"/webhook", "/webhook/telegram"}:
            limit = self.settings.webhook_rate_limit_requests
            bucket = "webhook"
        principal = (
            f"user:{identity.user_id}"
            if identity and identity.user_id
            else f"ip:{client_ip(request) or 'unknown'}"
        )
        return await self.store.check_rate_limit(
            f"{bucket}:{principal}",
            limit=limit,
            window_seconds=self.settings.rate_limit_window_seconds,
        )

    def _cache_candidate(self, request: Request, route: ServiceRoute) -> bool:
        cache_control = request.headers.get("cache-control", "").lower()
        return (
            request.method == "GET"
            and route.cache_ttl_seconds > 0
            and "no-cache" not in cache_control
            and "no-store" not in cache_control
            and "range" not in request.headers
        )

    async def _cache_key(
        self, request: Request, route: ServiceRoute, identity: Identity | None
    ) -> str:
        version = await self.store.namespace_version(route.name)
        principal = (
            self._identity_cache_principal(identity)
            if identity and identity.user_id
            else anonymous_principal(request)
        )
        material = json.dumps(
            {
                "service": route.name,
                "version": version,
                "path": request.scope.get(
                    "raw_path", request.url.path.encode("utf-8")
                ).decode("ascii", errors="backslashreplace"),
                "query": request.scope.get("query_string", b"").decode("ascii"),
                "principal": principal,
                "accept_language": request.headers.get("accept-language", ""),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return f"response:{hashlib.sha256(material.encode()).hexdigest()}"

    @staticmethod
    def _identity_cache_principal(identity: Identity) -> str:
        # Authorization changes must produce a different cache key immediately;
        # user_id alone could otherwise briefly serve a response after role revoke.
        authorization = (
            f"{identity.roles}\x1f{identity.highest_role}\x1f{identity.permissions}"
        )
        fingerprint = hashlib.sha256(authorization.encode("utf-8")).hexdigest()[:16]
        return f"user:{identity.user_id}:auth:{fingerprint}"

    async def _buffer_cacheable(
        self, upstream: httpx.Response
    ) -> tuple[CachedResponse, bool] | None:
        content_type = upstream.headers.get("content-type", "").lower()
        cache_control = upstream.headers.get("cache-control", "").lower()
        if (
            upstream.status_code != 200
            or not (content_type.startswith("application/json") or "+json" in content_type)
            or "set-cookie" in upstream.headers
            or "no-store" in cache_control
            or "private" in cache_control
        ):
            return None
        content_length = upstream.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.settings.cache_max_body_bytes:
                    return None
            except ValueError:
                pass
        body = await upstream.aread()
        await upstream.aclose()
        headers = {
            name: value
            for name, value in upstream.headers.items()
            if name.lower() in _CACHE_HEADERS
        }
        return (
            CachedResponse(upstream.status_code, headers, body),
            len(body) <= self.settings.cache_max_body_bytes,
        )

    def _cached_response(self, cached: CachedResponse, cache_status: str) -> Response:
        headers = dict(cached.headers)
        headers["X-Gateway-Cache"] = cache_status
        return Response(
            content=cached.body,
            status_code=cached.status_code,
            headers=headers,
        )

    def _streaming_response(self, upstream: httpx.Response) -> Response:
        if upstream.is_stream_consumed:
            response = Response(
                content=upstream.content,
                status_code=upstream.status_code,
            )
            response.raw_headers = [
                (name, value)
                for name, value in upstream.headers.raw
                if name.lower() not in _HOP_BY_HOP
            ]
            return response
        response = StreamingResponse(
            upstream.aiter_raw(),
            status_code=upstream.status_code,
            background=BackgroundTask(upstream.aclose),
        )
        response.raw_headers = [
            (name, value)
            for name, value in upstream.headers.raw
            if name.lower() not in _HOP_BY_HOP
        ]
        return response

    @staticmethod
    def _rate_headers(result: RateLimitResult) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(result.limit),
            "X-RateLimit-Remaining": str(result.remaining),
            "X-RateLimit-Reset": str(result.retry_after),
        }
        if not result.allowed:
            headers["Retry-After"] = str(result.retry_after)
        return headers

    def _apply_rate_headers(self, response: Response, result: RateLimitResult) -> None:
        for name, value in self._rate_headers(result).items():
            response.headers[name] = value
