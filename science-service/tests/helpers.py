from __future__ import annotations

import asyncio
import os

from src.config import get_settings
from src.core.database import Database
from src.services import jobs as job_queue
from src.worker import process_one


def run_worker(sources, users, *, enqueue: list[tuple[str, dict]] | None = None) -> int:
    """Ставит задания (если нужно) и прогоняет воркер, пока очередь не опустеет.

    Отдельный `Database` и свой цикл событий: так же, как в проде воркер --
    отдельный процесс рядом с API.
    """

    async def go() -> int:
        database = Database(os.environ["DATABASE_URL"])
        try:
            if enqueue:
                async with database.session() as session:
                    for kind, params in enqueue:
                        await job_queue.enqueue(session, kind, params)
            processed = 0
            while await process_one(database, sources, users, get_settings()):
                processed += 1
            return processed
        finally:
            await database.dispose()

    return asyncio.run(go())
