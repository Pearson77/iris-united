"""Личные уведомления по id профиля — точка для других сервисов (заявки и т. п.)."""

from __future__ import annotations

import pytest

from src.api.routers.internal import router as internal_router
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry
from src.services.personal_notifier import notify_profile
from tests.test_admin_help import FakeClient, FakeUsersClient


def _person(profile_id=7, max_user_id=None, telegram_user_id=None):
    return {
        "profile_id": profile_id,
        "max_user_id": max_user_id,
        "telegram_user_id": telegram_user_id,
    }


@pytest.mark.asyncio
async def test_resolves_the_person_in_system_context():
    users = FakeUsersClient([_person(max_user_id=100)])
    max_client = FakeClient("max")
    channel = await notify_profile(
        users, ChannelRegistry.build(max_client, None), 7, "Заявка № 1 создана"
    )
    assert channel == CHANNEL_MAX
    assert users.requests == [
        {"items": [{"type": "person", "ids": [7]}], "system_context": True}
    ]
    assert max_client.messages == [
        {"target": {"user_id": 100}, "text": "Заявка № 1 создана"}
    ]


@pytest.mark.asyncio
async def test_only_one_messenger_gets_the_message():
    telegram = FakeClient("telegram")
    max_client = FakeClient("max")
    channel = await notify_profile(
        FakeUsersClient([_person(max_user_id=100, telegram_user_id=200)]),
        ChannelRegistry.build(max_client, telegram),
        7,
        "текст",
    )
    assert channel == CHANNEL_MAX
    assert telegram.messages == []


@pytest.mark.asyncio
async def test_falls_back_to_telegram_when_max_fails():
    telegram = FakeClient("telegram")
    channel = await notify_profile(
        FakeUsersClient([_person(max_user_id=100, telegram_user_id=200)]),
        ChannelRegistry.build(FakeClient("max", failing=True), telegram),
        7,
        "текст",
    )
    assert channel == CHANNEL_TELEGRAM
    assert telegram.messages[0]["target"] == {"user_id": 200}


@pytest.mark.asyncio
async def test_unbound_person_and_silent_users_service_are_not_errors():
    channels = ChannelRegistry.build(FakeClient("max"), None)
    assert await notify_profile(FakeUsersClient([_person()]), channels, 7, "t") is None
    assert await notify_profile(FakeUsersClient([]), channels, 7, "t") is None
    assert (
        await notify_profile(FakeUsersClient(failing=True), channels, 7, "t") is None
    )


def test_endpoint_lives_under_the_internal_prefix():
    # api-gateway закрывает `/internal/*` структурно — маршрут обязан быть там.
    paths = {getattr(route, "path", "") for route in internal_router.routes}
    assert "/internal/notifications/personal" in paths
