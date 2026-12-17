"""Заглушки соседних сервисов.

Тесты events-service проверяют его собственные решения, а не доступность
users-service и NextCloud. Заглушки повторяют контракт внутренних API и умеют
ломаться по требованию — падение облака это отдельный сценарий, а не авария в
тестовом окружении.
"""

from __future__ import annotations

from typing import Any

import httpx

from src.services.files_client import FilesServiceError
from src.services.users_client import UsersServiceError


class FakeUsersClient:
    def __init__(self, subdivisions_by_profile: dict[int, list[int]] | None = None) -> None:
        self.subdivisions_by_profile = subdivisions_by_profile or {}
        # Профили, которые «есть в базе»: ключ — (ФИО, группа) в нижнем регистре.
        self.profiles: dict[tuple[str, str], dict[str, Any]] = {}
        self.subdivisions: list[dict[str, Any]] = [
            {"id": 1, "name": "Кафедра цифровых и аддитивных технологий", "short_name": "ЦАТ", "slug": "cat"},
            {"id": 2, "name": "Кафедра информационных систем", "short_name": "ИС", "slug": "is"},
        ]
        self.ambiguous: set[tuple[str, str]] = set()
        self.fail = False
        self.match_calls: list[list[dict[str, Any]]] = []
        # Сотрудники: ФИО в нижнем регистре -> (profile_id, ФИО из профиля).
        self.staff: dict[str, tuple[int, str]] = {}
        self.staff_calls: list[list[dict[str, Any]]] = []
        # ФИО профилей, как их отдал бы users-service.
        self.names: dict[int, str] = {}
        # Права из снимка авторизации users-service; conftest заполняет их из
        # X-User-Permissions каждого запроса, как если бы users-service
        # подтверждал выданные шлюзом права.
        self.granted: dict[int, list[str]] = {}

    def add_student(
        self, profile_id: int, full_name: str, group_title: str, group_id: int = 100
    ) -> None:
        self.profiles[(full_name.lower(), group_title.lower())] = {
            "profile_id": profile_id,
            "full_name": full_name,
            "study_group_id": group_id,
            "study_group_title": group_title,
        }

    def add_employee(self, profile_id: int, full_name: str, *aliases: str) -> None:
        for name in (full_name, *aliases):
            self.staff[name.lower()] = (profile_id, full_name)

    async def match_staff(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self.fail:
            raise UsersServiceError("users-service is down")
        self.staff_calls.append(items)
        result: list[dict[str, Any]] = []
        for item in items:
            found = self.staff.get(str(item.get("full_name", "")).strip().lower())
            result.append(
                {
                    "key": item.get("key", ""),
                    "match_status": "matched" if found else "not_found",
                    "profile_id": found[0] if found else None,
                    "full_name": found[1] if found else "",
                }
            )
        return result

    async def close(self) -> None:
        return None

    async def profile_names(self, profile_ids: list[int]) -> dict[int, str]:
        return {pid: self.names[pid] for pid in profile_ids if pid in self.names}

    async def scope_profiles(self, profile_ids: list[int]) -> list[dict]:
        if self.fail:
            raise UsersServiceError("users-service is down")
        return list({p['profile_id']:dict(p) for p in self.profiles.values() if p['profile_id'] in profile_ids}.values())

    async def get_authorization_context(self, profile_id: int) -> dict[str, Any]:
        return {
            "profile_id": profile_id,
            "found": True,
            "full_name": self.names.get(profile_id, ""),
            "is_active": True,
            "permissions": list(self.granted.get(profile_id, [])),
            "subdivision_ids": self.subdivisions_by_profile.get(profile_id, []),
            "curated_group_ids": [],
        }

    async def list_subdivisions(self) -> list[dict[str, Any]]:
        if self.fail:
            raise UsersServiceError("users-service is down")
        return list(self.subdivisions)

    async def department_people(self, subdivision_ids) -> dict:
        """Current directory contract: CAT head signs, a curator organizes."""
        if self.fail:
            raise UsersServiceError('users-service is down')
        items = []
        for unit in self.subdivisions:
            if unit['id'] not in subdivision_ids:
                continue
            cat = unit.get('short_name') == 'ЦАТ'
            head = {'profile_id': 10 if cat else 11,
                'full_name': 'Крылов Владимир Валерьевич' if cat else 'Иванов Иван Иванович',
                'position': 'Заведующий кафедрой', 'curated_group_count': 0}
            companion = {'profile_id': 190 if cat else 191,
                'full_name': 'Беликова Мариана Станиславовна' if cat else 'Петрова Анна Петровна',
                'position': 'Старший преподаватель', 'curated_group_count': 2}
            item = {'subdivision_id': unit['id'], 'name': unit['name'], 'short_name': unit.get('short_name', ''),
                'head': head, 'education_responsible': head, 'accompanying': companion,
                'signatory': head, 'signature_role': 'зав. кафедрой', 'control_exception': False}
            if cat:
                item.update(event_responsible=companion, organizer_candidates=[companion])
            items.append(item)
        return {'items': items}

    async def match_participants(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self.fail:
            raise UsersServiceError("users-service is down")
        self.match_calls.append(items)
        result: list[dict[str, Any]] = []
        for item in items:
            name = str(item.get("full_name", "")).strip()
            group = str(item.get("group_title", "")).strip()
            row_number = int(item.get("row_number", 0))
            key = (name.lower(), group.lower())
            if key in self.ambiguous:
                result.append(
                    {
                        "row_number": row_number,
                        "full_name": name,
                        "group_title": group,
                        "match_status": "ambiguous",
                        "profile_id": None,
                        "study_group_id": None,
                        "study_group_title": group,
                        "candidates": [],
                    }
                )
                continue
            found = self.profiles.get(key)
            if found is None:
                result.append(
                    {
                        "row_number": row_number,
                        "full_name": name,
                        "group_title": group,
                        "match_status": "not_found",
                        "profile_id": None,
                        "study_group_id": None,
                        "study_group_title": group,
                        "candidates": [],
                    }
                )
                continue
            result.append(
                {
                    "row_number": row_number,
                    "full_name": found["full_name"],
                    "group_title": group,
                    "match_status": "matched",
                    "profile_id": found["profile_id"],
                    "study_group_id": found["study_group_id"],
                    "study_group_title": found["study_group_title"],
                    "candidates": [],
                }
            )
        return result


class FakeLogsClient:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.fail = False

    async def close(self) -> None:
        return None

    async def event_history(self, event_id: int, limit: int = 200) -> list[dict[str, Any]]:
        from src.services.logs_client import LogsServiceError

        if self.fail:
            raise LogsServiceError("logs-service is down")
        return [row for row in self.rows if row.get("entity_id") == event_id]


class FakeFilesClient:
    """Хранилище в памяти. `fail = True` превращает его в недоступное.

    По умолчанию ведёт себя как S3: внешних ссылок у файлов нет. `cloud =
    True` -- как NextCloud: файлы и папки получают публичные ссылки.
    `cloud_categories` -- то же, но только для перечисленных категорий, как
    FILES_NEXTCLOUD_CATEGORIES в настоящем files-service.
    """

    def __init__(self) -> None:
        self.folders: list[str] = []
        self.files: dict[int, dict[str, Any]] = {}
        self.contents: dict[int, bytes] = {}
        self.deleted: list[int] = []
        self.deleted_event_assets: list[tuple[str,list[int]]] = []
        self.fail = False
        self.cloud = False
        self.cloud_categories: set[str] = set()
        self._next_id = 1

    async def close(self) -> None:
        return None

    async def ensure_folder(self, folder: str) -> dict[str, Any]:
        if self.fail:
            raise FilesServiceError("cloud.mirea.ru не ответил")
        if folder not in self.folders:
            self.folders.append(folder)
        return {
            "folder": folder,
            "external_url": f"https://cloud.mirea.ru/s/{folder.replace('/', '-')}",
        }

    async def upload(
        self,
        *,
        folder: str,
        filename: str,
        content: bytes,
        content_type: str,
        owner_profile_id: int | None,
        category: str = "event",
    ) -> dict[str, Any]:
        if self.fail:
            raise FilesServiceError("cloud.mirea.ru не ответил")
        file_id = self._next_id
        self._next_id += 1
        in_cloud = self.cloud or category in self.cloud_categories
        record = {
            "id": file_id,
            "category": category,
            "folder": folder,
            "original_filename": filename,
            "content_type": content_type,
            "size_bytes": len(content),
            "external_url": f"https://cloud.mirea.ru/s/file-{file_id}" if in_cloud else "",
            "owner_profile_id": owner_profile_id,
        }
        self.files[file_id] = record
        self.contents[file_id] = content
        return record

    async def open_content(self, file_id: int) -> httpx.Response:
        if self.fail or file_id not in self.contents:
            raise FilesServiceError("хранилище не ответило")
        # Поток, а не готовое тело: сервис пересылает ответ через aiter_bytes().
        return httpx.Response(200, stream=httpx.ByteStream(self.contents[file_id]))

    async def delete(self, file_id: int) -> None:
        self.deleted.append(file_id)
        self.files.pop(file_id, None)

    async def delete_event_assets(self, folder: str, file_ids: list[int]) -> None:
        if self.fail:
            raise FilesServiceError('Облако недоступно')
        self.deleted_event_assets.append((folder,file_ids))
        if folder in self.folders:self.folders.remove(folder)
        for file_id in file_ids:
            await self.delete(file_id)
            self.contents.pop(file_id,None)


class FakeAiClient:
    """Нейросеть TimeWeb с заготовленными ответами.

    `requisites` — что «прочитано» в шапке распоряжения, `participants` —
    строки таблицы служебной записки. `fail = True` — агент не отвечает.
    """

    def __init__(self) -> None:
        self.requisites: dict[str, Any] = {
            "number": "№ 1234-р",
            "date": "12.10.2026",
            "document_type": "распоряжение",
        }
        self.participants: list[dict[str, Any]] = []
        # Дата проведения, которую «видно» в тексте служебной записки.
        self.held_on = "03.09.2026"
        self.fail = False
        self.calls: list[dict[str, Any]] = []

    async def close(self) -> None:
        return None

    async def ask_json(self, *, system: str, text: str, images=None) -> Any:
        from src.services.ai_client import AiRecognitionError

        self.calls.append({"text": text, "images": len(images or [])})
        if self.fail:
            raise AiRecognitionError("агент не ответил")
        if "служебная записка" in text:
            return {"participants": list(self.participants), "held_on": self.held_on}
        return dict(self.requisites)


class FakeProactiveClient:
    """Что ушло в «Инициативного студента»: event_id -> последний присланный состав."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, dict[str, Any]]] = []
        self.fail = False

    async def close(self) -> None:
        return None

    async def sync_event(self, event_id: int, payload: dict[str, Any]) -> bool:
        if self.fail:
            raise RuntimeError("proactive-students упал")
        self.calls.append((event_id, payload))
        return True

    def last(self, event_id: int) -> dict[str, Any] | None:
        return next(
            (payload for eid, payload in reversed(self.calls) if eid == event_id), None
        )
