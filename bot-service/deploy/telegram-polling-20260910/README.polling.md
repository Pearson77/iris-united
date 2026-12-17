# Telegram polling deployment, 2026-09-10

Production: `/home/run/bot-service/deploy/telegram-polling-20260910/` on `iris`.
Compose project: `irip24-telegram-polling`; container: `irip24-telegram-poller`.
No changes to the primary bot-service or sender-service image/code.

`polling_transport.py` receives Telegram updates through the existing outbound
proxy and forwards them to the existing internal webhook handler. `compose.polling.yaml`
pins the existing image and provides automatic restart, private durable state,
read-only code and a health check.

Test in the same pinned image, without network access:

```sh
docker run --rm --network none --read-only --tmpfs /tmp \
  --mount type=bind,src=/home/run/bot-service/deploy/telegram-polling-20260910,dst=/tests,readonly \
  -e PYTHONDONTWRITEBYTECODE=1 -w /tests --entrypoint python \
  sha256:d887fba5e4af2ce70ea46c61e8c5df18b3a3455af010d58c126dd33568ae1bbd \
  -m unittest test_polling_transport test_polling_aiogram -v
```

Normal start after an intentional stop:

```sh
docker compose -p irip24-telegram-polling \
  -f /home/run/bot-service/deploy/telegram-polling-20260910/compose.polling.yaml up -d
```

The poller never changes Telegram webhook registration. A newly registered webhook
makes it wait, so it does not compete with an operator's transport change.
`waiting_webhook` health means a valid waiting process, not active polling.

Rollback is already prepared and was not needed after successful validation:

```sh
bash /var/backups/irip24/telegram-polling-20260910/rollback_polling.sh --restore-previous-webhook
```

Do not use `check_pending_serialization.py` while the poller is running: it is
a one-time diagnosis tool that calls getUpdates without an offset and must not
compete with the active consumer. Do not run the older `switch_direct.py` or its
rollback against the current transport.

Real click and outgoing configured reply were validated at 21:57:28 MSK:
webhook event 15963, response 1223 for broadcast 215/button 281/Telegram,
dialog event 16887 and auto reply 16888. The user confirmed both Telegram and UI.
Detailed Russian report: `reports/20260910_Telegram_long_polling.md` in the local workspace.
