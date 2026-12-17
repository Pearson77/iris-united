from collections import Counter

import httpx
from fastapi.testclient import TestClient

from src.config import Settings
from src.main import create_app


def gateway_settings(**overrides) -> Settings:
    return Settings(
        redis_url="redis://127.0.0.1:1/0",
        connect_timeout_seconds=0.05,
        request_timeout_seconds=1,
        **overrides,
    )


def test_protected_proxy_verifies_identity_strips_spoofed_headers_and_caches() -> None:
    calls: Counter[str] = Counter()

    async def handler(request: httpx.Request) -> httpx.Response:
        calls[request.url.path] += 1
        if request.url.path == "/verify":
            return httpx.Response(
                200,
                json={"status": "ok"},
                headers={
                    "X-User-Id": "42",
                    "X-User-Name": "verified",
                    "X-User-Roles": "admin",
                    "X-User-Permissions": "admission.view",
                },
            )
        assert request.headers["x-user-id"] == "42"
        assert request.headers["x-user-name"] == "verified"
        return httpx.Response(200, json={"value": 7})

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.cookies.set("users_access", "token")
        first = client.get(
            "/api/priem/stats", headers={"X-User-Id": "spoofed"}
        )
        second = client.get("/api/priem/stats")

    assert first.status_code == 200
    assert first.headers["x-gateway-cache"] == "MISS"
    assert second.headers["x-gateway-cache"] == "HIT"
    assert calls["/stats"] == 1
    assert calls["/verify"] == 2


def test_internal_routes_never_reach_upstream() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("blocked route reached upstream")

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        response = client.post("/api/files/internal/delete")

    assert response.status_code == 404


def test_ambiguous_internal_paths_never_reach_upstream() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("ambiguous route reached upstream")

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        for path in (
            "/api/files/%69nternal/files",
            "/api/files/internal%2Ffiles",
            "/api/files/%2e%2e/internal/files",
            "/api/files/%252e%252e/internal/files",
            "/api/files/%2525252525252525252e/internal/files",
            "/api/files//internal/files",
        ):
            assert client.get(path).status_code == 404


def test_protected_downstream_does_not_receive_browser_credentials() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/verify":
            assert request.headers["authorization"] == "Bearer session-token"
            assert "users_access_token=session-cookie" in request.headers["cookie"]
            return httpx.Response(200, headers={"X-User-Id": "42"})
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        assert request.headers["x-user-id"] == "42"
        return httpx.Response(200, json={"ok": True})

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.cookies.set("users_access_token", "session-cookie")
        response = client.get(
            "/api/priem/stats", headers={"Authorization": "Bearer session-token"}
        )

    assert response.status_code == 200


def test_verify_response_without_user_id_fails_closed() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/verify"
        return httpx.Response(200, json={"status": "ok"})

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.cookies.set("users_access_token", "token")
        response = client.get("/api/priem/stats")

    assert response.status_code == 502


def test_auth_rate_limit_returns_429_with_retry_after() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "bad credentials"})

    app = create_app(
        gateway_settings(auth_rate_limit_requests=1),
        http_transport=httpx.MockTransport(handler),
    )
    with TestClient(app) as client:
        first = client.post("/api/users/login", json={"username": "a", "password": "b"})
        second = client.post("/api/users/login", json={"username": "a", "password": "b"})

    assert first.status_code == 401
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) > 0


def test_successful_mutation_invalidates_service_cache() -> None:
    calls: Counter[str] = Counter()

    async def handler(request: httpx.Request) -> httpx.Response:
        calls[request.url.path] += 1
        if request.url.path == "/verify":
            return httpx.Response(200, headers={"X-User-Id": "42"}, json={"status": "ok"})
        return httpx.Response(200, json={"call": calls[request.url.path]})

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.cookies.set("users_access", "token")
        assert client.get("/api/priem/stats").headers["x-gateway-cache"] == "MISS"
        assert client.get("/api/priem/stats").headers["x-gateway-cache"] == "HIT"
        assert client.post("/api/priem/sync/run").status_code == 200
        assert client.get("/api/priem/stats").headers["x-gateway-cache"] == "MISS"

    assert calls["/stats"] == 2


def test_users_proxy_preserves_multiple_set_cookie_headers() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"user_id": 1},
            headers=[
                ("Set-Cookie", "users_access=one; Path=/; HttpOnly"),
                ("Set-Cookie", "users_refresh=two; Path=/; HttpOnly"),
            ],
        )

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        response = client.post("/api/users/login", json={"username": "a", "password": "b"})

    assert response.status_code == 200
    assert len(response.headers.get_list("set-cookie")) == 2


def test_forwarded_client_address_comes_from_the_chain_end_not_its_head() -> None:
    """Session history and audit logs downstream read this header.

    X-Real-IP is written by the frontend edge, the only host that can reach the
    gateway, so it is authoritative. X-Forwarded-For is not: the edge appends to
    the chain, so its left end is whatever a browser typed and only its right end
    describes a connection somebody actually observed.
    """
    seen: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["x-real-ip"] = request.headers.get("x-real-ip", "")
        seen["x-forwarded-for"] = request.headers.get("x-forwarded-for", "")
        return httpx.Response(200, json={"status": "ok"})

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.post(
            "/api/users/login",
            json={"username": "u", "password": "p"},
            headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.7"},
        )

    # The chain goes downstream as a single element, so nothing below can pick a
    # different one out of it.
    assert seen["x-real-ip"] == "203.0.113.7"
    assert seen["x-forwarded-for"] == "203.0.113.7"


def test_a_forwarded_header_that_is_not_an_address_is_not_passed_on() -> None:
    seen: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["x-real-ip"] = request.headers.get("x-real-ip", "")
        seen["x-forwarded-for"] = request.headers.get("x-forwarded-for", "")
        return httpx.Response(200, json={"status": "ok"})

    app = create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        client.post(
            "/api/users/login",
            json={"username": "u", "password": "p"},
            headers={"X-Forwarded-For": "unknown"},
        )

    # TestClient connects over an in-process transport with no peer address, so
    # nothing parseable is left: downstream sees no address at all rather than
    # a string shaped like one.
    assert seen["x-real-ip"] == ""
    assert seen["x-forwarded-for"] == ""
