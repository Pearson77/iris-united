
from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher
from aiogram.types import Update

from src.channels.telegram.handlers import build_router
from src.config import Settings
from src.routing import InternalRouter

logger = logging.getLogger(__name__)


def build_dispatcher(internal_router: InternalRouter, settings: Settings) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router(internal_router, settings))
    return dispatcher


async def feed_update(bot: Bot, dispatcher: Dispatcher, payload: dict) -> None:
    update = Update.model_validate(payload, context={"bot": bot})
    await dispatcher.feed_update(bot, update)
