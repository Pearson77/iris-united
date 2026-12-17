import pytest
from pydantic import ValidationError

from src.config import Settings


def test_production_security_configuration_fails_closed() -> None:
    common = {
        "_env_file": None,
        "APP_ENV": "production",
        "INTERNAL_SERVICE_TOKEN": "long-random-secret",
        "USERS_COOKIE_SECURE": True,
        "FRONTEND_ORIGINS": "https://irip24.ru",
    }
    assert Settings(**common).app_env == "production"

    for override in (
        {"INTERNAL_SERVICE_TOKEN": ""},
        {"APP_ENV": " Production ", "INTERNAL_SERVICE_TOKEN": "   "},
        {"USERS_COOKIE_SECURE": False},
        {"FRONTEND_ORIGINS": ""},
        {"FRONTEND_ORIGINS": "*"},
    ):
        with pytest.raises(ValidationError):
            Settings(**{**common, **override})
