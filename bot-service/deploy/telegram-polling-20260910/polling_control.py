"""Explicit transport maintenance; run inside the existing bot container."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time
import httpx
from sqlalchemy import text
from src.config import get_settings
from src.core.database import Database

BACKUP = Path('/tmp/irip_telegram_polling_20260910_before.json')
RESULT = Path('/tmp/irip_telegram_polling_20260910_result.json')


def save_private(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as file:
        json.dump(value, file, ensure_ascii=False, default=str)
        file.flush()
        os.fsync(file.fileno())


async def main(mode):
    settings = get_settings()
    database = Database(settings.database_url)
    headers = {'X-User-Permissions': 'bots.manage.global',
               'X-User-Name': 'Codex maintenance (user authorized direct Telegram transport repair)'}
    if settings.internal_service_token:
        headers['X-Internal-Token'] = settings.internal_service_token

    async def rows():
        async with database.engine.connect() as conn:
            await conn.execute(text('SET TRANSACTION READ ONLY'))
            result = await conn.execute(text('SELECT row_to_json(c) FROM bot.webhook_configs c ORDER BY channel'))
            return list(result.scalars())

    try:
        async with httpx.AsyncClient(base_url='http://127.0.0.1:8020', headers=headers, timeout=60) as client:
            async def api(method, path, body=None):
                response = await client.request(method, path, json=body)
                response.raise_for_status()
                return response.json()

            current = await rows()
            remote = (await api('GET', '/webhooks/telegram/remote'))['remote']
            live = await api('GET', '/webhooks')
            assert not live.get('storage_error'), 'Configuration storage is not healthy'
            tg = next(c for c in current if c['channel'] == 'telegram')
            if mode == '--snapshot':
                assert not BACKUP.exists(), 'Do not overwrite the original rollback snapshot'
                assert tg['url'] == remote['url'] and remote['url'].startswith('https://script.google.com/'), 'Unexpected existing route'
                save_private(BACKUP, {'at': time.time(), 'configs': current, 'remote': remote})
                print(json.dumps({'status': 'rollback_snapshot_saved', 'pending_updates': remote['pending_update_count']}))
                return

            before = json.loads(BACKUP.read_text(encoding='utf-8'))
            previous = next(c for c in before['configs'] if c['channel'] == 'telegram')
            max_before = next(c for c in before['configs'] if c['channel'] == 'max')
            assert next(c for c in current if c['channel'] == 'max') == max_before, 'MAX configuration changed; review required'
            if mode == '--activate':
                assert current == before['configs'], 'Configuration changed since snapshot'
                assert remote['url'] == previous['url'], 'Remote webhook changed since snapshot'
                await api('DELETE', '/webhooks/telegram')  # Client uses drop_pending_updates=False.
                await api('PUT', '/webhooks/telegram', {'url': ''})
                expected_url = ''
            elif mode == '--restore-after-poller-stopped':
                assert remote['url'] in ('', previous['url']), 'Unexpected remote route; do not overwrite it'
                assert tg['url'] in ('', previous['url']), 'Unexpected local route; do not overwrite it'
                await api('PUT', '/webhooks/telegram', {k: previous[k] for k in ('url', 'secret', 'update_types')})
                await api('POST', '/webhooks/telegram/register')
                expected_url = previous['url']
            else:
                raise ValueError('Explicit maintenance mode is required')
            after = await rows()
            remote_after = (await api('GET', '/webhooks/telegram/remote'))['remote']
            assert remote_after['url'] == expected_url, 'Remote route does not match requested state'
            assert next(c for c in after if c['channel'] == 'max') == max_before, 'MAX configuration comparison failed'
            tg_after = next(c for c in after if c['channel'] == 'telegram')
            assert tg_after['secret'] == previous['secret'], 'Verification secret changed unexpectedly'
            result = {'at': time.time(), 'mode': mode, 'remote_url': remote_after['url'],
                      'pending_updates': remote_after['pending_update_count'],
                      'last_error': remote_after['last_error_message'],
                      'max_unchanged': True, 'verification_secret_unchanged': True,
                      'drop_pending_updates': False}
            save_private(RESULT, result)
            print(json.dumps(result))
    finally:
        await database.dispose()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Explicit mode is required')
    try:
        asyncio.run(main(sys.argv[1]))
    except Exception as exc:
        print(json.dumps({'status': 'maintenance_failed', 'error_type': type(exc).__name__}))
        sys.exit(1)
