
from __future__ import annotations

import asyncio
import time


class RateLimiter:

    def __init__(self, rate_per_second: float) -> None:
        self.rate = max(float(rate_per_second), 0.0)
        self._tokens = self.rate
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        if self.rate <= 0:
            return
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(
                    self.rate, self._tokens + (now - self._updated) * self.rate
                )
                self._updated = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return

                await asyncio.sleep((1 - self._tokens) / self.rate)
