from __future__ import annotations

from collections.abc import AsyncIterator
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from starlette.datastructures import Headers

from src.api.routers.avatars import (
    delete_my_avatar,
    delete_profile_avatar,
    get_profile_avatar,
    upload_my_avatar,
    upload_profile_avatar,
)
from src.config import Settings
from src.permissions.catalog import (
    PERM_ACCOUNT_MANAGE_SELF,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.profile_repository import ProfileRepository
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"
JPEG = b"\xff\xd8\xff" + b"pixels"


class FakeFilesClient:

    def __init__(self) -> None:
        self.files: dict[int, tuple[bytes, str]] = {}
        self.deleted: list[int] = []
        self._next_id = 100

    async def upload(
        self,
        *,
        content,
        filename,
        content_type,
        category="avatar",
        owner_profile_id=None,
    ):
        self._next_id += 1
        self.files[self._next_id] = (content, content_type)
        return {
            "id": self._next_id,
            "original_filename": filename,
            "content_type": content_type,
            "category": category,
            "owner_profile_id": owner_profile_id,
        }

    async def delete(self, file_id: int) -> None:
        self.deleted.append(file_id)
        self.files.pop(file_id, None)

    async def proxy_content(self, file_id: int, *, headers=None) -> StreamingResponse:
        content, content_type = self.files[file_id]

        async def body() -> AsyncIterator[bytes]:
            yield content

        return StreamingResponse(body(), media_type=content_type, headers=headers or {})


def settings() -> Settings:
    return Settings(
        DATABASE_URL="sqlite+aiosqlite:///:memory:", USERS_AVATAR_MAX_BYTES=1024
    )


def admin(uid: int = 1) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="admin",
        roles=["admin"],
        highest_role="admin",
        permissions=[PERM_SYSTEM_ADMIN],
    )


def admin_ctx(uid: int = 1):
    return build_context([PERM_SYSTEM_ADMIN], None, profile_id=uid)


def department_head(uid: int) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="zav",
        roles=["department_head"],
        highest_role="department_head",
        permissions=[PERM_PROFILES_UPDATE_UNIT],
    )


def department_head_ctx(uid: int):
    return build_context([PERM_PROFILES_UPDATE_UNIT], None, profile_id=uid)


def employee(uid: int) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="petrov",
        roles=["employee"],
        highest_role="employee",
        permissions=[PERM_ACCOUNT_MANAGE_SELF],
    )


def employee_ctx(uid: int):
    return build_context([PERM_ACCOUNT_MANAGE_SELF], None, profile_id=uid)


def upload_file(
    content: bytes = PNG, *, name="avatar.png", content_type="image/png"
) -> UploadFile:
    return UploadFile(
        file=BytesIO(content),
        filename=name,
        headers=Headers({"content-type": content_type}),
    )


async def make_profile(session, surname: str) -> int:
    profile = await ProfileRepository(session).create(
        surname=surname,
        first_name="Иван",
        patronymic="",
        full_name=f"{surname} Иван",
        is_active=True,
    )
    await session.commit()
    return profile.id


async def read_body(response: StreamingResponse) -> bytes:
    return b"".join([chunk async for chunk in response.body_iterator])


# -- self-service (требование: сотрудник загружает себе аватарку) ---------------------


@pytest.mark.asyncio
async def test_employee_uploads_own_avatar(db_session):
    profile_id = await make_profile(db_session, "Петров")
    files = FakeFilesClient()

    result = await upload_my_avatar(
        upload_file(),
        session=db_session,
        identity=employee(profile_id),
        context=employee_ctx(profile_id),
        files=files,
        settings=settings(),
    )

    assert result["avatar_url"] == f"/api/users/profiles/{profile_id}/avatar?v=101"
    assert files.files[101][0] == PNG


@pytest.mark.asyncio
async def test_replacing_own_avatar_drops_the_previous_file(db_session):
    profile_id = await make_profile(db_session, "Петров")
    files = FakeFilesClient()
    identity = employee(profile_id)

    await upload_my_avatar(
        upload_file(),
        session=db_session,
        identity=identity,
        context=employee_ctx(profile_id),
        files=files,
        settings=settings(),
    )
    result = await upload_my_avatar(
        upload_file(JPEG, name="new.jpg", content_type="image/jpeg"),
        session=db_session,
        identity=identity,
        context=employee_ctx(profile_id),
        files=files,
        settings=settings(),
    )

    assert result["avatar_url"].endswith("?v=102")
    assert files.deleted == [101]


@pytest.mark.asyncio
async def test_deleting_own_avatar_clears_the_profile_and_the_file(db_session):
    profile_id = await make_profile(db_session, "Петров")
    files = FakeFilesClient()
    identity = employee(profile_id)
    await upload_my_avatar(
        upload_file(),
        session=db_session,
        identity=identity,
        context=employee_ctx(profile_id),
        files=files,
        settings=settings(),
    )

    result = await delete_my_avatar(
        session=db_session,
        identity=identity,
        context=employee_ctx(profile_id),
        files=files,
    )

    assert result["avatar_url"] is None
    assert files.deleted == [101]


