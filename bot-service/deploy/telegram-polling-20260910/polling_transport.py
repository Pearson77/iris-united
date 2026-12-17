"""Telegram -> existing IRIP24 handler, using outbound long polling.

Does not create/delete webhooks, send messages, or implement bot business logic.
Updates are durably queued before forwarding; offsets advance only on HTTP 200.
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import time


def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    if os.name != 'nt':
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Inbox:
    def __init__(self, directory):
        self.root = Path(directory)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state_file = self.root / 'offset.json'
        self.next_offset = None
        if self.state_file.exists():
            self.next_offset = json.loads(self.state_file.read_text(encoding='utf-8'))['next_offset']
            if type(self.next_offset) is not int or self.next_offset < 0:
                raise ValueError('Invalid saved offset')

    def enqueue(self, updates):
        for update in updates:
            uid = update.get('update_id')
            if type(uid) is not int or uid < 0:
                raise ValueError('Invalid update ID')
            if self.next_offset is not None and uid < self.next_offset:
                continue
            path = self.root / f'update-{uid}.json'
            if path.exists():
                if json.loads(path.read_text(encoding='utf-8')) != update:
                    raise ValueError('Conflicting payload for queued update')
            else:
                atomic_json(path, update)

    def pending(self):
        pending = []
        for path in self.root.glob('update-*.json'):
            uid = int(path.stem.removeprefix('update-'))
            if self.next_offset is not None and uid < self.next_offset:
                path.unlink()
                continue
            payload = json.loads(path.read_text(encoding='utf-8'))
            if payload.get('update_id') != uid:
                raise ValueError('Corrupt durable update')
            pending.append((uid, payload))
        return sorted(pending)

    def acknowledge(self, uid):
        first = self.pending()
        if not first or first[0][0] != uid:
            raise ValueError('Cannot acknowledge out of order')
        atomic_json(self.state_file, {'next_offset': uid + 1})
        self.next_offset = uid + 1
        (self.root / f'update-{uid}.json').unlink()


async def deliver_pending(inbox, forward, progress):
    for uid, payload in inbox.pending():
        progress('forwarding', update_id=uid)
        await forward(payload)
        inbox.acknowledge(uid)
        progress('delivered', update_id=uid)


def serialize_update(update):
    # Telegram uses "from", while aiogram names the Python attribute "from_user".
    # LinkPreviewOptions contains aiogram Default sentinels even in received
    # messages. The official converter removes these non-wire SDK defaults.
    from aiogram.utils.serialization import deserialize_telegram_object_to_python
    return deserialize_telegram_object_to_python(
        update.model_dump(mode='python', by_alias=True, exclude_none=True),
        include_api_method_name=False,
    )


def healthcheck(directory):
    path = Path(directory) / 'health.json'
    health = json.loads(path.read_text(encoding='utf-8'))
    return (time.time() - health['at'] < 120
            and health['status'] in {'waiting_webhook', 'ready', 'polling', 'forwarding', 'delivered'})


async def run(directory):
    import fcntl
    import httpx
    from aiogram.exceptions import TelegramConflictError
    from sqlalchemy import text
    from src.config import get_settings
    from src.core.database import Database
    from src.channels.telegram.client import TelegramClient

    inbox = Inbox(directory)
    lock = open(inbox.root / 'poller.lock', 'a')
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    settings = get_settings()
    telegram = TelegramClient.from_settings(settings)
    database = Database(settings.database_url)
    secret = None
    started = time.time()
    last_poll_success = None
    last_delivery = None

    def progress(status, **fields):
        nonlocal last_delivery, last_poll_success
        if status == 'delivered':
            last_delivery = time.time()
        if status == 'polling':
            last_poll_success = time.time()
        state = {'status': status, 'at': time.time(), 'started_at': started,
                 'next_offset': inbox.next_offset, 'last_delivery_at': last_delivery,
                 'last_poll_at': last_poll_success, **fields}
        atomic_json(inbox.root / 'health.json', state)
        if status != 'polling':
            print(json.dumps(state), flush=True)

    async def refresh_secret():
        nonlocal secret
        async with database.engine.connect() as conn:
            await conn.execute(text('SET TRANSACTION READ ONLY'))
            result = await conn.execute(text("SELECT secret FROM bot.webhook_configs WHERE channel='telegram'"))
            secret = result.scalar_one()
        if not secret:
            raise ValueError('Webhook verification secret is absent')

    try:
        bot = telegram._require_bot()
        me = await bot.get_me(request_timeout=40)
        if me.id != 7026602970 or me.username != 'Nano_IPTIP_bot':
            raise ValueError('Unexpected bot identity')
        await refresh_secret()
        async with httpx.AsyncClient(timeout=90, follow_redirects=False) as http:
            target = 'http://bot-service:8020/webhook/telegram'

            async def forward(payload):
                response = await http.post(target, headers={'X-Telegram-Bot-Api-Secret-Token': secret}, json=payload)
                if response.status_code == 403:
                    await refresh_secret()
                    raise RuntimeError('Refresh verification secret; retry queued event')
                if response.status_code != 200 or response.json().get('status') != 'ok':
                    raise RuntimeError(f'Handler did not accept update: HTTP {response.status_code}')

            # No user message or callback: checks the existing local handler only.
            await forward({'update_id': -int(time.time())})
            progress('ready')
            failures = 0
            while True:
                try:
                    remote = await telegram.get_webhook_info()
                    if remote['url']:
                        # Never compete with, delete, or overwrite an operator's webhook.
                        progress('waiting_webhook')
                        await asyncio.sleep(10)
                        continue
                    await deliver_pending(inbox, forward, progress)
                    progress('polling')
                    updates = await bot.get_updates(offset=inbox.next_offset, limit=50, timeout=25,
                                                    allowed_updates=['message', 'callback_query'], request_timeout=45)
                    # Save the entire fetched batch before handling its first item.
                    inbox.enqueue([serialize_update(u) for u in updates])
                    await deliver_pending(inbox, forward, progress)
                    progress('polling')
                    failures = 0
                except asyncio.CancelledError:
                    raise
                except TelegramConflictError:
                    progress('error', error_type='TelegramConflictError')
                    await asyncio.sleep(15)
                except Exception as exc:
                    failures += 1
                    # Exception strings can contain API URLs with credentials; omit them.
                    progress('error', error_type=type(exc).__name__, failures=failures)
                    await asyncio.sleep(min(30, 2 ** min(failures, 5)))
    finally:
        await telegram.close()
        await database.dispose()
        lock.close()


if __name__ == '__main__':
    state_dir = os.environ.get('IRIP_TELEGRAM_POLL_STATE', '/state')
    if '--healthcheck' in sys.argv:
        try:
            sys.exit(0 if healthcheck(state_dir) else 1)
        except Exception:
            sys.exit(1)
    try:
        asyncio.run(run(state_dir))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(json.dumps({'status': 'startup_error', 'error_type': type(exc).__name__}), flush=True)
        sys.exit(1)
