# iris-infra — общая инфраструктура

Репозиторий владеет общей Docker-сетью `iris`, Redis, RabbitMQ, Dozzle и
Beszel. PostgreSQL остаётся standalone на хосте.

## Состав

| Компонент | Образ / endpoint | Назначение |
|---|---|---|
| Redis | `redis:7-alpine` | TaskIQ Redis Streams, расписания и кэши |
| RabbitMQ | `rabbitmq:3.13-management-alpine` | аудит и хуки ботов |
| Dozzle | `127.0.0.1:8082` | live-просмотр Docker logs |
| Beszel Hub | `127.0.0.1:8090` | нагрузка хоста и контейнеров |
| Beszel Agent | Unix socket | сбор данных для Hub |

Локальный compose каждого прикладного сервиса поднимает собственные Redis и/или
RabbitMQ. Production overlay отключает локальные копии и подключает контейнер к
общей внешней сети `iris`.

## RabbitMQ

Брокер доступен прикладным сервисам как `rabbitmq:5672`. Management UI локально
опубликован на `127.0.0.1:15672`.

`logs-consumer` объявляет topology:

- durable topic exchange `iris.events`;
- durable queue `logs-service.events`;
- bindings `audit.actions` и `bot.hooks`;
- dead-letter queue `logs-service.events.dead`.

Данные брокера лежат в named volume `rabbitmq-data`. Удалять его при обычном
деплое нельзя.

## Redis и TaskIQ

TaskIQ использует отдельные Redis Streams `priem:tasks` и `sender:tasks`, а
динамические расписания sender-service — ключи с префиксом `sender:schedules`.
Redis работает с AOF (`appendfsync everysec`) и named volume `redis-data`, поэтому
неподтверждённые задачи и отложенные расписания переживают пересоздание
контейнера. Кэши в тех же базах по-прежнему считаются восстановимыми.

## Логи и нагрузка

Все Python-сервисы пишут однострочный JSON в stdout. Docker json-file ограничен
ротацией `10m × 3`, а Dozzle читает эти логи через read-only Docker socket.
Raw-логи не проходят через RabbitMQ и не сохраняются в PostgreSQL logs-service.
Beszel Agent передаёт Hub сведения о нагрузке хоста и контейнеров.

В RabbitMQ идут только аудит действий и хуки ботов.

## Запуск

```bash
docker compose up -d
docker compose ps
docker compose config --quiet
```

В production используется overlay:

```bash
docker compose -f docker-compose.yaml -f docker-compose.prod.yaml up -d --remove-orphans
```

Dozzle и Beszel публикуются только на loopback и выходят наружу через TLS
reverse proxy. HTTP Basic Auth на edge защищает только Dozzle; Beszel использует
собственную аутентификацию. Инструкция первичной настройки и очистки прежнего
стека находится в `iris-infra/docs/observability.md`.
