# RabbitMQ и события аудита

RabbitMQ используется как брокер прикладных событий между сервисами и
`logs-service`. Raw-логи через него не передаются: они пишутся в Docker stdout
и просматриваются через Dozzle.

## Контракт

| Routing key | Переменная | Таблица logs-service | Содержимое |
|---|---|---|---|
| `audit.actions` | `RABBITMQ_ROUTING_KEY_ACTIONS` | `logs.action_logs` | действия пользователей |
| `bot.hooks` | `RABBITMQ_ROUTING_KEY_HOOKS` | `logs.webhook_events` | входящие апдейты MAX и Telegram |

Все publisher’ы используют topic exchange `iris.events`, заданный через
`RABBITMQ_EXCHANGE`. Consumer объявляет durable очередь
`logs-service.events` и привязывает к ней оба routing key.

Обязательные поля действия: `service`, `created_at`, `actor_type`,
`actor_id`, `actor_name`, `action`. Обязательные поля хука:
`service`, `received_at`, `update_type`, `update_key`,
`signature_valid`.

## Надёжность

- exchange и очередь durable;
- сообщения persistent;
- publisher confirms включены;
- consumer подтверждает сообщение только после commit PostgreSQL;
- ошибка БД возвращает batch в очередь;
- некорректный JSON попадает в `logs-service.events.dead`;
- publisher не блокирует HTTP-поток и использует ограниченную локальную очередь.

## Локальная инфраструктура

```bash
docker compose exec rabbitmq rabbitmq-diagnostics -q ping
docker compose exec rabbitmq rabbitmqctl list_queues name messages_ready messages_unacknowledged consumers
docker compose exec rabbitmq rabbitmqctl list_bindings source_name destination_name routing_key
```

AMQP доступен внутри сети по `rabbitmq:5672`. Management UI локально
публикуется на `127.0.0.1:15672`.

При пустом аудите проверяйте по цепочке: publisher пишет ошибки в stdout →
RabbitMQ доступен → exchange/bindings совпадают → в очереди есть consumer →
logs-consumer может записать batch в PostgreSQL.
