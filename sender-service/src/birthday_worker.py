"""Independent site worker; PostgreSQL owns scheduling and delivery state."""
import asyncio
import logging

from src.config import get_settings
from src.observability import setup_logging
from src.repositories.storage import Storage
from src.services.birthday_queue import BirthdayQueue
from src.services.max_client import MaxClient
from src.services.users_client import UsersClient


async def main():
    setup_logging("sender-birthday-worker")
    settings = get_settings()
    storage = Storage(settings)
    maximum, users = MaxClient.from_settings(settings), UsersClient.from_settings(settings)
    try:
        while True:
            try:
                async with storage.database.session() as session:
                    result = await BirthdayQueue(session, users, maximum,
                        card_path=settings.birthday_card_path, bot_id=settings.birthday_max_bot_id,
                        enabled=settings.birthday_enabled).tick()
                    logging.getLogger(__name__).info("Birthday worker tick: %s", result)
            except Exception:
                logging.getLogger(__name__).exception("Birthday worker tick failed")
            await asyncio.sleep(settings.birthday_tick_seconds)
    finally:
        await maximum.close()
        await users.close()
        await storage.close()


if __name__ == "__main__":
    asyncio.run(main())
