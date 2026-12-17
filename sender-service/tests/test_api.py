import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from src.api.dependencies import require_broadcast_scope
from src.main import app


class TestHealthEndpoint:
    def test_health(self):
        with TestClient(app) as client:
            r = client.get("/health")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"

    def test_internal_capabilities_route_is_deployed(self):
        with TestClient(app) as client:
            r = client.get("/internal/capabilities")
            assert r.status_code == 200
            assert r.json() == {
                "user_bot_commands": True,
                "student_registration": True,
                "student_survey": True,
                "registration_invites": True,
                "student_registration_requests": True,
                "chat_events": True,
            }


class TestAdminAuth:
    def test_employees_requires_auth(self):
        with TestClient(app) as client:
            r = client.get("/api/sender/admin/employees")
            assert r.status_code == 401

    def test_broadcast_permission_cannot_access_employee_admin(self):
        with TestClient(app) as client:
            r = client.get(
                "/api/sender/admin/employees",
                headers={"X-User-Permissions": "broadcasts.create.curated"},
            )
            assert r.status_code == 403

    def test_people_management_can_access_employee_admin(self):
        with TestClient(app) as client:
            r = client.get(
                "/api/sender/admin/employees",
                headers={"X-User-Permissions": "profiles.update.unit"},
            )
            assert r.status_code == 200

    def test_broadcast_manager_cannot_manage_chats(self):
        """Проверяет независимость прав на чаты и рассылки."""
        with TestClient(app) as client:
            r = client.get(
                "/api/sender/admin/conversations",
                headers={"X-User-Permissions": "broadcasts.manage.global"},
            )
            assert r.status_code == 403

    def test_chat_grant_opens_chats(self):
        with TestClient(app) as client:
            r = client.get(
                "/api/sender/admin/conversations",
                headers={"X-User-Permissions": "chats.view.unit"},
            )
            assert r.status_code == 200


class TestBroadcastScopeAuth:
    @staticmethod
    def request(permission: str) -> Request:
        return Request(
            {
                "type": "http",
                "headers": [(b"x-user-permissions", permission.encode())],
            }
        )

    def test_curated_permission_cannot_escalate_to_institute(self):
        with pytest.raises(HTTPException) as exc_info:
            require_broadcast_scope(self.request("broadcasts.create.curated"), "all")
        assert exc_info.value.status_code == 403

    def test_unit_permission_cannot_escalate_to_institute(self):
        with pytest.raises(HTTPException) as exc_info:
            require_broadcast_scope(self.request("broadcasts.create.unit"), "all")
        assert exc_info.value.status_code == 403

    def test_curated_permission_cannot_address_a_whole_department(self):
        with pytest.raises(HTTPException) as exc_info:
            require_broadcast_scope(
                self.request("broadcasts.create.curated"), "department"
            )
        assert exc_info.value.status_code == 403

    def test_permissions_allow_their_intended_scopes(self):
        require_broadcast_scope(self.request("broadcasts.create.curated"), "user")
        require_broadcast_scope(self.request("broadcasts.create.unit"), "role")
        require_broadcast_scope(self.request("broadcasts.create.global"), "all")

    def test_a_curator_may_address_a_conversation(self):
        """Беседа -- законный адресат куратора, а не привилегия кафедры.

        Сообщение в чат курируемой группы заменяет ему личные сообщения её
        студентам. Какие именно беседы ему открыты, решает область `chats.*`
        (`_require_conversation_targets_in_scope`), а не этот порог -- поэтому
        здесь `conversation` проходит с одним лишь `create.curated`.
        """
        require_broadcast_scope(self.request("broadcasts.create.curated"), "conversation")

    def test_a_viewer_without_a_create_grant_addresses_nothing(self):
        with pytest.raises(HTTPException) as exc_info:
            require_broadcast_scope(self.request("broadcasts.view.global"), "user")
        assert exc_info.value.status_code == 403


class TestChatRoutes:
    """Новые маршруты чатов живут под теми же правами, что и справочник."""

    def test_viewing_permission_cannot_trigger_a_sync(self):
        with TestClient(app) as client:
            r = client.post(
                "/api/sender/admin/conversations/sync",
                headers={"X-User-Permissions": "chats.view.unit"},
            )
            assert r.status_code == 403

    def test_binding_a_study_group_requires_chat_management(self):
        with TestClient(app) as client:
            r = client.put(
                "/api/sender/admin/conversations/1/study-group",
                json={"study_group_id": 10},
                headers={"X-User-Permissions": "chats.view.global"},
            )
            assert r.status_code == 403

    def test_chat_events_live_under_the_internal_prefix(self):
        """api-gateway блокирует `/internal/*` структурно — маршрут обязан быть там."""
        # Included routers are lazy in recent FastAPI; internal routes are
        # deliberately omitted from OpenAPI. Probe routing with invalid input:
        # validation must run at the internal path without applying any event.
        with TestClient(app) as client:
            assert client.post("/internal/chat-events", json={}).status_code == 422
            assert client.post("/chat-events", json={}).status_code == 404
