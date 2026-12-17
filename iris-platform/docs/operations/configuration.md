# Конфигурация

Каждый сервис конфигурируется своим `.env`, собранным из `.env.example` его
репозитория. Здесь — сводка и, что важнее, список значений, которые обязаны
совпадать между файлами.

## Что обязано совпадать

!!! danger "Сквозные значения"
    Расхождение в любом из них даёт отказ, который выглядит не как ошибка
    конфигурации.

    | Значение | Где задаётся | Симптом расхождения |
    |---|---|---|
    | пароль PostgreSQL | `POSTGRES_PASSWORD` контейнера базы и пароль внутри `DATABASE_URL` **каждого** сервиса | сервис не стартует: `password authentication failed` |
    | `INTERNAL_SERVICE_TOKEN` | все сервисы | 403 на все межсервисные вызовы: рассылки не уходят, команды бота не работают |
    | `RABBITMQ_URL` | все производители и logs-service | аудит и хуки ботов не доходят до logs-service |
    | `RABBITMQ_EXCHANGE`, `RABBITMQ_ROUTING_KEY_ACTIONS`, `RABBITMQ_ROUTING_KEY_HOOKS` | все производители и logs-service | часть событий молча не доставляется |

    Быстрая проверка:
    ```bash
    grep -h INTERNAL_SERVICE_TOKEN ../*/.env | sort -u   # ожидается одна строка
    grep -h RABBITMQ_ROUTING_KEY_ACTIONS   ../*/.env | sort -u   # ожидается одна строка
    ```

## Инфраструктура

Ни база, ни брокер, ни кэш не конфигурируются через `.env` сервиса — только
адреса, по которым он к ним ходит.

| Что | Откуда берётся | Как задаётся в `.env` сервиса |
|---|---|---|
| PostgreSQL | standalone на хосте, порт 5432 | `DATABASE_URL` с хостом `postgres` |
| Redis | контейнер `iris-infra` | `REDIS_URL` с хостом `redis` |
| RabbitMQ | контейнер `iris-infra` | `RABBITMQ_URL=amqp://<user>:<password>@rabbitmq:5672/` |

!!! important "Контейнера с PostgreSQL нет ни в одном репозитории"
    Имя `postgres` резолвится в адрес Docker-хоста через
    `extra_hosts: "postgres:host-gateway"` в compose каждого сервиса. Поэтому
    `DATABASE_URL` одинаков локально и в проде, а база не зависит от
    жизненного цикла compose-проектов.

    Локально PostgreSQL нужно поднять самому — см.
    [«Локальный запуск»](local.md).

`iris-platform` собственного `.env` не имеет: он запускает только сайт
документации. У `iris-infra` его тоже нет — вся конфигурация Redis и RabbitMQ
лежит в его compose.

## Сквозные переменные сервисов

Есть почти у всех:

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | DSN **собственной** базы сервиса; схема внутри неё задаётся отдельно |
| `<SERVICE>_DB_SCHEMA` | `USERS_DB_SCHEMA`, `STATS_DB_SCHEMA`, `BOT_DB_SCHEMA`, `FILES_DB_SCHEMA`, `LOGS_DB_SCHEMA` |
| `INTERNAL_SERVICE_TOKEN` | общий секрет внутренних API |
| `RABBITMQ_URL`, `RABBITMQ_EXCHANGE / RABBITMQ_ROUTING_KEY_*` | отгрузка аудита и хуков ботов |
| `LOG_INSTANCE` | подпись процесса в JSON stdout/Dozzle; задаётся в compose, не в `.env` |
| `FRONTEND_ORIGINS` | разрешённые Origin для CORS и CSRF (там, где сервис их проверяет) |

!!! warning "Схема приёмной кампании — `STATS_DB_SCHEMA`"
    Переменная сохранила старое имя, значение по умолчанию — `stats`. Переименование
    сервиса её не затронуло: миграции данных не делали.

## По сервисам

=== "api-gateway"

    Префикс всех переменных — `API_GATEWAY_`.

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `USERS_SERVICE_URL` | `http://users-service:8010` | upstream |
    | `PRIEM_SERVICE_URL` | `http://priem-service:8000` | upstream |
    | `SENDER_SERVICE_URL` | `http://sender-service:8007` | upstream |
    | `BOT_SERVICE_URL` | `http://bot-service:8020` | upstream |
    | `LOGS_SERVICE_URL` | `http://logs-service:8030` | upstream |
    | `FILES_SERVICE_URL` | `http://files-service:8050` | upstream |
    | `REDIS_URL` | `redis://redis:6379/0` | кэш, лимиты, версии namespace |
    | `REDIS_REQUIRED` | `false` | `true` в production: запрещает in-process fallback |
    | `CACHE_TTL_SECONDS` | `15` | TTL ответов; `0` выключает кэш |
    | `OPENAPI_CACHE_TTL_SECONDS` | `60` | TTL сводной схемы |
    | `CACHE_MAX_BODY_BYTES` | `2097152` | верхняя граница кэшируемого тела |
    | `RATE_LIMIT_REQUESTS` / `_WINDOW_SECONDS` | `120` / `60` | общий лимит |
    | `AUTH_RATE_LIMIT_REQUESTS` | `20` | лимит входа |
    | `WEBHOOK_RATE_LIMIT_REQUESTS` | `300` | лимит вебхуков |
    | `CONNECT_TIMEOUT_SECONDS` | `5` | соединение с upstream |
    | `REQUEST_TIMEOUT_SECONDS` | `180` | ответ upstream |
    | `HEALTH_TIMEOUT_SECONDS` | `3` | опрос `/health` |

