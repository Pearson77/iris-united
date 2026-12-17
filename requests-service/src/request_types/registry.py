"""Перечень видов заявок, доступных для подачи."""

from __future__ import annotations

from src.request_types.appeal import APPEAL
from src.request_types.base import RequestType
from src.request_types.news import NEWS
from src.request_types.prize_exchange import PRIZE_EXCHANGE

REQUEST_TYPES: dict[str, RequestType] = {item.code: item for item in (NEWS, PRIZE_EXCHANGE, APPEAL)}


def get_type(code: str) -> RequestType | None:
    return REQUEST_TYPES.get((code or "").strip())


def type_title(code: str) -> str:
    item = REQUEST_TYPES.get(code)
    return item.title if item is not None else code


def manage_permission_codes() -> frozenset[str]:
    """Права, дающие рассматривать хотя бы один вид заявок (сверх общего)."""
    codes: set[str] = set()
    for item in REQUEST_TYPES.values():
        codes |= item.manage_permissions
    return frozenset(codes)
