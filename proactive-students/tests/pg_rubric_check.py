"""Acceptance check against an isolated pre-0004 PostgreSQL test database."""
import asyncio
import os
import subprocess
import sys

import asyncpg
from fastapi.testclient import TestClient

# This command intentionally only accepts the disposable local test database.
URL = "postgresql+asyncpg://iris_test:iris_test@127.0.0.1:55479/iris_test"
assert os.environ.get("DATABASE_URL") == URL, "Use the isolated rubric test database"
sys.path.insert(0, os.getcwd())


async def seed_old_data():
    connection = await asyncpg.connect(URL.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        await connection.execute("""INSERT INTO proactive.semesters(id,title,starts_on,ends_on,status,created_at)
            VALUES (900,'Acceptance','2026-09-01','2027-01-31','active',now());
            INSERT INTO proactive.achievement_categories(id,title,description,default_points,is_active,sort)
            VALUES (900,'Legacy category','',11,true,0);
            INSERT INTO proactive.point_transactions(id,semester_id,profile_id,source,source_ref,points,created_at,updated_at)
            VALUES (900,900,11,'manual','legacy',11,now(),now());
            INSERT INTO proactive.achievements(id,semester_id,profile_id,category_id,title,status,awarded_points,created_at,updated_at)
            VALUES (900,900,11,900,'Legacy achievement','approved',11,now(),now());""")
    finally:
        await connection.close()


asyncio.run(seed_old_data())
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0004_achievement_rubric"], check=True)


async def seed_v1_submission():
    connection = await asyncpg.connect(URL.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        await connection.execute("""INSERT INTO proactive.achievements
            (id,semester_id,profile_id,category_id,title,status,base_points,level_code,involvement_code,
             level_coefficient,involvement_coefficient,calculated_points,created_at,updated_at)
            SELECT 901,900,11,id,'Pending v1 project','pending',5,'university','organizer',1.3,1.5,9.75,now(),now()
            FROM proactive.achievement_categories WHERE code='project_work'""")
    finally:
        await connection.close()


asyncio.run(seed_v1_submission())
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)

from src.main import app
from tests.conftest import STUDENT, DEPUTY, TEACHER, PEOPLE
from tests.fakes import FakeFilesClient, FakeUsersClient, FakeSenderClient

with TestClient(app) as client:
    app.state.users_client = FakeUsersClient(PEOPLE)
    app.state.files_client = FakeFilesClient()
    app.state.sender_client = FakeSenderClient()
    categories = client.get("/meta", headers=STUDENT).json()["categories"]
    assert len(categories) == 6
    legacy = client.get("/categories", headers=DEPUTY).json()["items"]
    assert next(row for row in legacy if row["id"] == 900)["is_active"] is False
    assert client.get("/achievements/900", headers=DEPUTY).json()["awarded_points"] == 11
    preserved = client.post("/achievements/901/review", json={"decision": "approve"}, headers=DEPUTY)
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["awarded_points"] == 9.75
    category = next(c for c in categories if c["code"] == "community")
    for _ in range(2):
        created = client.post("/achievements", headers=STUDENT,
            data={"title": "Fractional award", "category_id": str(category["id"]),
                  "level_code": "university", "involvement_code": "volunteer"},
            files=[("files", ("proof.pdf", b"%PDF-1.4 proof", "application/pdf"))])
        assert created.status_code == 201, created.text
        assert created.json()["calculated_points"] is None
        assert client.get(f"/achievements/{created.json()['id']}", headers=DEPUTY).json()["calculated_points"] == 3.38
        reviewed = client.post(f"/achievements/{created.json()['id']}/review", json={"decision": "approve"}, headers=DEPUTY)
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["awarded_points"] == 3.38
    for code, subtype, points in [("project_work", "internship", 10), ("project_work", "employment", 15),
                                  ("academic", "publication_presentation", 5), ("other", "", 7.25)]:
        category = next(c for c in categories if c["code"] == code)
        created = client.post("/achievements", headers=STUDENT,
            data={"title": "Subtype award", "category_id": str(category["id"]), "subtype_code": subtype},
            files=[("files", ("proof.pdf", b"%PDF-1.4 proof", "application/pdf"))])
        assert created.status_code == 201, created.text
        decision = {"decision": "approve"}
        if code == "other":
            assert created.json()["calculated_points"] is None
            decision["points"] = points
        reviewed = client.post(f"/achievements/{created.json()['id']}/review", json=decision, headers=DEPUTY)
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["awarded_points"] == points
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 64.76
    prize = client.post("/prizes", json={"title": "Test prize", "price": 5}, headers=DEPUTY).json()
    reservation = client.put("/internal/reservations/902", json={"profile_id": 11, "prize_id": prize["id"], "quantity": 1, "state": "held"})
    assert reservation.status_code == 200, reservation.text
    assert reservation.json()["available"] == 59.76
    assert client.post("/semesters/900/close", headers=DEPUTY).status_code == 200
    assert client.get("/reports/semester", headers=TEACHER).json()["items"][0]["earned"] == 64.76
    assert client.get("/me", headers=STUDENT).json()["level"] is None
print("PostgreSQL migrations preserve legacy and pending v1 data; subtype/manual awards, exact balance and unclassified semester passed")
