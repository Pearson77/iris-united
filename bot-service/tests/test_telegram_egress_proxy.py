import asyncio
import socket

import pytest

from src.channels.telegram import egress_proxy
from src.channels.telegram.egress_proxy import (
    _open_upstream,
    _parse_connect_target,
    _upstream_family,
)


def test_accepts_only_telegram_https_connect():
    assert _parse_connect_target(
        b"CONNECT api.telegram.org:443 HTTP/1.1"
    ) == ("api.telegram.org", 443)


@pytest.mark.parametrize(
    "request_line",
    [
        b"GET api.telegram.org:443 HTTP/1.1",
        b"CONNECT example.com:443 HTTP/1.1",
        b"CONNECT api.telegram.org:80 HTTP/1.1",
    ],
)
def test_rejects_non_telegram_tunnels(request_line):
    with pytest.raises((PermissionError, ValueError)):
        _parse_connect_target(request_line)


def test_rejects_malformed_request_line():
    with pytest.raises(ValueError, match="malformed"):
        _parse_connect_target(b"CONNECT")


def test_upstream_uses_ipv4_by_default(monkeypatch):
    monkeypatch.delenv("TELEGRAM_EGRESS_IP_FAMILY", raising=False)
    assert _upstream_family() == socket.AF_INET


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("auto", socket.AF_UNSPEC),
        ("ipv4", socket.AF_INET),
        ("ipv6", socket.AF_INET6),
    ],
)
def test_upstream_family_is_configurable(monkeypatch, value, expected):
    monkeypatch.setenv("TELEGRAM_EGRESS_IP_FAMILY", value)
    assert _upstream_family() == expected


def test_rejects_unknown_upstream_family(monkeypatch):
    monkeypatch.setenv("TELEGRAM_EGRESS_IP_FAMILY", "whatever")
    with pytest.raises(ValueError, match="auto, ipv4 or ipv6"):
        _upstream_family()


@pytest.mark.asyncio
async def test_upstream_addresses_come_from_dns(monkeypatch):
    async def getaddrinfo(host, port, **kwargs):
        assert kwargs["family"] == socket.AF_INET
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("149.154.166.110", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("149.154.166.110", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("149.154.167.220", 443)),
        ]

    monkeypatch.delenv("TELEGRAM_EGRESS_IP_FAMILY", raising=False)
    monkeypatch.delenv("TELEGRAM_EGRESS_UPSTREAM_ADDRS", raising=False)
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)

    assert await egress_proxy._upstream_addresses() == [
        "149.154.166.110",
        "149.154.167.220",
    ]


@pytest.mark.asyncio
async def test_pinned_addresses_win_over_dns(monkeypatch):
    async def getaddrinfo(host, port, **kwargs):
        raise AssertionError("DNS must not be queried when addresses are pinned")

    monkeypatch.setenv(
        "TELEGRAM_EGRESS_UPSTREAM_ADDRS", " 149.154.167.220, 91.108.56.130 "
    )
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)

    assert await egress_proxy._upstream_addresses() == [
        "149.154.167.220",
        "91.108.56.130",
    ]


@pytest.mark.asyncio
async def test_upstream_retries_every_address_within_the_budget(monkeypatch):
    tried: list[str] = []

    async def open_connection(host, port, **kwargs):
        tried.append(host)
        if len(tried) < 4:
            raise asyncio.TimeoutError
        return object(), object()

    monkeypatch.setenv("TELEGRAM_EGRESS_UPSTREAM_ADDRS", "10.0.0.1,10.0.0.2")
    monkeypatch.setattr(egress_proxy.asyncio, "open_connection", open_connection)

    await _open_upstream()

    # Бюджет расходуется короткими попытками, а не одной длинной: адреса
    # перебираются по кругу, пока он не исчерпан.
    assert tried == ["10.0.0.1", "10.0.0.2", "10.0.0.1", "10.0.0.2"]


@pytest.mark.asyncio
async def test_upstream_timeout_names_the_addresses_it_tried(monkeypatch):
    async def open_connection(host, port, **kwargs):
        raise asyncio.TimeoutError

    monkeypatch.setenv("TELEGRAM_EGRESS_UPSTREAM_ADDRS", "149.154.166.110")
    monkeypatch.setattr(egress_proxy.asyncio, "open_connection", open_connection)
    monkeypatch.setattr(egress_proxy, "_CONNECT_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(egress_proxy, "_CONNECT_ATTEMPT_SECONDS", 0.01)

    with pytest.raises(TimeoutError, match="attempts to 149.154.166.110"):
        await _open_upstream()


async def _serve_once(reply: bytes) -> tuple[str, int, list[bytes]]:
    """Поднимает однократный слушатель, отвечающий готовым ответом на CONNECT."""
    seen: list[bytes] = []

    async def handle(reader, writer):
        seen.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(reply)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], seen


@pytest.mark.asyncio
async def test_check_fails_when_proxy_socket_is_absent(monkeypatch):
    monkeypatch.setenv("TELEGRAM_EGRESS_BIND_HOST", "127.0.0.1")
    # Порт занят только для того, чтобы его освободить: так адрес гарантированно
    # свободен и подключение упирается в отказ, а не в чужой сервис.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]
    monkeypatch.setenv("TELEGRAM_EGRESS_BIND_PORT", str(free_port))

    with pytest.raises(OSError):
        await egress_proxy.check_upstream()


@pytest.mark.asyncio
async def test_check_reports_rejected_tunnel(monkeypatch):
    server, port, seen = await _serve_once(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
    monkeypatch.setenv("TELEGRAM_EGRESS_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("TELEGRAM_EGRESS_BIND_PORT", str(port))

    async with server:
        with pytest.raises(RuntimeError, match="502"):
            await egress_proxy.check_upstream()

    assert seen[0].startswith(b"CONNECT api.telegram.org:443 HTTP/1.1")
