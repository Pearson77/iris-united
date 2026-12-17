"""Dedicated persistent callback cleanup/award worker (no broadcast queue contention)."""
import asyncio
import logging
from src.config import get_settings
from src.observability import setup_logging
from src.repositories.storage import Storage
from src.services.callback_replies import CallbackReplyService
from src.services.channels import ChannelRegistry
from src.services.max_client import MaxClient
from src.services.telegram_client import TelegramClient
from src.services.proactive_client import ProactiveClient

async def main():
    setup_logging("sender-callback-worker")
    settings = get_settings()
    storage = Storage(settings)
    maximum = MaxClient.from_settings(settings)
    telegram = TelegramClient.from_settings(settings) if settings.telegram_enabled else None
    channels = ChannelRegistry.build(maximum, telegram)
    try:
        while True:
            try:
                async with storage.database.session() as session:
                    await CallbackReplyService(session, channels, ProactiveClient.from_settings(settings)).tick()
            except Exception:
                logging.getLogger(__name__).exception("Callback worker tick failed")
            await asyncio.sleep(10)
    finally:
        await maximum.close()
        if telegram:
            await telegram.close()
        await storage.close()

if __name__ == "__main__":
    asyncio.run(main())
