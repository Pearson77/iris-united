
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.config import Settings
from src.db.models import SCHEMA, Base
from src.repositories.webhook_config_repository import WebhookConfigRepository
from src.services.webhook_service import (
    DEFAULT_UPDATE_TYPES,
    WebhookAdminService,
    WebhookSettings,
)


class FakeDatabase:

    def __init__(self, engine):
        self.engine = engine
        self._factory = async_sessionmaker(engine, expire_on_commit=False)

    def session(self):
        database = self

        class _Ctx:
            async def __aenter__(self):
                self.session = database._factory()
                return self.session

            async def __aexit__(self, exc_type, exc, tb):
                if exc_type is None:
                    await self.session.commit()
                else:
                    await self.session.rollback()
                await self.session.close()

        return _Ctx()


@pytest_asyncio.fixture
async def database():
    engine = create_async_engine("sqlite+aiosqlite://").execution_options(
        schema_translate_map={SCHEMA: None}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield FakeDatabase(engine)
    await engine.dispose()


def _settings(**overrides) -> Settings:
    base = {"MAX_WEBHOOK_SECRET": "max-env", "TELEGRAM_WEBHOOK_SECRET": "tg-env"}
    base.update(overrides)
    return Settings(**base)


@pytest.mark.asyncio
async def test_without_a_database_the_environment_is_the_source():
    settings = WebhookSettings(_settings(), None)
    await settings.reload()

    assert settings.signature_ok(CHANNEL_MAX, "max-env") is True
    assert settings.signature_ok(CHANNEL_MAX, "nope") is False
    assert settings.signature_ok(CHANNEL_TELEGRAM, "tg-env") is True


@pytest.mark.asyncio
async def test_an_empty_secret_fails_closed():
    settings = WebhookSettings(
        _settings(MAX_WEBHOOK_SECRET="", TELEGRAM_WEBHOOK_SECRET=""), None
    )
    await settings.reload()

    assert settings.signature_ok(CHANNEL_MAX, None) is False
    assert settings.signature_ok(CHANNEL_TELEGRAM, "anything") is False


@pytest.mark.asyncio
async def test_first_load_seeds_the_rows_from_the_environment(database):
    settings = WebhookSettings(_settings(), database)
    await settings.reload()

    async with database.session() as session:
        rows = {
            row.channel: row
            for row in await WebhookConfigRepository(session).list_all()
        }

    assert set(rows) == {CHANNEL_MAX, CHANNEL_TELEGRAM}
    assert rows[CHANNEL_MAX].secret == "max-env"
    assert rows[CHANNEL_TELEGRAM].secret == "tg-env"
    assert rows[CHANNEL_TELEGRAM].update_types == list(
        DEFAULT_UPDATE_TYPES[CHANNEL_TELEGRAM]
    )


@pytest.mark.asyncio
async def test_saving_a_new_secret_takes_effect_immediately(database):
    settings = WebhookSettings(_settings(), database)
    await settings.reload()
    admin = WebhookAdminService(settings)

    await admin.save(
        CHANNEL_TELEGRAM,
        {"url": "https://example.ru/api/bot/webhook/telegram", "secret": "rotated"},
    )

    assert settings.signature_ok(CHANNEL_TELEGRAM, "rotated") is True

    assert settings.signature_ok(CHANNEL_TELEGRAM, "tg-env") is False
    assert (
        settings.get(CHANNEL_TELEGRAM).url
        == "https://example.ru/api/bot/webhook/telegram"
    )


@pytest.mark.asyncio
async def test_the_stored_row_wins_over_the_environment(database):
    settings = WebhookSettings(_settings(), database)
    await settings.reload()
    await WebhookAdminService(settings).save(CHANNEL_MAX, {"secret": "from-db"})

    reloaded = WebhookSettings(_settings(), database)
    await reloaded.reload()
    assert reloaded.signature_ok(CHANNEL_MAX, "from-db") is True
    assert reloaded.signature_ok(CHANNEL_MAX, "max-env") is False


@pytest.mark.asyncio
async def test_the_public_shape_never_carries_the_secret(database):
    settings = WebhookSettings(_settings(), database)
    await settings.reload()

    public = settings.get(CHANNEL_MAX).public()
    assert public["secret_set"] is True
    assert "secret" not in public


@pytest.mark.asyncio
async def test_registration_failure_is_recorded_and_re_raised(database):
    class ExplodingClient:
        async def set_webhook(self, *_args, **_kwargs):
            raise RuntimeError("Telegram said no")

    settings = WebhookSettings(_settings(), database)
    await settings.reload()
    admin = WebhookAdminService(settings, telegram_client=ExplodingClient())
    await admin.save(
        CHANNEL_TELEGRAM, {"url": "https://example.ru/api/bot/webhook/telegram"}
    )

    with pytest.raises(RuntimeError):
        await admin.register(CHANNEL_TELEGRAM)

    config = settings.get(CHANNEL_TELEGRAM)
    assert config.last_status == "error"
    assert "Telegram said no" in config.last_error


@pytest.mark.asyncio
async def test_registration_without_a_url_is_refused(database):
    settings = WebhookSettings(_settings(), database)
    await settings.reload()

    with pytest.raises(ValueError):
        await WebhookAdminService(settings).register(CHANNEL_MAX)


@pytest.mark.asyncio
async def test_registration_without_a_secret_is_refused(database):
    settings = WebhookSettings(_settings(MAX_WEBHOOK_SECRET=""), database)
    await settings.reload()
    await WebhookAdminService(settings).save(
        CHANNEL_MAX, {"url": "https://example.ru/api/bot/webhook"}
    )

    with pytest.raises(ValueError, match="секрет"):
        await WebhookAdminService(settings).register(CHANNEL_MAX)


@pytest.mark.asyncio
async def test_new_update_types_are_added_to_an_already_saved_subscription(database):
    """Расширение константы в коде обязано доходить до сохранённой подписки.

    Строка вебхука пережила выкат, в котором bot-service научился разбирать события
    беседы. Без дописывания новых типов подписка у MAX осталась бы на прежнем
    наборе, и `bot_added` не пришёл бы никогда.
    """
    async with database.session() as session:
        repo = WebhookConfigRepository(session)
        await repo.ensure(
            CHANNEL_MAX,
            secret="max-env",
            update_types=["message_created", "custom_choice"],
        )

    settings = WebhookSettings(_settings(), database)
    await settings.reload()

    stored = settings.get(CHANNEL_MAX).update_types
    assert "bot_added" in stored and "bot_removed" in stored
    # Ручной выбор администратора не затирается.
    assert "custom_choice" in stored
    assert stored.index("message_created") < stored.index("bot_added")
