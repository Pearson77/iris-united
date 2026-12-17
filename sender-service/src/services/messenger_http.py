"""Retry only failures before the bot service could receive the request."""
import asyncio

import httpx


SEND_TIMEOUT = httpx.Timeout(connect=10, read=300, write=60, pool=10)


async def post_message(client, url, **kwargs):
    for attempt in range(4):
        try:
            return await client.post(url, timeout=SEND_TIMEOUT, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            if attempt == 3:
                raise
            await asyncio.sleep(2 ** attempt)
