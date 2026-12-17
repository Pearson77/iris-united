from types import SimpleNamespace

import pytest

from src.channels.telegram.client import TelegramClient


class TelegramProfileBotStub:
    def __init__(self):
        self.name = "ИРИС"
        self.description = "Описание"
        self.short_description = "Короткое описание"
        self.calls = []
        self.session = SimpleNamespace(close=self.close)

    async def close(self):
        return None

    async def get_me(self):
        return SimpleNamespace(id=10, username="iris_bot", full_name=self.name)

    async def get_my_name(self):
        return SimpleNamespace(name=self.name)

    async def get_my_description(self):
        return SimpleNamespace(description=self.description)

    async def get_my_short_description(self):
        return SimpleNamespace(short_description=self.short_description)

    async def get_user_profile_photos(self, _user_id, *, limit):
        assert limit == 1
        photo = SimpleNamespace(file_id="photo-1", file_unique_id="photo-v1")
        return SimpleNamespace(photos=[[photo]])

    async def set_my_name(self, *, name):
        self.calls.append(("name", name))
        self.name = name

    async def set_my_description(self, *, description):
        self.calls.append(("description", description))
        self.description = description

    async def set_my_short_description(self, *, short_description):
        self.calls.append(("short_description", short_description))
        self.short_description = short_description

    async def set_my_profile_photo(self, *, photo):
        self.calls.append(("photo", photo))

    async def remove_my_profile_photo(self):
        self.calls.append(("remove_photo", None))


@pytest.mark.asyncio
async def test_telegram_profile_is_read_and_only_changed_fields_are_written():
    bot = TelegramProfileBotStub()
    client = TelegramClient(bot)

    original = await client.get_my_profile()
    assert original == {
        "user_id": 10,
        "username": "iris_bot",
        "name": "ИРИС",
        "description": "Описание",
        "avatar_url": "",
        "avatar_version": "photo-v1",
    }

    changed = await client.set_my_profile(name="ИРИС", description="Новое описание")
    assert bot.calls == [
        ("description", "Новое описание"),
        ("short_description", "Новое описание"),
    ]
    assert changed["description"] == "Новое описание"


@pytest.mark.asyncio
async def test_telegram_profile_description_updates_full_and_profile_texts():
    bot = TelegramProfileBotStub()
    client = TelegramClient(bot)
    description = "Д" * 150

    changed = await client.set_my_profile(name="ИРИС", description=description)

    assert ("description", description) in bot.calls
    assert ("short_description", "Д" * 120) in bot.calls
    assert changed["description"] == description


@pytest.mark.asyncio
async def test_telegram_profile_photo_uses_the_bot_profile_api():
    bot = TelegramProfileBotStub()
    client = TelegramClient(bot)

    await client.set_my_profile_photo(
        b"png", filename="avatar.png", content_type="image/png"
    )
    assert bot.calls[0][0] == "photo"
    assert bot.calls[0][1].photo.filename == "avatar.png"

    await client.remove_my_profile_photo()
    assert bot.calls[-1] == ("remove_photo", None)
