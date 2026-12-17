# iris-infra — общая инфраструктура

Репозиторий владеет общей Docker-сетью `iris`, Redis, RabbitMQ, Dozzle и
Beszel. PostgreSQL работает standalone на хосте.

| Компонент | Назначение |
|---|---|
| Redis | TaskIQ Redis Streams, расписания и кэши |
| RabbitMQ | бизнес-аудит и хуки ботов |
| Dozzle | Docker stdout и live-статистика контейнеров |
| Beszel | история нагрузки хоста и контейнеров, алерты |

Redis запускается с AOF (`appendfsync everysec`) и хранит данные в named volume
`redis-data`: TaskIQ Streams и отложенные расписания переживают пересоздание
контейнера. Удалять этот volume при обычном деплое нельзя.

Все контейнеры используют Docker logging driver `json-file` с ротацией
`10m × 3`. Это ограничивает диск, но означает, что Dozzle не является
долговременным архивом логов.

Локальный запуск:

```bash
docker compose up -d
docker compose ps
docker compose exec rabbitmq rabbitmq-diagnostics -q ping
```

Production:

```bash
docker compose -f docker-compose.yaml -f docker-compose.prod.yaml up -d
```

Подробный runbook: [observability.md](observability.md).
