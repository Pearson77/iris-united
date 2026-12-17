from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field, model_validator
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
    db_schema: str = Field(default="events", alias="EVENTS_DB_SCHEMA")

    # Соседи. Адреса приходят из окружения — сервис не знает о них ничего,
    # кроме URL, и не импортирует чужой код.
    users_service_url: str = Field(
        default="http://users-service:8010", alias="USERS_SERVICE_INTERNAL_URL"
    )
    files_service_url: str = Field(
        default="http://files-service:8050", alias="FILES_SERVICE_INTERNAL_URL"
    )
    # Журнал действий: история мероприятия читается из logs-service.
    # «Инициативный студент»: участники проведённых мероприятий получают баллы.
    proactive_service_url: str = Field(
        default="http://proactive-students:8100", alias="PROACTIVE_SERVICE_INTERNAL_URL"
    )
    logs_service_url: str = Field(
        default="http://logs-service:8030", alias="LOGS_SERVICE_INTERNAL_URL"
    )
    upstream_timeout_seconds: float = Field(
        default=30.0, alias="EVENTS_UPSTREAM_TIMEOUT_SECONDS"
    )
    # Загрузка документа идёт через files-service в хранилище и упирается в
    # его скорость, а не в нашу базу. Отдельный таймаут, потому что общий в
    # 30 секунд для скана на 20 МБ мал.
    upload_timeout_seconds: float = Field(
        default=180.0, alias="EVENTS_UPLOAD_TIMEOUT_SECONDS"
    )

    # Потолок на один загружаемый документ. Держать согласованным с
    # FILES_MAX_UPLOAD_BYTES и client_max_body_size на edge.
    max_upload_bytes: int = Field(
        default=40 * 1024 * 1024, alias="EVENTS_MAX_UPLOAD_BYTES"
    )

    # Учебный год начинается 1 сентября. Месяц вынесен в настройку не ради
    # гибкости, а чтобы граница года была названа в одном месте и её можно было
    # прочитать, не читая код.
    academic_year_start_month: int = Field(
        default=9, ge=1, le=12, alias="EVENTS_ACADEMIC_YEAR_START_MONTH"
    )

    # Сколько дней после проведения мероприятие считается «свежим». Позже оно
    # попадает в мониторинг просрочки документов.
    document_grace_days: int = Field(
        default=30, ge=0, alias="EVENTS_DOCUMENT_GRACE_DAYS"
    )

    # Адрес портала для ссылок в выгрузках (`https://portal.example`). Документ
    # в XLSX ведёт на портал: файл лежит в приватном S3 и отдаётся только
    # после проверки прав. Пусто -- колонка ссылок в выгрузке остаётся пустой.
    public_base_url: str = Field(default="", alias="EVENTS_PUBLIC_BASE_URL")

    # Папки мероприятий в NextCloud (cloud.mirea.ru). Пока выключено: файлы
    # лежат в нашем S3. Включать вместе с FILES_NEXTCLOUD_CATEGORIES=event.
    cloud_folders_enabled: bool = Field(
        default=False, alias="EVENTS_CLOUD_FOLDERS_ENABLED"
    )

    # Служебные записки и распоряжения уходят в общие папки дирекции на
    # cloud.mirea.ru (`!МЕРОПРИЯТИЯ/...`): оттуда берутся ссылки на СЗ в
    # отчётной выгрузке. Имена папок — дословно как в облаке, опечатка в
    # «Слежубные» тоже оттуда. Остальные документы лежат в папке мероприятия.
    # Куда физически уедет файл, решает files-service по категории
    # `event_official` (FILES_NEXTCLOUD_CATEGORIES).
    cloud_documents_enabled: bool = Field(
        default=True, alias="EVENTS_CLOUD_DOCUMENTS_ENABLED"
    )
    cloud_memo_folder: str = Field(
        default="Слежубные_Записки", alias="EVENTS_CLOUD_MEMO_FOLDER"
    )
    cloud_order_folder: str = Field(
        default="Распоряжения", alias="EVENTS_CLOUD_ORDER_FOLDER"
    )

    # Распознавание документов нейросетью TimeWeb AI: OpenAI-совместимый
    # `https://api.timeweb.ai/v1` с выбором модели. Подойдёт и адрес агента
    # (`.../cloud-ai/agents/<id>/v1`) — он модель из запроса игнорирует. Без
    # токена окна реквизитов и участников открываются пустыми для ручного ввода.
    ai_enabled: bool = Field(default=True, alias="EVENTS_AI_ENABLED")
    ai_token: str = Field(default="", alias="TIMEWEB_AI_TOKEN")
    ai_base_url: str = Field(
        default="https://api.timeweb.ai/v1", alias="EVENTS_AI_BASE_URL"
    )
    # Модель должна читать картинки: сканы уходят изображениями.
    ai_model: str = Field(default="dashscope/qwen3.8-flash", alias="EVENTS_AI_MODEL")
    # Сотня участников в JSON — несколько тысяч токенов ответа.
    ai_max_output_tokens: int = Field(
        default=16000, ge=256, alias="EVENTS_AI_MAX_OUTPUT_TOKENS"
    )
    # Шлюз и edge держат запрос 180 секунд, а в них ещё загрузка файла.
    ai_timeout_seconds: float = Field(default=90.0, gt=0, alias="EVENTS_AI_TIMEOUT_SECONDS")
    # Сколько страниц служебной записки показывать нейросети.
    ai_max_pages: int = Field(default=6, ge=1, le=30, alias="EVENTS_AI_MAX_PAGES")
    ai_render_dpi: int = Field(default=200, ge=72, le=400, alias="EVENTS_AI_RENDER_DPI")

    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")
    bot_service_url: str = Field(default='http://bot-service:8020',alias='BOT_SERVICE_INTERNAL_URL')
    notify_profile_id: int = Field(default=0,alias='EVENTS_NOTIFY_PROFILE_ID')
    notify_channels: str = Field(default='max,telegram',alias='EVENTS_NOTIFY_CHANNELS')
    reconcile_on_read: bool = Field(default=False,alias='EVENTS_RECONCILE_ON_READ')

    @model_validator(mode="after")
    def cap_card_upload_size(self) -> "Settings":
        self.max_upload_bytes = min(self.max_upload_bytes, 40 * 1024 * 1024)
        return self

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.app_env.strip().lower() in {"prod", "production"}:
            if not self.internal_service_token.strip():
                raise ValueError("INTERNAL_SERVICE_TOKEN must be set in production")
        return self


