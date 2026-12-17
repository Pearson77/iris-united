"""Read pending updates without confirming or forwarding them; do not print content."""
import asyncio
import json
from aiogram.types import Update
from src.config import get_settings
from src.channels.telegram.client import TelegramClient
from polling_transport import serialize_update


async def main():
    client = TelegramClient.from_settings(get_settings())
    try:
        remote = await client.get_webhook_info()
        assert remote['url'] == '', 'Webhook must be absent; this script never changes it'
        updates = await client._require_bot().get_updates(limit=50, timeout=0, request_timeout=40)
        result = []
        for update in updates:
            value = serialize_update(update)
            wire = json.loads(json.dumps(value))
            recovered = Update.model_validate(wire)
            assert recovered.update_id == update.update_id
            callback = update.callback_query
            if callback:
                assert recovered.callback_query.id == callback.id
                assert recovered.callback_query.from_user.id == callback.from_user.id
                assert recovered.callback_query.data == callback.data
            if update.message:
                assert recovered.message.message_id == update.message.message_id
                assert recovered.message.from_user.id == update.message.from_user.id
                assert recovered.message.text == update.message.text
            result.append({'update_id': update.update_id, 'type': 'callback_query' if callback else 'message',
                           'serialization_valid': True})
        print(json.dumps({'pending_updates': result, 'offset_sent': False, 'forwarded': False}))
    finally:
        await client.close()


asyncio.run(main())
