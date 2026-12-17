from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass

import httpx
from fastapi import Request


@dataclass(frozen=True, slots=True)
class Identity:
    user_id: str
    username: str
    roles: str
    highest_role: str
    permissions: str

    def upstream_headers(self) -> dict[str, str]:
        return {
            "X-User-Id": self.user_id,
            "X-User-Name": self.username,
            "X-User-Roles": self.roles,
            "X-User-Highest-Role": self.highest_role,
            "X-User-Permissions": self.permissions,
        }


class AuthenticationFailed(Exception):
    def __init__(self, status_code: int, body: bytes, content_type: str | None) -> None:
        super().__init__(f"authentication failed with HTTP {status_code}")
        self.status_code = status_code
        self.body = body
        self.content_type = content_type


class AuthVerifier:
    def __init__(self, client: httpx.AsyncClient, users_service_url: str) -> None:
        self.client = client
        self.verify_url = f"{users_service_url.rstrip('/')}/verify"

    async def verify(self, request: Request) -> Identity:
        headers: dict[str, str] = {}
        for name in ("cookie", "authorization", "user-agent"):
            value = request.headers.get(name)
            if value:
                headers[name] = value
        # Empty when nothing parseable reached us: better no header at all than a
        # header users-service would have to distrust anyway.
        observed_ip = client_ip(request)
        if observed_ip:
            headers["x-real-ip"] = observed_ip
        headers["x-original-uri"] = request.url.path

        try:
            response = await self.client.get(self.verify_url, headers=headers)
        except httpx.HTTPError as exc:
            raise AuthenticationFailed(
                503,
                b'{"detail":"\\u0421\\u0435\\u0440\\u0432\\u0438\\u0441 \\u0430\\u0432\\u0442\\u043e\\u0440\\u0438\\u0437\\u0430\\u0446\\u0438\\u0438 \\u043d\\u0435\\u0434\\u043e\\u0441\\u0442\\u0443\\u043f\\u0435\\u043d"}',
                "application/json",
            ) from exc
        if response.status_code >= 400:
            raise AuthenticationFailed(
                response.status_code,
                response.content,
                response.headers.get("content-type"),
            )
        identity = Identity(
            user_id=response.headers.get("x-user-id", ""),
            username=response.headers.get("x-user-name", ""),
            roles=response.headers.get("x-user-roles", ""),
            highest_role=response.headers.get("x-user-highest-role", ""),
            permissions=response.headers.get("x-user-permissions", ""),
        )
        if not identity.user_id:
            raise AuthenticationFailed(
                502,
                b'{"detail":"Invalid identity response from authorization service"}',
                "application/json",
            )
        return identity


def _parse_ip(raw: str) -> str:
    """A normalized address, or "" when the value is not an address at all.

    Header values are text from another host, so anything can arrive here. An
    unparsed one used to travel on as X-Real-IP and end up in the session list
    that users read as "where I signed in from".
    """
    value = raw.strip()
    if not value:
        return ""
    if value.startswith("[") and "]" in value:
        value = value[1 : value.index("]")]
    elif value.count(":") == 1 and value.count(".") == 3:
        value = value.split(":", 1)[0]
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        return ""
    mapped = getattr(parsed, "ipv4_mapped", None)
    return str(mapped or parsed)


def client_ip(request: Request) -> str:
    """The address the edge observed, not the one the caller claimed.

    api-gateway is not externally published by Compose: frontend edge reaches
    it over the private network, while the direct dev port is bound to loopback.
    So X-Real-IP comes from that edge and is authoritative. X-Forwarded-For is a
    chain whose right end is written by the nearest hop and whose left end is
    whatever the client sent, so it is read from the right.
    """
    real_ip = _parse_ip(request.headers.get("x-real-ip", ""))
    if real_ip:
        return real_ip
    forwarded = request.headers.get("x-forwarded-for", "")
    for hop in reversed(forwarded.split(",")):
        candidate = _parse_ip(hop)
        if candidate:
            return candidate
    return _parse_ip(request.client.host if request.client else "")


def anonymous_principal(request: Request) -> str:
    credentials = request.headers.get("cookie") or request.headers.get("authorization")
    if credentials:
        digest = hashlib.sha256(credentials.encode("utf-8")).hexdigest()[:24]
        return f"session:{digest}"
    return f"ip:{client_ip(request) or 'unknown'}"