def _settings_cache_key() -> tuple[str | None, ...]:
    return tuple(
        os.getenv(name)
        for name in (
            "DATABASE_URL",
            "APP_ENV",
            "EVENTS_DB_SCHEMA",
            "USERS_SERVICE_INTERNAL_URL",
            "FILES_SERVICE_INTERNAL_URL",
            "LOGS_SERVICE_INTERNAL_URL",
            "EVENTS_UPSTREAM_TIMEOUT_SECONDS",
            "EVENTS_UPLOAD_TIMEOUT_SECONDS",
            "EVENTS_MAX_UPLOAD_BYTES",
            "EVENTS_ACADEMIC_YEAR_START_MONTH",
            "EVENTS_DOCUMENT_GRACE_DAYS",
            "EVENTS_PUBLIC_BASE_URL",
            "EVENTS_CLOUD_FOLDERS_ENABLED",
            "EVENTS_CLOUD_DOCUMENTS_ENABLED",
            "EVENTS_CLOUD_MEMO_FOLDER",
            "EVENTS_CLOUD_ORDER_FOLDER",
            "EVENTS_AI_ENABLED",
            "TIMEWEB_AI_TOKEN",
            "EVENTS_AI_BASE_URL",
            "EVENTS_AI_MODEL",
            "EVENTS_AI_MAX_OUTPUT_TOKENS",
            "EVENTS_AI_TIMEOUT_SECONDS",
            "EVENTS_AI_MAX_PAGES",
            "EVENTS_AI_RENDER_DPI",
            "INTERNAL_SERVICE_TOKEN",
            "PROACTIVE_SERVICE_INTERNAL_URL",
            "BOT_SERVICE_INTERNAL_URL",
            "EVENTS_NOTIFY_PROFILE_ID",
            "EVENTS_NOTIFY_CHANNELS",
            "EVENTS_RECONCILE_ON_READ",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
