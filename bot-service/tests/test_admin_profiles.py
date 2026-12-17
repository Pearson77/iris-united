from __future__ import annotations

from fastapi.testclient import TestClient

from src.main import app


VIEWER = {"X-User-Permissions": "bots.view.global", "X-User-Id": "7"}
MANAGER = {"X-User-Permissions": "bots.manage.global", "X-User-Id": "7"}


class ProfileClientStub:
    def __init__(self, *, channel: str) -> None:
        self.channel = channel
        self.profile = {
            "user_id": 1,
            "username": f"iris_{channel}",
            "first_name": f"ИРИС {channel}",
            "name": f"ИРИС {channel}",
            "description": "Описание",
            "avatar_url": "https://cdn.example/avatar.jpg" if channel == "max" else "",
            "avatar_version": "photo-v1" if channel == "telegram" else "",
        }
        self.avatar = b"jpeg-bytes"

    async def get_me(self):
        return dict(self.profile)

    async def get_my_profile(self):
        return dict(self.profile)

    async def set_my_profile(self, *, name: str, description: str):
        self.profile.update(first_name=name, name=name, description=description)
        return dict(self.profile)

    async def set_my_profile_photo(self, content: bytes, **_kwargs):
        self.avatar = content
        self.profile["avatar_url"] = "https://cdn.example/new.jpg"
        self.profile["avatar_version"] = "photo-v2"
        return dict(self.profile)

    async def remove_my_profile_photo(self):
        self.profile["avatar_url"] = ""
        self.profile["avatar_version"] = ""
        return dict(self.profile)

    async def download_my_profile_photo(self):
        return self.avatar

    async def close(self):
        return None


def test_profile_api_has_the_same_contract_for_both_channels():
    with TestClient(app) as client:
        app.state.max_client = ProfileClientStub(channel="max")
        app.state.telegram_client = ProfileClientStub(channel="telegram")

        max_profile = client.get("/api/bot/profiles/max", headers=VIEWER).json()
        telegram_profile = client.get(
            "/api/bot/profiles/telegram", headers=VIEWER
        ).json()

        assert set(max_profile) == set(telegram_profile) == {
            "channel",
            "account",
            "name",
            "description",
            "avatar_url",
        }
        assert max_profile["avatar_url"] == "https://cdn.example/avatar.jpg"
        assert telegram_profile["avatar_url"].startswith(
            "/api/bot/profiles/telegram/avatar?v="
        )


def test_manager_can_update_profile_and_avatar():
    with TestClient(app) as client:
        app.state.max_client = ProfileClientStub(channel="max")
        app.state.telegram_client = ProfileClientStub(channel="telegram")

        updated = client.put(
            "/api/bot/profiles/telegram",
            headers=MANAGER,
            json={"name": "Новое имя", "description": "Новое описание"},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "Новое имя"

        uploaded = client.post(
            "/api/bot/profiles/telegram/avatar",
            headers=MANAGER,
            files={"file": ("avatar.png", b"png-bytes", "image/png")},
        )
        assert uploaded.status_code == 200
        assert "photo-v2" in uploaded.json()["avatar_url"]

        avatar = client.get(
            "/api/bot/profiles/telegram/avatar", headers=VIEWER
        )
        assert avatar.status_code == 200
        assert avatar.content == b"png-bytes"

        removed = client.delete(
            "/api/bot/profiles/telegram/avatar", headers=MANAGER
        )
        assert removed.status_code == 200
        assert removed.json()["avatar_url"] == ""


def test_viewer_cannot_change_profile_and_upload_is_validated():
    with TestClient(app) as client:
        app.state.max_client = ProfileClientStub(channel="max")

        assert (
            client.put(
                "/api/bot/profiles/max",
                headers=VIEWER,
                json={"name": "Имя", "description": "Описание"},
            ).status_code
            == 403
        )
        invalid = client.post(
            "/api/bot/profiles/max/avatar",
            headers=MANAGER,
            files={"file": ("avatar.gif", b"gif", "image/gif")},
        )
        assert invalid.status_code == 415
