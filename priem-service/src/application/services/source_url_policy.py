from __future__ import annotations

from urllib.parse import urlparse

_ALLOWED_SOURCE_HOSTS = {"priem.mirea.ru", "example.test"}
_ALLOWED_SOURCE_SCHEMES = {"https"}


def validate_source_url(source_url: str) -> str:
    parsed = urlparse(source_url)
    if parsed.scheme not in _ALLOWED_SOURCE_SCHEMES:
        raise ValueError("source_url must use https")
    if parsed.hostname not in _ALLOWED_SOURCE_HOSTS:
        raise ValueError("source_url host is not allowed")
    return source_url
