import os

import pytest_asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.database import make_engine
from src.db.models import Base
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.broadcast_service import BroadcastService


class FakeUsersClient:
    """Тестовый клиент разрешения аудитории через локальных сотрудников."""

    def __init__(self, session):
        self.session = session
        self.repo = EmployeeRepository(session)
        self.author_context: dict = {}

        self.telegram_ids: dict[int, int] = {}
        self.extra: list[dict] = []
        # Учебная группа получателя и справочник групп: по ним рассылка решает,
        # какие группы аудитории закрыты чатом.
        self.study_group_ids: dict[int, int] = {}
        self.study_groups: dict[int, str] = {}
        # Кафедра и подписи группы — по ним считается область видимости чатов и
        # заполняются колонки их таблицы.
        self.study_group_details: dict[int, dict] = {}
        self.study_group_actor_ids: list[int | None] = []
        self.audience_violations: list[str] = []
        self.audience_checks: list[tuple] = []
        self.role_levels: dict[int, int] = {}
        # Подпись профиля в MAX: у настоящего клиента приходит из мессенджера, и
        # без неё ссылка на профиль не собирается.
        self.max_display_names: dict[int, str] = {}

    async def resolve_mailing_catalog(self, actor_id):
        return {"authorized": True, "aliases": [], "version": None}

    async def broadcast_delivery_eligibility(self, targets, actor_id=None, *, system_context=False):
        return [{"allowed": True, "reason": ""} for _ in targets]

    def add_study_group(
        self,
        group_id: int,
        title: str,
        *,
        subdivision_id: int | None = None,
        direction_name: str = "",
        subdivision_name: str = "",
    ) -> None:
        self.study_groups[group_id] = title
        if subdivision_id is not None or direction_name or subdivision_name:
            self.study_group_details[group_id] = {
                "subdivision_id": subdivision_id,
                "direction_name": direction_name,
                "subdivision_name": subdivision_name,
            }

    def add_recipient(
        self,
        profile_id: int,
        full_name: str,
        *,
        max_user_id: int | None = None,
        telegram_user_id: int | None = None,
        study_group_id: int | None = None,
        study_group_chat_link: str = "",
        curator_chat_links: list[dict] | None = None,
        personal_folder_url: str = "",
    ) -> dict:
        recipient = {
            "profile_id": profile_id,
            "max_user_id": max_user_id,
            "telegram_user_id": telegram_user_id,
            "full_name": full_name,
            "surname": "",
            "first_name": "",
            "patronymic": "",
            "roles": [],
            "study_group_id": study_group_id,
            "study_group_chat_link": study_group_chat_link,
            "curator_chat_links": curator_chat_links or [],
            "personal_folder_url": personal_folder_url,
        }
        self.extra.append(recipient)
        return recipient

    def _recipient(self, employee) -> dict:
        return {
            "profile_id": employee.id,
            "max_user_id": employee.max_user_id,
            "max_display_name": self.max_display_names.get(
                employee.id, employee.full_name
            ),
            "telegram_user_id": self.telegram_ids.get(employee.id),
            "full_name": employee.full_name,
            "surname": employee.surname or "",
            "first_name": employee.first_name or "",
            "patronymic": employee.patronymic or "",
            "roles": [role.name for role in employee.roles],
            "study_group_id": self.study_group_ids.get(employee.id),
        }

    async def get_study_groups(self, group_ids, *, actor_id=None) -> dict[int, dict]:
        # `actor_id` решает в users-service, попадёт ли в контекст группы её
        # состав (`{group_students}`); подделке достаточно его принять.
        self.study_group_actor_ids.append(actor_id)
        return {
            int(gid): {
                "id": int(gid),
                "title": self.study_groups[int(gid)],
                **self.study_group_details.get(int(gid), {}),
            }
            for gid in group_ids
            if int(gid) in self.study_groups
        }

    async def audience_scope_violations(self, items, actor_id=None) -> list[str]:
        """Область считает users-service; подделке хватает заданного ответа."""
        self.audience_checks.append((actor_id, items))
        return list(self.audience_violations)

    async def get_authorization_context(self, profile_id) -> dict:
        """Права автора перед отправкой проверяет users-service.

        Подделка отвечает «всё можно»: тесты доставки проверяют не авторизацию, а
        рассылку, — но метод обязан существовать, иначе сервис падает на каждом
        сценарии с `created_by_id`.
        """
        return {
            "profile_id": profile_id,
            "found": True,
            "is_active": True,
            "permissions": ["system.admin"],
            "subdivision_ids": [],
            "curated_group_ids": [],
        }

    async def get_profile_role_levels(self, profile_ids) -> dict[int, int]:
        return {
            int(pid): self.role_levels[int(pid)]
            for pid in profile_ids
            if int(pid) in self.role_levels
        }

    async def resolve_audience(
        self, items, actor_id=None, *, system_context: bool = False
    ) -> dict:
        chosen: dict[int, object] = {}
        for item in items:
            target_type = item.get("type")
            ids = item.get("ids", [])
            employees: list = []
            if target_type in ("all_employees", "all_students"):
                employees = await self.repo.list(limit=10000)
            elif target_type == "person":
                for pid in ids:
                    emp = await self.repo.get_by_id(pid)
                    if emp is not None:
                        employees.append(emp)
            elif target_type == "role":
                for role_id in ids:
                    employees.extend(await self.repo.list_by_role(role_id))
            for emp in employees:
                chosen.setdefault(emp.id, emp)
        recipients = [
            self._recipient(emp)
            for emp in sorted(chosen.values(), key=lambda e: (e.full_name, e.id))
        ]
        if any(item.get("type") in ("all_employees", "all_students") for item in items):
            recipients.extend(self.extra)
        deliverable = sum(
            1
            for r in recipients
            if r["max_user_id"] is not None or r["telegram_user_id"] is not None
        )
        return {
            "recipients": recipients,
            "summary": {
                "total": len(recipients),
                "deliverable": deliverable,
                "undeliverable": len(recipients) - deliverable,
            },
        }

    async def get_author_context(self, profile_id) -> dict:
        return dict(self.author_context)

    async def get_profiles_scope_info(self, profile_ids) -> dict[int, dict]:
        """Снимок принадлежности собеседников для переписки."""
        info: dict[int, dict] = {}
        for profile_id in profile_ids:
            employee = await self.repo.get_by_id(profile_id)
            if employee is None:
                continue
            info[profile_id] = {
                "full_name": employee.full_name,
                "kind": "staff",
                "max_user_id": employee.max_user_id,
                "telegram_user_id": self.telegram_ids.get(profile_id),
                "study_group_id": None,
                "subdivision_ids": [],
            }
        return info

    async def get_profile_messenger_ids(self, profile_id) -> dict[str, int | None]:
        employee = await self.repo.get_by_id(profile_id)
        return {
            "max": employee.max_user_id if employee is not None else None,
            "telegram": self.telegram_ids.get(profile_id),
        }

    async def get_profile_max_user_id(self, profile_id) -> int | None:
        return (await self.get_profile_messenger_ids(profile_id))["max"]

    async def get_profile_by_messenger(self, user_id, *, channel="max") -> dict | None:
        if channel == "telegram":
            employee_id = next(
                (eid for eid, tid in self.telegram_ids.items() if tid == user_id), None
            )
        else:
            employee = await self.repo.get_by_max_user_id(user_id)
            employee_id = employee.id if employee else None
        if employee_id is None:
            return None
        employee = await self.repo.get_by_id(employee_id)
        return {
            "profile_id": employee_id,
            "full_name": employee.full_name if employee else "",
            "max_user_id": employee.max_user_id if employee else None,
            "telegram_user_id": self.telegram_ids.get(employee_id),
        }

    async def close(self) -> None:
        return None


