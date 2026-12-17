"""Как собирается сессия к Bot API.

`api.telegram.org` резолвится в A и AAAA, и в некоторых сетях TCP одного из семейств
молча дропается — попытка по нему висит до таймаута. Поэтому семейство должно
фиксироваться настройкой, а не угадываться.
"""

import socket

from src.channels.telegram.client import _build_session
from src.config import Settings


def _settings(**overrides) -> Settings:
    base = {"TELEGRAM_BOT_TOKEN": "1:AA", "INTERNAL_SERVICE_TOKEN": ""}
    base.update(overrides)
    return Settings(**base)


def test_family_is_unset_by_default():
    session = _build_session(_settings())
    assert "family" not in session._connector_init


def test_family_can_be_pinned_to_ipv6():
    session = _build_session(_settings(TELEGRAM_API_IP_FAMILY="ipv6"))
    assert session._connector_init["family"] == socket.AF_INET6


def test_family_can_be_pinned_to_ipv4():
    session = _build_session(_settings(TELEGRAM_API_IP_FAMILY="IPv4"))
    assert session._connector_init["family"] == socket.AF_INET


def test_unknown_family_falls_back_to_auto():
    session = _build_session(_settings(TELEGRAM_API_IP_FAMILY="whatever"))
    assert "family" not in session._connector_init


def test_alternative_api_host_is_honoured():
    session = _build_session(_settings(TELEGRAM_API_BASE="https://tg.example.ru/"))
    assert session.api.base.startswith("https://tg.example.ru")
