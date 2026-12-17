from __future__ import annotations

import asyncio
import logging
import os
import socket
import ssl
import sys

import certifi

logger = logging.getLogger(__name__)

_UPSTREAM_HOST = "api.telegram.org"
_UPSTREAM_PORT = 443
_HEADER_LIMIT = 16 * 1024
# Общий бюджет на установку upstream-соединения и длина одной попытки. SYN до
# Telegram теряется молча, и одна длинная попытка тратит весь бюджет на один
# потерянный пакет; короткие попытки внутри того же бюджета дают несколько шансов.
_CONNECT_TIMEOUT_SECONDS = 10
_CONNECT_ATTEMPT_SECONDS = 3
_RETRY_PAUSE_SECONDS = 0.2
# Ответ на CONNECT ждём дольше, чем прокси тратит на upstream, иначе проверка
# отваливается по своему таймауту раньше, чем прокси успеет ответить 502.
_TUNNEL_REPLY_TIMEOUT_SECONDS = _CONNECT_TIMEOUT_SECONDS + 5

_IP_FAMILIES = {
    "auto": socket.AF_UNSPEC,
    "ipv4": socket.AF_INET,
    "ipv6": socket.AF_INET6,
}


def _upstream_family() -> socket.AddressFamily:
    value = os.getenv("TELEGRAM_EGRESS_IP_FAMILY", "ipv4").strip().lower()
    try:
        return _IP_FAMILIES[value]
    except KeyError as exc:
        raise ValueError(
            "TELEGRAM_EGRESS_IP_FAMILY must be auto, ipv4 or ipv6"
        ) from exc


async def _upstream_addresses() -> list[str]:
    """Адреса upstream: явный список из окружения или выдача DNS.

    Если DNS отдаёт единственный адрес и он заблокирован, перебирать нечего —
    `TELEGRAM_EGRESS_UPSTREAM_ADDRS` позволяет закрепить те адреса Telegram,
    которые с этого хоста реально отвечают. TLS терминирует клиент, поэтому
    подмена адреса не ломает проверку сертификата `api.telegram.org`.
    """
    pinned = [
        address.strip()
        for address in os.getenv("TELEGRAM_EGRESS_UPSTREAM_ADDRS", "").split(",")
        if address.strip()
    ]
    if pinned:
        return pinned
    infos = await asyncio.get_running_loop().getaddrinfo(
        _UPSTREAM_HOST,
        _UPSTREAM_PORT,
        family=_upstream_family(),
        type=socket.SOCK_STREAM,
    )
    return list(dict.fromkeys(info[4][0] for info in infos))


async def _open_upstream():
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _CONNECT_TIMEOUT_SECONDS
    try:
        addresses = await _upstream_addresses()
    except OSError as exc:
        raise TimeoutError(f"cannot resolve {_UPSTREAM_HOST}: {exc}") from exc
    if not addresses:
        raise TimeoutError(f"no addresses for {_UPSTREAM_HOST}")

    attempts = 0
    while loop.time() < deadline:
        for address in addresses:
            if (left := deadline - loop.time()) <= 0:
                break
            attempts += 1
            started = loop.time()
            try:
                return await asyncio.wait_for(
                    asyncio.open_connection(address, _UPSTREAM_PORT),
                    timeout=min(_CONNECT_ATTEMPT_SECONDS, left),
                )
            except (OSError, asyncio.TimeoutError):
                # Мгновенный отказ (нет маршрута, RST) иначе крутил бы цикл
                # вхолостую весь бюджет.
                if loop.time() - started < _RETRY_PAUSE_SECONDS:
                    await asyncio.sleep(_RETRY_PAUSE_SECONDS)
    raise TimeoutError(
        f"no route to {_UPSTREAM_HOST}:{_UPSTREAM_PORT} in "
        f"{_CONNECT_TIMEOUT_SECONDS}s; {attempts} attempts to "
        f"{', '.join(addresses)}"
    )