=== "users-service"

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `USERS_DB_SCHEMA` | `users` | схема |
    | `USERS_ACCESS_TTL_MINUTES` | `15` | время жизни access-сессии |
    | `USERS_REFRESH_TTL_DAYS` | `30` | время жизни refresh-сессии |
    | `USERS_COOKIE_SECURE` | `true` | **`false` только для локального HTTP** |
    | `USERS_COOKIE_SAMESITE` | `lax` | политика cookie |
    | `USERS_COOKIE_DOMAIN` | пусто | домен cookie |
    | `ADMIN_USERNAME`, `ADMIN_PASSWORD` | — | создание первого администратора при пустой таблице аккаунтов |
    | `FILES_SERVICE_INTERNAL_URL` | `http://files-service:8050` | аватары |
    | `USERS_AVATAR_MAX_BYTES` | `5242880` | лимит аватара |

=== "priem-service"

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `STATS_DB_SCHEMA` | `stats` | схема |
    | `REDIS_URL` | `redis://redis:6379/0` | кэш и дефолт TaskIQ |
    | `TASKIQ_BROKER_URL` | `REDIS_URL` | Redis Streams broker |
    | `TASKIQ_SCHEDULE_SOURCE_URL` | `REDIS_URL` | расписания TaskIQ |
    | `BOT_SERVICE_INTERNAL_URL` | `http://bot-service:8020` | отправка отчётов |
    | `USERS_SERVICE_INTERNAL_URL` | `http://users-service:8010` | роли получателей отчётов |
    | `MIREA_API_TIMEOUT_SECONDS` | `20` | таймаут внешнего запроса |
    | `MIREA_API_RETRY_COUNT` | `3` | повторы |
    | `ADMISSION_SYNC_ENABLED` | `false` | обновление статистики с сайта ПК; выключено после завершения кампании |
    | `SYNC_INTERVAL_SECONDS` | `900` | интервал TaskIQ scheduler |
    | `FINAL_SNAPSHOT_TIME` | `23:55` | время финального снимка |
    | `APP_TIMEZONE` | `Europe/Moscow` | пояс расписания |
    | `EXPORT_STORAGE_DIR` | `./data/exports` | каталог выгрузок |
    | `MAX_ALLOWED_CHAT_IDS` | пусто | чаты, которым разрешены команды |
    | `MAX_REPORT_USER_IDS` | пусто | запасные получатели отчётов, если роли не выбраны |

    При `ADMISSION_SYNC_ENABLED=false` ручные и плановые задания не обращаются к
    сайту ПК. `FINAL_SNAPSHOT_TIME` и `APP_TIMEZONE` применяются только после
    повторного включения синхронизации.

=== "sender-service"

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `REDIS_URL` | `redis://redis:6379/1` | кэш, состояние регистрации, дефолт TaskIQ |
    | `TASKIQ_BROKER_URL` | `REDIS_URL` | Redis Streams broker |
    | `TASKIQ_SCHEDULE_SOURCE_URL` | `REDIS_URL` | динамические расписания TaskIQ |
    | `USERS_SERVICE_INTERNAL_URL` | `http://users-service:8010` | аудитории и права |
    | `FILES_SERVICE_INTERNAL_URL` | `http://files-service:8050` | вложения |
    | `BOT_SERVICE_INTERNAL_URL` | `http://bot-service:8020` | MAX |
    | `TELEGRAM_SERVICE_INTERNAL_URL` | `http://bot-service:8020` | Telegram |
    | `TELEGRAM_ENABLED` | `true` | канал Telegram |
    | `ADMIN_IDS` | — | наследие; идентификаторы администраторов бота |
    | `PUBLIC_SITE_URL` | `https://irip24.ru` | адрес портала для обязательных ссылок в уведомлениях бота (`/admin-help`) |

    Обратите внимание: `REDIS_URL` по умолчанию использует **базу 1**, тогда как
    priem-service и шлюз — базу 0. Разделение намеренное.

