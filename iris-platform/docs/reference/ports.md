# Порты, имена и образы

## Сервисы

| Сервис | Порт | Публичный префикс | Схема БД | Образ |
|---|---:|---|---|---|
| frontend | 7777 | — | — | `irip24/frontend` |
| api-gateway | 8080 | `/api/gateway`, `/api/docs` | — | `irip24/api-gateway` |
| docs-site | 8002 | `/docs` | — | `nginx:1.27-alpine` |
| priem-service | 8000 | `/api/priem` | `stats` | `irip24/priem-service` |
| sender-service | 8007 | `/api/sender` | `sender` | `irip24/sender-service` |
| users-service | 8010 | `/api/users` | `users` | `irip24/users-service` |
| bot-service | 8020 | `/api/bot` | `bot` | `irip24/bot-service` |
| logs-service | 8030 | `/api/logs` | `logs` | `irip24/logs-service` |
| files-service | 8050 | `/api/files` | `files` | `irip24/files-service` |
| events-service | 8060 | `/api/events` | `events` | `irip24/events-service` |

## Инфраструктура

| Сервис | Порт | Образ | Кто поднимает | Том |
|---|---:|---|---|---|
| PostgreSQL | 5432 | — | **никто**: standalone на хосте | вне Docker |
| Redis | 6379 | `redis:7-alpine` | `iris-infra`; локально — compose сервиса | `redis-data` |
| RabbitMQ | 5672 (AMQP), 15672 (management) | `rabbitmq:3.13-management-alpine` | `iris-infra`; локально — compose сервиса | `rabbitmq-data` |

## Observability

Весь контур поднимает `iris-infra`. Docker не публикует UI во внешнюю сеть:
оба порта слушают только `127.0.0.1`, а наружу выходят через TLS reverse proxy.

| Сервис | Порт | Образ | Том |
|---|---:|---|---|
| Dozzle | 8080 (на хосте 8082) | `amir20/dozzle:v10.6.12` | `dozzle-data` |
| Beszel Hub | 8090 | `henrygd/beszel:0.18.7` | `beszel-data` |
| Beszel Agent | Unix socket | `henrygd/beszel-agent:0.18.7` | `beszel-agent-data` |

Redis делится по базам: `redis://redis:6379/0` — api-gateway и priem-service,
`/1` — sender-service.

!!! important "Контейнера с PostgreSQL нет ни в одном репозитории"
    Имя `postgres` резолвится в адрес Docker-хоста через
    `extra_hosts: "postgres:host-gateway"` — оно есть в каждом сервисе,
    использующем базу.

## Публикация портов на хосте

| Порт | Привязка | Почему |
|---|---|---|
| 7777 | все интерфейсы | точка входа |
| 8080 | `127.0.0.1` | шлюз не публикуется наружу; loopback — для отладки |
| 5432 | — | PostgreSQL хоста, вне Docker |
| 5672, 6379, 15672 | `127.0.0.1` | `iris-infra` локально; prod-оверлей публикацию снимает |
| 8082, 8090 | `127.0.0.1` | TLS reverse proxy; Basic Auth на edge только у Dozzle, у Beszel — собственная |
| 5173 | `127.0.0.1` | Vite dev-сервер |
| 8001 | `127.0.0.1` | mkdocs serve — live-reload документации, только локально |
| 8002 | `127.0.0.1` | `docs-site`: собранный сайт, наружу идёт через edge на `/docs` |

Поднять два сервиса одновременно локально нельзя без переопределения: у каждого
свои redis и rabbitmq, и они столкнутся на 6379 и 5672. Для связки нескольких
сервисов используйте `iris-infra` — см. [«Локальный запуск»](../operations/local.md).

## Процессы

| Имя в compose | Образ | Команда |
|---|---|---|
| `priem-service` | `priem-service` | `python -m main` |
| `priem-worker` | `priem-service` | `taskiq worker workers.taskiq_app:broker workers.tasks --workers=1 --max-async-tasks=1` |
| `priem-scheduler` | `priem-service` | `taskiq scheduler workers.taskiq_app:scheduler workers.tasks` |
| `sender-service` | `sender-service` | `uvicorn src.main:app` |
| `sender-worker` | `sender-service` | `taskiq worker src.taskiq_app:broker src.tasks` |
| `sender-scheduler` | `sender-service` | `taskiq scheduler src.taskiq_app:scheduler src.tasks` |
| `logs-service` | `logs-service` | `uvicorn src.main:app` |
| `events-service` | `events-service` | `uvicorn src.main:app` |
| `logs-consumer` | `logs-service` | `python -m src.consumer` |
| `bootstrap` (профиль `tools`) | `priem-service` | `python -m tools.bootstrap_data` |
| `docs` | `squidfunk/mkdocs-material` | `serve` — только локально, в проде выключен оверлеем |
| `docs-build` (профиль `tools`) | `squidfunk/mkdocs-material` | `build --strict`, разовая задача деплоя |
| `docs-site` | `nginx:1.27-alpine` | раздача собранного `site/` |

