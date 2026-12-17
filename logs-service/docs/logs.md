# logs-service — аудит и хуки ботов

`logs-service` хранит только прикладные события, которые нужны интерфейсу и
расследованиям:

- аудит действий пользователей;
- входящие хуки MAX и Telegram.

Операционные raw-логи сервисов в PostgreSQL не сохраняются и через RabbitMQ не
передаются. Каждый процесс пишет структурированный JSON в stdout, а просмотр
Docker logs выполняется через Dozzle.

Порт сервиса — `8030`, публичный namespace gateway — `/api/logs`, схема
PostgreSQL — `logs`.

## Поток событий

```mermaid
flowchart LR
    S["Прикладные сервисы"] -->|"persistent events"| R[("RabbitMQ<br/>iris.events")]
    R -->|"audit.actions<br/>bot.hooks"| C["logs-consumer"]
    C --> P[("PostgreSQL<br/>logs")]
    P --> A["logs-service API"]
    S -->|"JSON stdout"| D["Docker logs"]
    D --> DZ["Dozzle"]
```

RabbitMQ topology создаёт `logs-consumer`:

| Объект | Значение |
|---|---|
| topic exchange | `iris.events` |
| durable queue | `logs-service.events` |
| routing keys | `audit.actions`, `bot.hooks` |
| dead-letter exchange | `iris.events.dlx` |
| dead-letter queue | `logs-service.events.dead` |

Publisher использует persistent messages и publisher confirms. Публикация не
блокирует HTTP-запрос: событие сначала попадает в ограниченную локальную очередь
процесса, затем фоновый поток доставляет его в RabbitMQ с повторными попытками.
Переполнение локальной очереди или исчерпание попыток явно пишется в stdout.

## Таблицы

| Таблица | Routing key | Содержимое |
|---|---|---|
| `action_logs` | `audit.actions` | субъект, действие, объект, краткое описание и details |
| `webhook_events` | `bot.hooks` | канал бота, тип/update key, проверка подписи и payload |

Миграция `0002_drop_raw_logs` удаляет прежнюю таблицу `raw_logs`.

## API

Публичные запросы проходят только через api-gateway:

| Endpoint | Право |
|---|---|
| `GET /api/logs/action-logs` | `audit.actions.view.global` |
| `GET /api/logs/bot-hooks` | `audit.bot_hooks.view.global` |
| `GET /api/logs/health` | публичный health |

`system.admin` удовлетворяет обеим проверкам. Пользователь только с
`audit.actions.view.global` видит в журнале действий sender-service; полный
межсервисный аудит доступен с `audit.bot_hooks.view.global` или
`system.admin`.

Технические события автоматической синхронизации источников (`sync_source` и
`sync_source_failed` с инициатором `system`) исключаются из выдачи журнала и его
`total`; ручной запуск остаётся обычным действием пользователя.

Endpoint `/system-logs` удалён. Raw-логи смотрятся в Dozzle.

## Конфигурация

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `DATABASE_URL` | — | PostgreSQL logs-service |
| `LOGS_DB_SCHEMA` | `logs` | схема БД |
| `RABBITMQ_URL` | — | AMQP URL |
| `RABBITMQ_EXCHANGE` | `iris.events` | topic exchange |
| `RABBITMQ_QUEUE` | `logs-service.events` | durable очередь consumer |
| `RABBITMQ_ROUTING_KEY_ACTIONS` | `audit.actions` | аудит |
| `RABBITMQ_ROUTING_KEY_HOOKS` | `bot.hooks` | хуки ботов |

Значения exchange и routing keys должны совпадать у всех publisher’ов и
logs-service.

## Локальный запуск

```bash
docker compose up --build
```

Compose поднимает RabbitMQ, API и отдельный `logs-consumer`. В production
локальный RabbitMQ отключается overlay-файлом: сервисы подключаются к общему
`rabbitmq` из `iris-infra` по сети `iris`.
