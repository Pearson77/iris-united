import httpx
from fastapi.testclient import TestClient
from src.config import Settings
from src.main import create_app


def gateway_settings(**overrides) -> Settings:
    return Settings(
        redis_url="redis://127.0.0.1:1/0",
        connect_timeout_seconds=0.05,
        request_timeout_seconds=1,
        **overrides,
    )


def _app() -> object:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("documentation must not touch upstream services")

    return create_app(gateway_settings(), http_transport=httpx.MockTransport(handler))


def test_swagger_lives_under_api_prefix_and_points_to_prefixed_schema() -> None:
    with TestClient(_app()) as client:
        response = client.get("/api/docs")

    assert response.status_code == 200
    # Адрес схемы внутри страницы обязан совпадать с публичным: /docs занят
    # сайтом документации платформы, и rewrite'а на edge нет.
    assert "/api/openapi.json" in response.text


def test_root_redirects_to_prefixed_swagger() -> None:
    with TestClient(_app(), follow_redirects=False) as client:
        response = client.get("/")

    assert response.status_code in {307, 308}
    assert response.headers["location"] == "/api/docs"


def test_root_docs_path_is_not_served_by_the_gateway() -> None:
    # Корневой /docs публикует iris-platform. Шлюз не должен его перехватывать:
    # у edge иначе появился бы порядок локаций, от которого зависит маршрут.
    with TestClient(_app()) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
