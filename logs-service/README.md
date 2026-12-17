# logs-service

Сервис хранит аудит действий и хуки ботов. События приходят через RabbitMQ
(`audit.actions` и `bot.hooks`), а `logs-consumer` сохраняет их в
PostgreSQL.

Raw-логи в сервис не отправляются и в его БД не хранятся: структурированный
stdout остаётся в Docker logs и просматривается через Dozzle.

Публичный API доступен только через gateway:

- `/api/logs/action-logs` — аудит;
- `/api/logs/bot-hooks` — хуки ботов;
- `/api/logs/health` — health.

Полная модель, topology RabbitMQ и конфигурация описаны в
[docs/logs.md](docs/logs.md)
