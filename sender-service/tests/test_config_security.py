import pytest
from pydantic import ValidationError

from src.config import Settings


def test_production_requires_internal_service_token() -> None:
    with pytest.raises(ValidationError, match="INTERNAL_SERVICE_TOKEN"):
        Settings(_env_file=None, APP_ENV="production", INTERNAL_SERVICE_TOKEN="")
    with pytest.raises(ValidationError, match="INTERNAL_SERVICE_TOKEN"):
        Settings(_env_file=None, APP_ENV=" Production ", INTERNAL_SERVICE_TOKEN="   ")

    settings = Settings(
        _env_file=None,
        APP_ENV="production",
        INTERNAL_SERVICE_TOKEN="long-random-secret",
    )
    assert settings.app_env == "production"
