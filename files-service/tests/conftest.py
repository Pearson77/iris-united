import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DB_PATH = Path(__file__).resolve().parent / ".test-db.sqlite3"


os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{TEST_DB_PATH.as_posix()}")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "")

from src.main import app  # noqa: E402
from tests.fake_s3 import FakeS3Storage  # noqa: E402


MANAGER = {
    "X-User-Id": "1",
    "X-User-Name": "admin",
    "X-User-Permissions": "files.manage.global",
}
STAFF = {
    "X-User-Id": "2",
    "X-User-Name": "petrov",
    "X-User-Permissions": "accounts.manage.self",
}
OTHER_STAFF = {
    "X-User-Id": "3",
    "X-User-Name": "sidorov",
    "X-User-Permissions": "accounts.manage.self",
}


@pytest.fixture
def client():
    TEST_DB_PATH.unlink(missing_ok=True)
    with TestClient(app) as test_client:
        app.state.s3_storage = FakeS3Storage()
        yield test_client
    TEST_DB_PATH.unlink(missing_ok=True)


@pytest.fixture
def storage(client) -> FakeS3Storage:
    return app.state.s3_storage


def upload(
    client,
    *,
    headers=None,
    name="doc.txt",
    content=b"hello",
    category=None,
    content_type="text/plain",
):
    data = {"category": category} if category else None
    return client.post(
        "/files",
        files={"file": (name, content, content_type)},
        data=data,
        headers=headers if headers is not None else MANAGER,
    )
