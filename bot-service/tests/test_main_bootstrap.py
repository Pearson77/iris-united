from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from src import main


@pytest.mark.asyncio
async def test_bootstrap_only_reads_bot_identities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[str] = []

    class MaxClientStub:
        async def get_me(self) -> dict[str, str]:
            return {"username": "iris_max"}

        async def edit_my_info(self, **_kwargs: object) -> None:
            writes.append("max_profile")

        async def set_my_commands(self, _commands: object) -> None:
            writes.append("max_commands")

    class TelegramClientStub:
        configured = True

        async def get_me(self) -> dict[str, str]:
            return {"username": "iris_tg"}

        async def close(self) -> None:
            return None

        async def set_my_commands(self, _commands: object) -> None:
            writes.append("telegram_commands")

        async def set_my_profile(self, **_kwargs: object) -> None:
            writes.append("telegram_profile")

    app = FastAPI()
    app.state.max_client = MaxClientStub()
    app.state.telegram_client = TelegramClientStub()
    monkeypatch.setattr(
        main, "get_settings", lambda: SimpleNamespace(max_bot_token="token")
    )

    await main._bootstrap_bots(app)

    assert app.state.max_bot_username == "iris_max"
    assert app.state.telegram_bot_username == "iris_tg"
    assert writes == []


@pytest.mark.asyncio
async def test_telegram_bootstrap_retries_temporary_network_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    waits: list[float] = []
    resets = 0

    async def operation() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError("network is not ready")
        return "ready"

    async def sleep(delay: float) -> None:
        waits.append(delay)

    async def reset_connection() -> None:
        nonlocal resets
        resets += 1

    monkeypatch.setattr(main.asyncio, "sleep", sleep)

    result = await main._retry_telegram_bootstrap(
        "Telegram test",
        operation,
        reset_connection=reset_connection,
        attempts=3,
        retry_seconds=5,
    )

    assert result == "ready"
    assert calls == 3
    assert waits == [5, 5]
    assert resets == 2


@pytest.mark.asyncio
async def test_telegram_bootstrap_does_not_retry_permanent_api_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    async def operation() -> None:
        nonlocal calls
        calls += 1
        raise ValueError("invalid bot configuration")

    async def unexpected_sleep(_delay: float) -> None:
        pytest.fail("permanent errors must not be retried")

    monkeypatch.setattr(main.asyncio, "sleep", unexpected_sleep)

    with pytest.raises(ValueError, match="invalid bot configuration"):
        await main._retry_telegram_bootstrap(
            "Telegram test", operation, attempts=12, retry_seconds=5
        )

    assert calls == 1


@pytest.mark.asyncio
async def test_telegram_bootstrap_raises_last_network_error_after_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    waits: list[float] = []

    async def operation() -> None:
        nonlocal calls
        calls += 1
        raise OSError(f"network failure {calls}")

    async def sleep(delay: float) -> None:
        waits.append(delay)

    monkeypatch.setattr(main.asyncio, "sleep", sleep)

    with pytest.raises(OSError, match="network failure 3"):
        await main._retry_telegram_bootstrap(
            "Telegram test", operation, attempts=3, retry_seconds=5
        )

    assert calls == 3
    assert waits == [5, 5]