class FakeFilesClient:
    """Тестовый клиент файлового сервиса с хранением данных в памяти."""

    configured = True

    def __init__(self) -> None:
        self.uploads: list[dict[str, object]] = []
        self.downloads: list[int] = []
        self.deleted: list[int] = []
        self.copied: list[int] = []
        self.files: dict[int, dict[str, object]] = {}
        self._next_id = 500

    def _store(
        self,
        *,
        content: bytes,
        filename: str,
        content_type: str | None,
        object_key: str,
    ) -> dict:
        self._next_id += 1
        stored = {
            "id": self._next_id,
            "object_key": object_key,
            "original_filename": filename,
            "content_type": content_type,
            "size_bytes": len(content),
            "content": content,
        }
        self.files[self._next_id] = stored
        return stored

    async def upload(
        self, *, content, filename, content_type, broadcast_id, prefix=None
    ):
        stored = self._store(
            content=content,
            filename=filename,
            content_type=content_type,
            object_key=f"{prefix or f'broadcasts/{broadcast_id}'}/stored.png",
        )
        self.uploads.append(
            {"broadcast_id": broadcast_id, "filename": filename, "content": content}
        )
        return stored

    async def download_bytes(self, file_id: int) -> bytes:
        self.downloads.append(file_id)
        return self.files[file_id]["content"]

    async def copy(self, file_id: int):
        self.copied.append(file_id)
        source = self.files[file_id]
        return self._store(
            content=source["content"],
            filename=source["original_filename"],
            content_type=source["content_type"],
            object_key=f"{source['object_key']}.copy",
        )

    async def delete(self, file_id: int) -> None:
        self.deleted.append(file_id)
        self.files.pop(file_id, None)

    async def proxy_content(self, file_id: int, *, headers=None):
        from fastapi.responses import StreamingResponse

        content = self.files[file_id]["content"]

        async def body():
            yield content

        return StreamingResponse(
            body(), media_type="application/octet-stream", headers=headers or {}
        )

    async def close(self) -> None:
        return None


def make_broadcast_service(session, client, **kwargs) -> BroadcastService:
    """Создаёт BroadcastService с тестовым клиентом пользователей."""
    users_client = kwargs.pop("users_client", None) or FakeUsersClient(session)
    return BroadcastService(
        BroadcastRepository(session),
        EmployeeRepository(session),
        client,
        kwargs.pop("files_client", None),
        users_client=users_client,
        **kwargs,
    )


TEST_DATABASE_URL = "sqlite+aiosqlite://"
os.environ.setdefault("DATABASE_URL", TEST_DATABASE_URL)


@pytest_asyncio.fixture
async def db_session():
    """Создаёт изолированную сессию SQLite в памяти."""
    # make_engine() убирает схему sender, которой нет в тестовой SQLite.
    engine = make_engine(TEST_DATABASE_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        yield session
    await engine.dispose()
