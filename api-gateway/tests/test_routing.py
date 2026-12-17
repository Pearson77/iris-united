from src.config import Settings
from src.routing import build_service_routes, find_service


def test_routes_strip_public_prefix_and_block_internal_contracts() -> None:
    routes = build_service_routes(Settings())
    sender = find_service(routes, "/api/sender/broadcasts/1")

    assert sender is not None
    assert sender.upstream_path("/api/sender/broadcasts/1") == "/broadcasts/1"
    assert sender.is_blocked("/api/sender/internal/send")
    assert sender.is_blocked("/api/sender/openapi.json")
    assert not sender.is_blocked("/api/sender/broadcasts")


def test_auth_policy_preserves_public_endpoints() -> None:
    routes = build_service_routes(Settings())
    priem = find_service(routes, "/api/priem/health")
    bot = find_service(routes, "/api/bot/webhook/telegram")
    users = find_service(routes, "/api/users/login")

    assert priem is not None and not priem.requires_auth("/api/priem/health")
    assert bot is not None and not bot.requires_auth("/api/bot/webhook/telegram")
    assert bot.requires_auth("/api/bot/webhooks")
    assert users is not None and not users.requires_auth("/api/users/login")


def test_legacy_service_prefixes_are_not_routable() -> None:
    routes = build_service_routes(Settings())

    for path in (
        "/users-api/login",
        "/priem-api/health",
        "/sender-api/broadcasts",
        "/bot-api/webhook/telegram",
        "/logs-api/action-logs",
        "/files-api/files/1",
        "/api-gateway/health",
    ):
        assert find_service(routes, path) is None


def test_requests_route_proxies_the_section_and_hides_internal_paths() -> None:
    routes = build_service_routes(Settings())
    requests = find_service(routes, "/api/requests/requests/5")

    assert requests is not None and requests.name == "requests"
    assert requests.upstream == "http://requests-service:8070"
    assert requests.upstream_path("/api/requests/requests/5") == "/requests/5"
    assert not requests.requires_auth("/api/requests/health")
    assert requests.requires_auth("/api/requests/requests")
    assert requests.is_blocked("/api/requests/internal/anything")
    assert requests.is_blocked("/api/requests/openapi.json")


def test_proactive_route_proxies_the_section_and_hides_internal_paths() -> None:
    routes = build_service_routes(Settings())
    proactive = find_service(routes, "/api/proactive/me")

    assert proactive is not None and proactive.name == "proactive"
    assert proactive.upstream == "http://proactive-students:8100"
    assert proactive.upstream_path("/api/proactive/rating") == "/rating"
    assert not proactive.requires_auth("/api/proactive/health")
    assert proactive.requires_auth("/api/proactive/me")
    assert proactive.is_blocked("/api/proactive/internal/reservations/1")


def test_science_route_proxies_the_section_and_hides_internal_paths() -> None:
    routes = build_service_routes(Settings())
    science = find_service(routes, "/api/science/publications")

    assert science is not None and science.name == "science"
    assert science.upstream == "http://science-service:8110"
    assert science.upstream_path("/api/science/publications/mine") == "/publications/mine"
    assert not science.requires_auth("/api/science/health")
    assert science.requires_auth("/api/science/publications")
    assert science.is_blocked("/api/science/internal/anything")
    assert science.is_blocked("/api/science/openapi.json")
