from __future__ import annotations

from urllib.parse import urlsplit

_SOCIAL_HOSTS: dict[str, frozenset[str]] = {
    "telegram": frozenset({"t.me", "telegram.me"}),
    "vk": frozenset({"vk.com", "www.vk.com", "m.vk.com"}),
}


def normalize_contact_value(contact_type: str, value: str) -> str:
    """Нормализует контакт и запрещает небезопасные ссылки соцсетей."""
    value = value.strip()
    if not value:
        raise ValueError("contact value must not be empty")
    allowed_hosts = _SOCIAL_HOSTS.get(contact_type)
    if allowed_hosts is None:
        return value

    parsed = urlsplit(value)
    if (
        parsed.scheme.lower() != "https"
        or parsed.hostname is None
        or parsed.hostname.lower() not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or not parsed.path.strip("/")
    ):
        raise ValueError(
            f"{contact_type} contact must be a profile link on an approved HTTPS domain"
        )
    return value
