from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen


@dataclass(slots=True)
class FetchResponse:
    url: str
    status_code: int
    raw_text: str
    raw_json: Any
    checksum: str


class MireaClientError(RuntimeError):
    pass


class MireaClient:
    def __init__(
        self,
        *,
        timeout_seconds: int = 20,
        retry_count: int = 3,
        opener: Callable[[Request, int], Any] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.retry_count = retry_count
        self._opener = opener or urlopen
        self._sleeper = sleeper or time.sleep

    def fetch(self, url: str) -> FetchResponse:
        response = self._fetch_bytes(url)
        raw_json = json.loads(response.raw_text)
        return FetchResponse(
            url=url,
            status_code=response.status_code,
            raw_text=response.raw_text,
            raw_json=raw_json,
            checksum=response.checksum,
        )

    def fetch_text(self, url: str) -> FetchResponse:
        return self._fetch_bytes(url)

    def _fetch_bytes(self, url: str) -> FetchResponse:
        last_error: Exception | None = None
        for attempt in range(self.retry_count + 1):
            try:
                request = Request(url, headers={"User-Agent": "priem-iptip/0.1"})
                response = self._opener(request, timeout=self.timeout_seconds)
                raw_bytes = response.read()
                raw_text = raw_bytes.decode("utf-8")
                checksum = hashlib.sha256(raw_bytes).hexdigest()
                status_code = getattr(response, "status", 200) or 200
                return FetchResponse(
                    url=url,
                    status_code=status_code,
                    raw_text=raw_text,
                    raw_json=raw_text,
                    checksum=checksum,
                )
            except (URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                last_error = exc
                if attempt >= self.retry_count:
                    break
                self._sleeper(0.2 * (2**attempt))
        raise MireaClientError(f"failed to fetch {url}: {last_error}") from last_error
