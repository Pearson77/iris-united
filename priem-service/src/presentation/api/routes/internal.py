from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from application.services.bot_application_service import BotApplicationService
from presentation.api.dependencies import (
    get_bot_application_service,
    require_internal_token,
)

router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
    include_in_schema=False,
)


class Target(BaseModel):
    user_id: int | None = None
    chat_id: str | None = None


class BotCommandRequest(BaseModel):
    command: str
    target: Target = Target()


@router.post("/bot-commands")
def bot_command(
    body: BotCommandRequest,
    service: BotApplicationService = Depends(get_bot_application_service),
) -> dict[str, object]:
    return service.handle_webhook(
        body.command, chat_id=body.target.chat_id, user_id=body.target.user_id
    )
