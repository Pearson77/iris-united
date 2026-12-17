# Наблюдаемость и аудит

В ИРИС два независимых контура: операционная диагностика и продуктовый аудит.

## Операционная диагностика

Все API и worker-процессы пишут однострочный JSON в stdout. Dozzle читает
Docker logs напрямую и используется для поиска ошибок по контейнеру. Beszel
показывает текущую и компактную историческую нагрузку хоста и контейнеров.

Raw-логи:

- не публикуются в RabbitMQ;
- не сохраняются в PostgreSQL logs-service;
- не доступны через frontend или прикладной API;
- проходят маскирование секретов до записи в stdout;
- хранятся только в пределах ротации Docker logs.

Основные поля: `timestamp`, `level`, `service`, `instance`, `logger`, `message`
и `request_id`. Access-записи дополнительно содержат объект `http` с клиентом,
методом, путём, версией протокола и статусом ответа; записи WARNING и выше —
объект `source` с модулем, функцией и строкой. Access для путей, оканчивающихся
на `/health` и `/verify`, понижается до DEBUG, поэтому при штатном INFO не
засоряет журнал, но остаётся доступным для диагностики. Отдельного хранилища
метрик и raw-логов нет; приложения не экспортируют `/metrics`.

Dozzle доступен по `https://irip24.ru/dozzle/` и защищён HTTP Basic Auth на
edge. Beszel доступен по `https://irip24.ru/beszel/` и использует только
собственную аутентификацию. Порты контейнеров привязаны к loopback VPS.

## Аудит и хуки ботов

События, необходимые продукту, публикуются через RabbitMQ:

```mermaid
flowchart LR
    S["Сервисы"] -->|"audit.actions / bot.hooks"| R[("RabbitMQ<br/>iris.events")]
    R --> Q[("logs-service.events")]
    Q --> C["logs-consumer"]
    C --> P[("PostgreSQL logs")]
    P --> A["/api/logs/action-logs<br/>/api/logs/bot-hooks"]
```

| Routing key | Таблица | Назначение |
|---|---|---|
| `audit.actions` | `action_logs` | кто и какое действие выполнил |
| `bot.hooks` | `webhook_events` | входящие MAX/Telegram updates |

Exchange и очередь durable, сообщения persistent. Consumer подтверждает
сообщение только после commit PostgreSQL; некорректные сообщения попадают в
`logs-service.events.dead`.

## Доступ

| Frontend/API | Право |
|---|---|
| журнал действий | `audit.actions.view.global` |
| хуки ботов | `audit.bot_hooks.view.global` |

Endpoint и страница системных raw-логов удалены. Операционные raw-логи смотрят
в Dozzle; долгосрочным доказательством действий остаётся только аудит в
logs-service.

## Диагностика

Пустой аудит проверяется по цепочке:

1. publisher пишет ошибки доставки в stdout;
2. `rabbitmq-diagnostics -q ping` проходит;
3. exchange, bindings и routing keys совпадают;
4. у `logs-service.events` есть consumer;
5. logs-consumer может записать batch в PostgreSQL.

Пустой Dozzle проверяется отдельно: JSON stdout → Docker logging driver →
доступ Dozzle к read-only Docker socket. Состояние RabbitMQ на этот контур не
влияет.
