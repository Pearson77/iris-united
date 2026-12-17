from __future__ import annotations

import os
from functools import lru_cache

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(default="", alias="DATABASE_URL")
    db_schema: str = Field(default="files", alias="FILES_DB_SCHEMA")

    s3_endpoint: str = Field(default="", validation_alias=AliasChoices("S3_ENDPOINT"))
    s3_region: str = Field(default="", validation_alias=AliasChoices("S3_REGION"))
    s3_access_key: str = Field(
        default="", validation_alias=AliasChoices("S3_ACCESS_KEY")
    )
    s3_secret_key: str = Field(
        default="", validation_alias=AliasChoices("S3_SECRET_KEY")
    )
    s3_bucket: str = Field(
        default="",
        validation_alias=AliasChoices(
            "S3_BUCKET", "S3_BUCKET_NAME", "S3_STORAGE_BUCKET"
        ),
    )

    # NextCloud (cloud.mirea.ru) -- второй бэкенд рядом с S3, для документов
    # мероприятий. Учётка личная, сервисной в вузе нет, поэтому подключение
    # только по app-password: его отзывают отдельно от самой учётной записи, и
    # смена основного пароля ничего не ломает.
    nextcloud_base_url: str = Field(default="", alias="NEXTCLOUD_BASE_URL")
    nextcloud_user: str = Field(default="", alias="NEXTCLOUD_USER")
    nextcloud_app_password: str = Field(default="", alias="NEXTCLOUD_APP_PASSWORD")
    nextcloud_root_path: str = Field(default="", alias="NEXTCLOUD_ROOT_PATH")
    # Публичная папка с правом редактирования вместо учётки: токен из ссылки
    # `https://cloud.mirea.ru/index.php/s/<токен>`. Если задан, USER и
    # APP_PASSWORD не нужны, а NEXTCLOUD_ROOT_PATH отсчитывается от корня
    # общей папки.
    nextcloud_share_token: str = Field(default="", alias="NEXTCLOUD_SHARE_TOKEN")
    nextcloud_share_password: str = Field(
        default="", alias="NEXTCLOUD_SHARE_PASSWORD"
    )
    # Публичные ссылки на файлы и папки разрешены политикой вуза. Флаг оставлен
    # на случай, если политика изменится: тогда файлы продолжат храниться в
    # облаке, но отдаваться будут только через files-service.
    nextcloud_public_share: bool = Field(default=True, alias="NEXTCLOUD_PUBLIC_SHARE")
    nextcloud_timeout_seconds: float = Field(
        default=180.0, alias="NEXTCLOUD_TIMEOUT_SECONDS"
    )
    # Категории файлов, которые хранятся в NextCloud, через запятую (`event`).
    # Пусто -- всё в S3. Переключение касается только новых файлов: уже
    # загруженные читаются из того бэкенда, в котором лежат.
    nextcloud_categories: str = Field(default="", alias="FILES_NEXTCLOUD_CATEGORIES")

    @property
    def cloud_categories(self) -> frozenset[str]:
        return frozenset(
            item.strip().lower()
            for item in self.nextcloud_categories.split(",")
            if item.strip()
        )

    max_upload_bytes: int = Field(
        default=1024 * 1024 * 1024, alias="FILES_MAX_UPLOAD_BYTES"
    )

    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
        if (
            self.app_env.strip().lower() in {"prod", "production"}
            and not self.internal_service_token.strip()
        ):
            raise ValueError("INTERNAL_SERVICE_TOKEN must be set in production")
        return self


def _settings_cache_key() -> tuple[str | None, ...]:
    return tuple(
        os.getenv(name)
        for name in (
            "DATABASE_URL",
            "APP_ENV",
            "FILES_DB_SCHEMA",
            "S3_ENDPOINT",
            "S3_REGION",
            "S3_ACCESS_KEY",
            "S3_SECRET_KEY",
            "S3_BUCKET",
            "S3_BUCKET_NAME",
            "S3_STORAGE_BUCKET",
            "NEXTCLOUD_BASE_URL",
            "NEXTCLOUD_USER",
            "NEXTCLOUD_APP_PASSWORD",
            "NEXTCLOUD_ROOT_PATH",
            "NEXTCLOUD_SHARE_TOKEN",
            "NEXTCLOUD_SHARE_PASSWORD",
            "NEXTCLOUD_PUBLIC_SHARE",
            "NEXTCLOUD_TIMEOUT_SECONDS",
            "FILES_NEXTCLOUD_CATEGORIES",
            "FILES_MAX_UPLOAD_BYTES",
            "INTERNAL_SERVICE_TOKEN",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