=== "bot-service"

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `MAX_BOT_TOKEN`, `MAX_API_BASE` | — / `https://platform-api.max.ru` | доступ к MAX |
    | `MAX_WEBHOOK_SECRET` | — | **начальный** секрет вебхука MAX |
    | `TELEGRAM_BOT_TOKEN` | — | доступ к Bot API |
    | `TELEGRAM_WEBHOOK_SECRET` | — | **начальный** секрет вебхука Telegram |
    | `TELEGRAM_MAX_MESSAGES_PER_SECOND` | `25` | token bucket (лимит Telegram ~30/с) |
    | `TELEGRAM_API_PROXY` | пусто | если нет прямого маршрута до Bot API |
    | `TELEGRAM_API_BASE` | пусто | альтернативный хост Bot API |
    | `TELEGRAM_API_IP_FAMILY` | `auto` | `ipv4` / `ipv6`, если одно семейство режется дропом TCP |
    | `TELEGRAM_API_TIMEOUT_SECONDS` | `20` | таймаут |
    | `PRIEM_SERVICE_INTERNAL_URL` | `http://priem-service:8000` | команды статистики |
    | `SENDER_SERVICE_INTERNAL_URL` | `http://sender-service:8007` | рассылки, callbacks |
    | `USERS_SERVICE_INTERNAL_URL` | `http://users-service:8010` | привязка профилей |
    | `INTERNAL_HTTP_TIMEOUT_SECONDS` | `10` | внутренние вызовы |
    | `AUTO_REGISTER_BOT_USERS` | `false` | автозаведение профилей |

    !!! note "Секреты вебхуков — только начальные значения"
        После первого старта они попадают в `bot.webhook_configs` и дальше
        редактируются через API и админку. Правка `.env` их уже не изменит.

    !!! note "`AUTO_REGISTER_BOT_USERS` выключен намеренно"
        При `true` куратор, впервые написавший боту, получит новый пустой профиль
        вместо привязки к существующему — разводить их придётся руками.

=== "files-service"

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `FILES_DB_SCHEMA` | `files` | схема |
    | `S3_ENDPOINT`, `S3_REGION`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET` | — | приватный бакет |
    | `FILES_MAX_UPLOAD_BYTES` | `1073741824` | инфраструктурный потолок одной загрузки |

    Бакет обязан быть приватным: публичный обесценивает модель доступа целиком.

=== "logs-service"

    | Переменная | По умолчанию | Назначение |
    |---|---|---|
    | `LOGS_DB_SCHEMA` | `logs` | схема |
    | `RABBITMQ_URL` | `amqp://iris:iris@rabbitmq:5672/` | подключение к брокеру |
    | `RABBITMQ_EXCHANGE` | `iris.events` | durable topic exchange |
    | `RABBITMQ_QUEUE` | `logs-service.events` | durable очередь consumer'а |
    | `RABBITMQ_ROUTING_KEY_ACTIONS` / `_HOOKS` | `audit.actions` / `bot.hooks` | ключи маршрутизации |

=== "frontend"

    Сборочные и runtime-параметры, не `.env`:

    | Переменная | По умолчанию | Где |
    |---|---|---|
    | `GATEWAY_URL` | `http://127.0.0.1:8080` | dev-прокси Vite |
    | `API_GATEWAY_ADDR` | `host-gateway` | автономный compose: куда указывает имя `api-gateway` |
    | `VITE_SENDER_API_BASE_URL` | `/api/sender` | переопределение базы sender-клиента |

## Согласованные лимиты размера

Три значения описывают одну и ту же загрузку на разных участках. Если они
расходятся, отказ приходит не оттуда, откуда его ждут:

| Где | Что | Значение |
|---|---|---|
| nginx-edge | `client_max_body_size` на API-локациях | 1024 МБ |
| sender-service | `UPLOAD_MAX_FILE_SIZE_BYTES` | прикладной лимит вложения |
| files-service | `FILES_MAX_UPLOAD_BYTES` | 1 ГиБ, инфраструктурный потолок |

Прикладные лимиты (какого размера бывает аватар, какого — вложение) живут в
вызывающем сервисе; files-service знает только про потолок.

## Production

Секреты в проде не должны лежать в дереве кода: раскладка — `/home/secrets/env`,
по файлу на сервис. Оркестратора, который бы их подставлял, сейчас нет —
см. [«Деплой»](deploy.md).

Что обязательно отличается от локальных значений:

| Переменная | Локально | Production |
|---|---|---|
| `API_GATEWAY_REDIS_REQUIRED` | `false` | **`true`** |
| `USERS_COOKIE_SECURE` | `false` при HTTP | **`true`** |
| `FRONTEND_ORIGINS` | localhost-адреса | реальный домен |
| `INTERNAL_SERVICE_TOKEN` | любой | длинный случайный |
| `APP_ENV` (priem) | не задан | `production` — иначе пустой internal-токен не уронит старт |