Пары «API + воркер» собираются из одного образа и обновляются только вместе.

## Переменные образов

В compose каждого сервиса имя образа берётся из переменной со значением по
умолчанию `irip24/<name>:local`:

`USERS_SERVICE_IMAGE`, `PRIEM_SERVICE_IMAGE`, `SENDER_SERVICE_IMAGE`,
`BOT_SERVICE_IMAGE`, `LOGS_SERVICE_IMAGE`, `FILES_SERVICE_IMAGE`,
`EVENTS_SERVICE_IMAGE`, `API_GATEWAY_IMAGE`, `FRONTEND_IMAGE`.

Это точка, за которую можно взять готовый образ вместо локальной сборки, когда
появится публикация в registry.

## Upstream-адреса шлюза

| Переменная | По умолчанию |
|---|---|
| `API_GATEWAY_USERS_SERVICE_URL` | `http://users-service:8010` |
| `API_GATEWAY_PRIEM_SERVICE_URL` | `http://priem-service:8000` |
| `API_GATEWAY_SENDER_SERVICE_URL` | `http://sender-service:8007` |
| `API_GATEWAY_BOT_SERVICE_URL` | `http://bot-service:8020` |
| `API_GATEWAY_LOGS_SERVICE_URL` | `http://logs-service:8030` |
| `API_GATEWAY_FILES_SERVICE_URL` | `http://files-service:8050` |
| `API_GATEWAY_EVENTS_SERVICE_URL` | `http://events-service:8060` |

## Внутренние адреса для сервисов

| Переменная | Где используется | По умолчанию |
|---|---|---|
| `USERS_SERVICE_INTERNAL_URL` | sender, bot, events | `http://users-service:8010` |
| `PRIEM_SERVICE_INTERNAL_URL` | bot | `http://priem-service:8000` |
| `SENDER_SERVICE_INTERNAL_URL` | bot | `http://sender-service:8007` |
| `BOT_SERVICE_INTERNAL_URL` | priem, sender | `http://bot-service:8020` |
| `TELEGRAM_SERVICE_INTERNAL_URL` | sender | `http://bot-service:8020` |
| `FILES_SERVICE_INTERNAL_URL` | users, sender, events | `http://files-service:8050` |

`TELEGRAM_SERVICE_INTERNAL_URL` указывает на тот же bot-service: канал выбирается
телом запроса, а не адресом. Отдельная переменная оставлена на случай, если
Telegram когда-нибудь выделят в свой процесс.

## Файловая раскладка на VPS

Заполняется деплоем каждого сервиса — см. [«Деплой»](../operations/deploy.md).

| Путь | Что | Кто пишет |
|---|---|---|
| `/home/run/<service>/` | дерево кода сервиса | `rsync --delete` из его workflow |
| `/home/secrets/env/` | секреты, `chmod 700`; файлы `chmod 600` | вручную |
| `/home/secrets/env/<service>.env` | конфигурация сервиса | шаблон создаёт деплой, значения — вручную |
| `/home/run/priem-service/links.txt` | список источников приёмной кампании | вручную; деплой проверяет наличие |
| `/home/run/iris-platform/site/` | собранный сайт документации | `mkdocs build` в деплое; исключён из `rsync` |

Секреты лежат вне `/home/run`, поэтому `rsync --delete` их не трогает.

Каталоги в `/home/run` независимы. При сборке сайта docs-build монтирует только
`/home/run/iris-platform`; наличие и состояние остальных деревьев на сборку не влияет.

!!! note "`stats-service.env` → `priem-service.env`"
    При обновлении существующего VPS файл нужно переименовать, иначе
    priem-service стартует без конфигурации. Дерево кода тоже переехало:
    `/home/git-run` монорепозитория → `/home/run/<service>` на сервис.

## Docker-сеть

| Сеть | Как создаётся | Зачем |
|---|---|---|
| `iris` | `docker network create iris`, идемпотентно из каждого деплоя | Каждый репозиторий — отдельный compose-проект со своей сетью. Без общей сети `http://users-service:8010` не резолвился бы. |
