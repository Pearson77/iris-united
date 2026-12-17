# Быстрый старт

!!! info "Единой команды «поднять всё» нет"
    Каждый сервис поднимается собственным `docker-compose.yaml` из своего
    репозитория. `iris-platform` запускает только сайт документации. Почему так и
    что для этого нужно — в [«Локальном запуске»](../operations/local.md).

## 1. Склонировать нужные репозитории

Для сайта достаточно одного `iris-platform`. Остальные репозитории нужны только для
запуска самих сервисов. Их удобно держать рядом, но сборка документации от этого
не зависит.

```bash
mkdir iris && cd iris
for r in iris-platform iris-infra api-gateway bot-service files-service \
         frontend logs-service priem-service sender-service users-service; do
  git clone "https://github.com/irip24/$r.git"
done
```

```
iris/
  iris-platform/     ← документация, скрипты, данные
  iris-infra/        ← общие Redis и RabbitMQ
  api-gateway/  bot-service/  files-service/  frontend/
  logs-service/ priem-service/ sender-service/ users-service/
```

## 2. Открыть документацию

=== "venv"

    ```powershell
    cd iris-platform
    python -m venv .venv-docs
    ./.venv-docs/Scripts/pip install -r requirements-docs.txt
    ./.venv-docs/Scripts/mkdocs serve      # http://127.0.0.1:8000
    ```

=== "Docker"

    ```bash
    cd iris-platform
    docker compose up -d                    # http://127.0.0.1:8001
    ```

    Порт 8002 (`docs-site`) отдаёт уже собранный сайт — ровно то, что публикуется
    на `irip24.ru/docs`. Собрать: `docker compose run --rm docs-build`.

## 3. Поднять PostgreSQL

!!! important "Контейнера с базой нет ни в одном репозитории"
    PostgreSQL работает **standalone**: как сервис машины или отдельным
    контейнером вне этих compose-проектов. Compose сервисов резолвит имя
    `postgres` в адрес Docker-хоста, поэтому `DATABASE_URL` одинаков локально и
    в проде.

```bash
docker run -d --name postgres-dev --restart unless-stopped \
  -p 5432:5432 \
  -e POSTGRES_USER=priem -e POSTGRES_PASSWORD=priem \
  -v pgdata:/var/lib/postgresql/data postgres:16-alpine
```

У каждого сервиса своя база, поэтому `POSTGRES_DB` не задаётся. Создайте базу для
того сервиса, который поднимаете, и подставьте её имя в его `DATABASE_URL`:

```bash
docker exec -i postgres-dev psql -U priem -d postgres -c 'CREATE DATABASE <имя базы сервиса>'
```

Контейнер не входит ни в один compose-проект и переживает `down -v` любого
сервиса — в этом и смысл вынесения базы наружу.

## 4. Поднять сервис

У каждого репозитория свой автономный compose: он поднимает **этот сервис и его
локальные Redis и RabbitMQ**, но не соседей. Адреса соседей задаются в `.env`.

```bash
cd ../users-service
cp .env.example .env        # заполнить CHANGE_ME
docker compose up -d --build
curl -s localhost:8010/health
```

| Репозиторий | Порт | Локальная инфраструктура в его compose |
|---|---:|---|
| `users-service` | 8010 | rabbitmq |
| `priem-service` | 8000 | redis, rabbitmq |
| `sender-service` | 8007 | redis, rabbitmq |
| `bot-service` | 8020 | rabbitmq |
| `files-service` | 8050 | rabbitmq |
| `logs-service` | 8030 | rabbitmq |
| `api-gateway` | 8080 | redis |
| `frontend` | 7777 | — |

!!! warning "Два сервиса одновременно так не поднять"
    Каждый compose создаёт собственные Redis/RabbitMQ и отдельную сеть; у
    сервисов с опубликованным Redis дополнительно столкнётся порт 6379. Для
    связки нескольких сервисов поднимите общую инфраструктуру из `iris-infra` и
    запускайте сервисы с prod-оверлеем: он выключает локальные копии. См.
    [«Локальный запуск»](../operations/local.md).

## 5. Заполнить `.env`

!!! danger "Четыре значения обязаны совпадать между сервисами"
    | Значение | Симптом расхождения |
    |---|---|
    | пароль PostgreSQL внутри `DATABASE_URL` | сервис не стартует: `password authentication failed` |
    | `INTERNAL_SERVICE_TOKEN` | 403 на все межсервисные вызовы |
    | `RABBITMQ_URL` | аудит и хуки ботов не попадут в logs-service |
    | `RABBITMQ_EXCHANGE`, `RABBITMQ_ROUTING_KEY_ACTIONS`, `RABBITMQ_ROUTING_KEY_HOOKS` | часть событий молча не будет доставлена |

Полный список переменных — в [конфигурации](../operations/configuration.md).

## 6. Войти

Если таблица аккаунтов пуста и в `users-service/.env` заданы `ADMIN_USERNAME` и
`ADMIN_PASSWORD`, при первом запуске создаётся системный администратор. Дальше
пользователи заводятся через интерфейс.

Интерфейс — `http://localhost:7777`, единый Swagger —
`http://localhost:7777/api/docs` (нужны поднятые `frontend` и `api-gateway`, а
через него — остальные сервисы). По `/docs` edge отдаёт не Swagger, а эту
документацию: контейнер `docs-site` из `iris-platform`.

## Что не поднимется само

**`links.txt`** — `priem-worker` монтирует его из корня своего репозитория. Файл не
хранится в Git; положите его туда до первого запуска, иначе Docker создаст на его
месте каталог.

**Импорт источников** — отдельная операция, обычный запуск её не выполняет:

```bash
cd ../priem-service
docker compose --profile tools run --rm bootstrap
```

**S3** не эмулируется: укажите в `files-service/.env` реальный S3-совместимый
бакет (подойдёт локальный MinIO). Без него не работают аватары и вложения.

**Токены ботов** нужны только для реальных мессенджеров. Приём вебхуков требует
публичного HTTPS-адреса — на localhost ни MAX, ни Telegram апдейты не доставляют.

## Разработка фронтенда

```bash
cd ../frontend
npm ci
npm run dev        # http://127.0.0.1:5173
```

Vite проксирует API-префиксы на `GATEWAY_URL` (по умолчанию
`http://127.0.0.1:8080`), поэтому нужен поднятый `api-gateway`, а за ним — те
сервисы, чьи разделы вы открываете.
