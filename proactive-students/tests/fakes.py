"""Соседи в памяти: users-service, files-service и sender-service."""

from __future__ import annotations

from typing import Any
from copy import deepcopy

from src.services.files_client import FilesServiceError


class FakeUsersClient:
    def __init__(self, people: dict[int, dict[str, Any]]) -> None:
        self.people = deepcopy(people)
        # Права и роли из снимка авторизации users-service; conftest заполняет
        # их из заголовков каждого запроса, как если бы users-service
        # подтверждал выданное шлюзом.
        self.granted: dict[int, list[str]] = {}
        self.roles: dict[int, list[str]] = {}

    async def close(self) -> None:
        return None

    async def get_authorization_context(self, profile_id: int) -> dict[str, Any]:
        person = self.people.get(profile_id, {})
        return {
            "profile_id": profile_id,
            "found": profile_id in self.people,
            "full_name": person.get("full_name", ""),
            "is_active": person.get("is_active", True),
            "permissions": list(self.granted.get(profile_id, [])),
            "role_codes": list(self.roles.get(profile_id, [])),
            "subdivision_ids": person.get("subdivision_ids", []),
            "proactive_view_subdivision_ids": person.get("subdivision_ids", []),
        }

    async def scope_info(
        self, profile_ids: list[int], *, strict: bool = False
    ) -> dict[int, dict[str, Any]]:
        return {
            pid: {
                "profile_id": pid,
                "study_group_id": None,
                "study_group_title": "",
                # Как в users-service: студент — тот, у кого есть группа.
                "kind": "student" if self.people[pid].get("study_group_id") else "employee",
                **self.people[pid],
            }
            for pid in profile_ids
            if pid in self.people
        }

    async def find_people(self, full_name: str, group_title: str = "") -> dict[str, Any]:
        found = [
            {"profile_id": pid, "study_group_id": None, "study_group_title": "", **person}
            for pid, person in self.people.items()
            if full_name.lower() in person["full_name"].lower()
        ]
        if len(found) == 1:
            return {"match_status": "matched", **found[0], "candidates": []}
        return {
            "match_status": "ambiguous" if found else "not_found",
            "profile_id": None,
            "candidates": found,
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
        category: str = "proactive",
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