def _parse_connect_target(request_line: bytes) -> tuple[str, int]:
    try:
        method, authority, version = request_line.decode("ascii").split()
        host, raw_port = authority.rsplit(":", 1)
        port = int(raw_port)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("malformed proxy request") from exc

    if method.upper() != "CONNECT" or not version.startswith("HTTP/"):
        raise ValueError("only HTTP CONNECT is supported")
    if host.lower() != _UPSTREAM_HOST or port != _UPSTREAM_PORT:
        raise PermissionError("only api.telegram.org:443 is allowed")
    return _UPSTREAM_HOST, _UPSTREAM_PORT


async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while chunk := await reader.read(64 * 1024):
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass


async def _tunnel(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    tasks = {
        asyncio.create_task(_relay(client_reader, upstream_writer)),
        asyncio.create_task(_relay(upstream_reader, client_writer)),
    }
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*done, *pending, return_exceptions=True)


async def _handle_client(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    try:
        header = await asyncio.wait_for(
            client_reader.readuntil(b"\r\n\r\n"), timeout=10
        )
        if len(header) > _HEADER_LIMIT:
            raise ValueError("proxy request headers are too large")
        _parse_connect_target(header.split(b"\r\n", 1)[0])
        upstream_reader, upstream_writer = await _open_upstream()
        client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await client_writer.drain()
        await _tunnel(
            client_reader,
            client_writer,
            upstream_reader,
            upstream_writer,
        )
    except asyncio.IncompleteReadError:
        return
    except PermissionError as exc:
        client_writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
        await client_writer.drain()
        logger.warning("Rejected CONNECT request: %s", exc)
    except (OSError, ValueError, asyncio.TimeoutError) as exc:
        client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        await client_writer.drain()
        logger.warning(
            "Telegram egress tunnel failed: %s: %s", type(exc).__name__, exc
        )
    finally:
        if upstream_writer is not None:
            upstream_writer.close()
            try:
                await upstream_writer.wait_closed()
            except ConnectionError:
                pass
        client_writer.close()
        try:
            await client_writer.wait_closed()
        except ConnectionError:
            pass


async def serve() -> None:
    bind_host = os.environ["TELEGRAM_EGRESS_BIND_HOST"]
    bind_port = int(os.getenv("TELEGRAM_EGRESS_BIND_PORT", "3129"))
    server = await asyncio.start_server(
        _handle_client,
        bind_host,
        bind_port,
        limit=_HEADER_LIMIT,
    )
    logger.info(
        "Telegram host-network proxy listens on %s:%s", bind_host, bind_port
    )
    async with server:
        await server.serve_forever()


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except ConnectionError:
        pass


async def check_upstream() -> None:
    """Проверяет туннель целиком: слушающий сокет прокси и выход в Bot API.

    Проверка только upstream оставляла прокси «здоровым» с нерабочим bind: сосед
    по compose стартовал, а первый же CONNECT висел до таймаута.
    """
    bind_host = os.environ["TELEGRAM_EGRESS_BIND_HOST"]
    bind_port = int(os.getenv("TELEGRAM_EGRESS_BIND_PORT", "3129"))
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(bind_host, bind_port),
        timeout=_CONNECT_TIMEOUT_SECONDS,
    )
    try:
        request = (
            f"CONNECT {_UPSTREAM_HOST}:{_UPSTREAM_PORT} HTTP/1.1\r\n"
            f"Host: {_UPSTREAM_HOST}:{_UPSTREAM_PORT}\r\n\r\n"
        )
        writer.write(request.encode("ascii"))
        await writer.drain()
        header = await asyncio.wait_for(
            reader.readuntil(b"\r\n\r\n"), timeout=_CONNECT_TIMEOUT_SECONDS
        )
        status = header.split(b"\r\n", 1)[0].decode("ascii", "replace")
        if " 200 " not in status:
            raise RuntimeError(f"proxy rejected CONNECT: {status}")
        # TCP до Bot API поднимается и там, где TLS режет DPI, поэтому
        # здоровым прокси считается только после рукопожатия внутри туннеля.
        await asyncio.wait_for(
            writer.start_tls(
                ssl.create_default_context(cafile=certifi.where()),
                server_hostname=_UPSTREAM_HOST,
            ),
            timeout=_CONNECT_TIMEOUT_SECONDS,
        )
    finally:
        await _close(writer)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    asyncio.run(check_upstream() if "--check" in sys.argv[1:] else serve())
