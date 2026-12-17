"""Соседи в памяти: users-service, files-service и sender-service."""

from __future__ import annotations

from typing import Any

from src.services.files_client import FilesServiceError


class FakeUsersClient:
    def __init__(self, names: dict[int, str]) -> None:
        self.names = names

    async def close(self) -> None:
        return None

    async def get_authorization_context(self, profile_id: int) -> dict[str, Any]:
        return {
            "profile_id": profile_id,
            "found": profile_id in self.names,
            "full_name": self.names.get(profile_id, ""),
        }


class _Stream:
    def __init__(self, content: bytes, content_type: str) -> None:
        self.content = content
        self.headers = {"content-length": str(len(content)), "content-type": content_type}
        self.closed = False

    async def aiter_bytes(self):
        yield self.content

    async def aclose(self) -> None:
        self.closed = True


class FakeFilesClient:
    """Хранилище в памяти. `fail_after` — сколько файлов принять до отказа."""

    def __init__(self) -> None:
        self.files: dict[int, dict[str, Any]] = {}
        self.contents: dict[int, bytes] = {}
        self.deleted: list[int] = []
        self.fail_after: int | None = None
        self._next_id = 1

    async def close(self) -> None:
        return None

    async def upload(
        self,
        *,
        folder: str,
        filename: str,
        content: bytes,
        content_type: str,
        owner_profile_id: int | None,
        category: str = "request",
    ) -> dict[str, Any]:
        if self.fail_after is not None and len(self.files) >= self.fail_after:
            raise FilesServiceError("хранилище не ответило")
        file_id = self._next_id
        self._next_id += 1
        record = {
            "id": file_id,
            "category": category,
            "folder": folder,
            "original_filename": filename,
            "content_type": content_type,
            "size_bytes": len(content),
            "owner_profile_id": owner_profile_id,
        }
        self.files[file_id] = record
        self.contents[file_id] = content
        return record

    async def open_content(self, file_id: int) -> _Stream:
        if file_id not in self.contents:
            raise FilesServiceError("нет такого файла")
        return _Stream(self.contents[file_id], self.files[file_id]["content_type"])

    async def delete(self, file_id: int) -> None:
        self.deleted.append(file_id)
        self.files.pop(file_id, None)
        self.contents.pop(file_id, None)


class FakeSenderClient:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.delivered = True

    async def close(self) -> None:
        return None

    async def notify(self, profile_id: int, text: str) -> bool:
        self.messages.append({"profile_id": profile_id, "text": text})
        return self.delivered


class FakeProactiveClient:
    """Баллы и каталог в памяти — та же логика резерва, что в proactive-students."""

    def __init__(self) -> None:
        self.balances: dict[int, int] = {}
        self.prizes: dict[int, dict[str, Any]] = {
            1: {"title": "Пауэрбанк", "price": 30},
            2: {"title": "Ручка", "price": 5},
        }
        self.reservations: dict[int, dict[str, Any]] = {}
        self.calls: list[tuple[int, str]] = []
        self.down = False

    async def close(self) -> None:
        return None

    def available(self, profile_id: int) -> int:
        spent = sum(
            item["points"]
            for item in self.reservations.values()
            if item["profile_id"] == profile_id and item["state"] != "released"
        )
        return self.balances.get(profile_id, 0) - spent

    async def reserve(
        self, *, request_id: int, profile_id: int, prize_id: int, quantity: int, state: str
    ) -> dict[str, Any]:
        from src.services.proactive_client import ProactiveServiceError, ReservationRefused

        if self.down:
            raise ProactiveServiceError("нет связи")
        self.calls.append((request_id, state))
        row = self.reservations.get(request_id)
        if row is None:
            if state == "released":
                return {"state": "released", "available": self.available(profile_id)}
            prize = self.prizes.get(prize_id)
            if prize is None:
                raise ReservationRefused("Этого приза нет в каталоге")
            points = prize["price"] * quantity
            if self.available(profile_id) < points:
                raise ReservationRefused(
                    f"Недостаточно баллов: нужно {points}, доступно {self.available(profile_id)}"
                )
            row = {
                "profile_id": profile_id,
                "prize_id": prize_id,
                "prize_title": prize["title"],
                "quantity": quantity,
                "points": points,
                "state": "held",
            }
            self.reservations[request_id] = row
        elif row["state"] == "released" and state != "released":
            if self.available(profile_id) < row["points"]:
                raise ReservationRefused("Недостаточно баллов")
        row["state"] = state
        return {**row, "request_id": request_id, "available": self.available(profile_id)}