@pytest.mark.asyncio
async def test_non_image_upload_is_rejected(db_session):
    profile_id = await make_profile(db_session, "Петров")
    with pytest.raises(HTTPException) as exc:
        await upload_my_avatar(
            upload_file(b"%PDF-1.4", name="doc.pdf", content_type="application/pdf"),
            session=db_session,
            identity=employee(profile_id),
            context=employee_ctx(profile_id),
            files=FakeFilesClient(),
            settings=settings(),
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_pdf_disguised_as_png_is_rejected(db_session):
    profile_id = await make_profile(db_session, "Петров")
    with pytest.raises(HTTPException) as exc:
        await upload_my_avatar(
            upload_file(
                b"%PDF-1.4 not an image", name="avatar.png", content_type="image/png"
            ),
            session=db_session,
            identity=employee(profile_id),
            context=employee_ctx(profile_id),
            files=FakeFilesClient(),
            settings=settings(),
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_oversized_avatar_is_rejected(db_session):
    profile_id = await make_profile(db_session, "Петров")
    with pytest.raises(HTTPException) as exc:
        await upload_my_avatar(
            upload_file(b"\x89PNG\r\n\x1a\n" + b"x" * 2048),
            session=db_session,
            identity=employee(profile_id),
            context=employee_ctx(profile_id),
            files=FakeFilesClient(),
            settings=settings(),
        )
    assert exc.value.status_code == 400


# -- managing somebody else's (требование: админ правит аватарки всех) ----------------


@pytest.mark.asyncio
async def test_admin_uploads_avatar_for_any_profile(db_session):
    admin_id = await make_profile(db_session, "Админов")
    target_id = await make_profile(db_session, "Сидоров")
    files = FakeFilesClient()

    result = await upload_profile_avatar(
        target_id,
        upload_file(),
        session=db_session,
        identity=admin(admin_id),
        context=admin_ctx(admin_id),
        files=files,
        settings=settings(),
    )

    assert result["id"] == target_id
    assert result["avatar_url"] == f"/api/users/profiles/{target_id}/avatar?v=101"


@pytest.mark.asyncio
async def test_admin_deletes_avatar_of_any_profile(db_session):
    admin_id = await make_profile(db_session, "Админов")
    target_id = await make_profile(db_session, "Сидоров")
    files = FakeFilesClient()
    await upload_profile_avatar(
        target_id,
        upload_file(),
        session=db_session,
        identity=admin(admin_id),
        context=admin_ctx(admin_id),
        files=files,
        settings=settings(),
    )

    result = await delete_profile_avatar(
        target_id,
        session=db_session,
        identity=admin(admin_id),
        context=admin_ctx(admin_id),
        files=files,
    )

    assert result["avatar_url"] is None
    assert files.deleted == [101]


@pytest.mark.asyncio
async def test_manager_outside_the_scope_cannot_touch_the_avatar(db_session):
    head_id = await make_profile(db_session, "Заведующий")
    target_id = await make_profile(db_session, "Чужой")
    with pytest.raises(HTTPException) as exc:
        await upload_profile_avatar(
            target_id,
            upload_file(),
            session=db_session,
            identity=department_head(head_id),
            context=department_head_ctx(head_id),
            files=FakeFilesClient(),
            settings=settings(),
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_missing_profile_is_404(db_session):
    admin_id = await make_profile(db_session, "Админов")
    with pytest.raises(HTTPException) as exc:
        await upload_profile_avatar(
            9999,
            upload_file(),
            session=db_session,
            identity=admin(admin_id),
            context=admin_ctx(admin_id),
            files=FakeFilesClient(),
            settings=settings(),
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_avatar_is_streamed_back_through_the_service(db_session):
    profile_id = await make_profile(db_session, "Петров")
    files = FakeFilesClient()
    identity = employee(profile_id)
    await upload_my_avatar(
        upload_file(),
        session=db_session,
        identity=identity,
        context=employee_ctx(profile_id),
        files=files,
        settings=settings(),
    )

    response = await get_profile_avatar(
        profile_id, session=db_session, context=employee_ctx(profile_id), files=files
    )

    assert response.media_type == "image/png"
    assert await read_body(response) == PNG
    assert response.headers["etag"] == '"avatar-101"'


@pytest.mark.asyncio
async def test_reading_respects_the_view_scope(db_session):
    owner_id = await make_profile(db_session, "Петров")
    stranger_id = await make_profile(db_session, "Сидоров")
    files = FakeFilesClient()
    await upload_my_avatar(
        upload_file(),
        session=db_session,
        identity=employee(owner_id),
        context=employee_ctx(owner_id),
        files=files,
        settings=settings(),
    )

    with pytest.raises(HTTPException) as exc:
        await get_profile_avatar(
            owner_id, session=db_session, context=employee_ctx(stranger_id), files=files
        )
    assert exc.value.status_code == 403

    assert await get_profile_avatar(
        owner_id, session=db_session, context=admin_ctx(stranger_id), files=files
    )


@pytest.mark.asyncio
async def test_profile_without_avatar_is_404(db_session):
    profile_id = await make_profile(db_session, "Петров")
    with pytest.raises(HTTPException) as exc:
        await get_profile_avatar(
            profile_id,
            session=db_session,
            context=employee_ctx(profile_id),
            files=FakeFilesClient(),
        )
    assert exc.value.status_code == 404
