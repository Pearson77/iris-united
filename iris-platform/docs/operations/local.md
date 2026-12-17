# Локальный запуск

Установка с нуля описана в [быстром старте](../overview/quickstart.md). Здесь —
режимы запуска и то, что ломается чаще всего.

!!! warning "Единой команды «поднять всё» нет"
    `iris-platform` запускает только сайт документации, а сервисные compose
    поднимают по одному сервису вместе с его собственной инфраструктурой.

    Это следствие правила «сервисный compose не поднимает соседей» — см.
    [«Границы сервисов»](../architecture/boundaries.md).

    В проде связность даёт общая сеть `iris` и общая инфраструктура на сервере:
    prod-оверлей каждого репозитория отключает его локальные PostgreSQL, Redis и
    RabbitMQ. См. [«Деплой»](deploy.md).

## Два режима

=== "Один сервис"

    Из репозитория сервиса. Поднимает его и его инфраструктуру; соседи задаются
    URL в `.env`.

    ```bash
    cd ../priem-service
    cp .env.example .env       # заполнить CHANGE_ME
    docker compose up -d --build
    curl -s localhost:8000/health
    ```

    Вызовы к незапущенным соседям вернут ошибку — это ожидаемо и видно в логах.

=== "Frontend в dev-режиме"

    Интерфейс из Vite с горячей перезагрузкой, backend — поднятые вручную
    `api-gateway` и нужные сервисы.

    ```bash
    cd ../api-gateway && docker compose up -d --build
    cd ../frontend && npm ci && npm run dev
    ```

    Vite слушает `127.0.0.1:5173` и проксирует шесть префиксов на
    `GATEWAY_URL` (по умолчанию `http://127.0.0.1:8080`).

## Связка нескольких сервисов

Собирается тем же способом, что и в проде: общая сеть, общая инфраструктура из
`iris-infra`, база — снаружи.

```bash
docker network create iris

cd ../iris-infra
docker compose up -d          # redis + rabbitmq на сети iris
```

Дальше в каждом репозитории поднимайте сервис с prod-оверлеем — он отключит его
локальные redis/rabbitmq и подключит контейнер к сети `iris`:

```bash
cd ../users-service
docker compose -f docker-compose.yaml -f docker-compose.prod.yaml up -d --build
```

!!! note "Оверлей ждёт секреты по абсолютному пути"
    `env_file` в нём указывает на `/home/secrets/env/<service>.env`. Локально
    проще собрать свой оверлей на его основе, заменив путь на `.env`.

Проследите, чтобы совпали пароль PostgreSQL, `INTERNAL_SERVICE_TOKEN` и имена тем
RabbitMQ — см. [конфигурацию](configuration.md).

## Порты на хосте

| Порт | Кто | Привязка |
|---|---|---|
| 7777 | frontend | все интерфейсы |
| 8080 | api-gateway | `127.0.0.1` |
| 5432 | PostgreSQL сервиса | `127.0.0.1` |
| 5173 | Vite (dev) | `127.0.0.1` |
| 8001 | mkdocs serve — документация с live-reload | `127.0.0.1` |
| 8002 | `docs-site` — собранный сайт, как в проде | `127.0.0.1` |

Шлюз намеренно не публикуется наружу: внешний трафик обязан идти через
frontend-edge. Порт 8080 на loopback — для отладки.

Поднять два сервиса одновременно нельзя без переопределения: их PostgreSQL
столкнутся на 5432.

## Первый запуск: что нужно сделать руками

### PostgreSQL

!!! important "Контейнера с базой нет ни в одном compose"
    PostgreSQL нужно поднять самому — как сервис машины или отдельным
    контейнером вне этих репозиториев. Compose сервисов резолвит имя `postgres`
    в адрес Docker-хоста (`extra_hosts: "postgres:host-gateway"`), поэтому
    `DATABASE_URL` одинаков локально и в проде.

Требования те же, что на сервере: база слушает интерфейс Docker-моста, а не
только `127.0.0.1`, и `pg_hba.conf` пускает подсеть контейнеров.

Быстрый вариант для разработки — контейнер, поднятый отдельно и навсегда:

```bash
docker run -d --name postgres-dev --restart unless-stopped \
  -p 5432:5432 \
  -e POSTGRES_USER=priem -e POSTGRES_PASSWORD=priem \
  -v pgdata:/var/lib/postgresql/data postgres:16-alpine
```

У каждого сервиса своя база, поэтому `POSTGRES_DB` здесь не задаётся: базы
создаются отдельно, по одной на сервис, а их имена подставляются в `DATABASE_URL`
соответствующего сервиса.

```bash
docker exec -i postgres-dev psql -U priem -d postgres -c 'CREATE DATABASE <имя базы сервиса>'
```

Контейнер не входит ни в один compose-проект и переживает `down -v` любого
сервиса — это и есть смысл вынесения базы наружу.

Проверить, что контейнеры её видят:

```bash
docker run --rm --add-host postgres:host-gateway \
  postgres:16-alpine pg_isready -h postgres -p 5432
```

### `links.txt`

`priem-worker` монтирует `./links.txt`. Файл не в Git — положите его рядом с
compose **до** первого запуска, иначе Docker создаст на его месте каталог, и
монтирование дальше будет ломаться, пока каталог не удалить.

Импорт источников — отдельная операция:

```bash
cd ../priem-service
docker compose --profile tools run --rm bootstrap
```

### Администратор

Если таблица аккаунтов пуста и в `users-service/.env` заданы `ADMIN_USERNAME` и
`ADMIN_PASSWORD`, при первом старте создаётся системный администратор. Если
аккаунты уже есть — не создаётся, и войти будет нечем; тогда используйте
[`manage_user_roles.py`](scripts.md#manage_user_rolespy).

### S3

Не эмулируется. Укажите в `files-service/.env` реальный S3-совместимый бакет
(подойдёт локальный MinIO). Без него не работают аватары и вложения; остальная
система работает.

### Боты

Токены нужны только для реальных мессенджеров. Приём вебхуков требует публичного
HTTPS-адреса — ни MAX, ни Telegram не доставляют апдейты на localhost.

## Тесты

Запускаются в каталоге каждого сервиса отдельно, чтобы одноимённые пакеты `tests`
не конфликтовали:

```powershell
foreach ($s in @('users-service','priem-service','sender-service','bot-service',
                 'files-service','logs-service','api-gateway')) {
  Push-Location "../$s"
  python -m pytest tests -q
  Pop-Location
}

Push-Location ../frontend
npm ci
npm run build     # включает vue-tsc --noEmit
Pop-Location
```

!!! note "Два теста priem-service требуют `links.txt`"
    `test_links_parser` и `test_api_routes::test_sources_import_and_list_...`
    читают `priem-service/links.txt`. Без файла они падают — это ожидаемо и не
    признак поломки.

## Частые проблемы

??? failure "`priem-worker` перезапускается, в логах — ошибка монтирования `links.txt`"
    Docker создал каталог вместо файла. Удалите его, положите настоящий
    `links.txt`, пересоздайте контейнер:
    ```bash
    rm -rf links.txt && cp /path/to/real/links.txt . && docker compose up -d --force-recreate priem-worker
    ```

??? failure "Сервис не стартует: `password authentication failed`"
    `POSTGRES_PASSWORD` контейнера базы не совпадает с паролем внутри
    `DATABASE_URL` сервиса. В автономном compose оба берутся из его `.env`, но
    при связке нескольких сервисов расходятся легко.

    Если базу уже создали со старым паролем, смена переменной её не переименует —
    нужен `docker compose down -v` (**удалит данные**) либо `ALTER ROLE`.

??? failure "403 на все внутренние вызовы между сервисами"
    `INTERNAL_SERVICE_TOKEN` различается. Он должен быть **одинаковым** во всех
    `.env`. Проверить:
    ```bash
    grep -h INTERNAL_SERVICE_TOKEN ../*/.env | sort -u   # должна быть одна строка
    ```

??? failure "Журнал пуст, хотя действия совершаются"
    По порядку: сервис пишет в stdout? RabbitMQ жива? Имена тем (`RABBITMQ_EXCHANGE / RABBITMQ_ROUTING_KEY_*`)
    совпадают у производителя и у logs-service? `logs-consumer` жив и не отстаёт?
    Диагностика — в [«Наблюдаемости»](../architecture/observability.md).

??? failure "`/api/gateway/health` показывает `state_backend: memory`"
    Redis недоступен, шлюз работает на in-process fallback. Локально это
    допустимо, в production — нет: там `API_GATEWAY_REDIS_REQUIRED=true` роняет
    старт вместо отката.

??? failure "RabbitMQ не поднимается после смены конфигурации"
    Сначала проверьте `docker compose logs rabbitmq` и
    `docker compose exec rabbitmq rabbitmq-diagnostics status`. Том
    `rabbitmq-data` содержит состояние очередей. В локальной среде его можно
    пересоздать, если потеря недоставленных событий допустима:
    ```bash
    docker compose down
    docker volume ls | grep rabbitmq-data      # имя тома = <проект>_rabbitmq-data
    docker volume rm <project>_rabbitmq-data
    ```

??? failure "Redis не поднимается или повреждён AOF"
    Проверьте `docker compose logs redis` и `docker compose exec redis redis-cli ping`.
    Том `redis-data` содержит не только кэши, но и TaskIQ Streams с отложенными
    расписаниями. Удаляйте его лишь при осознанном полном сбросе очередей; после
    такого сброса незавершённые рассылки нужно переочередить из интерфейса.

??? failure "Frontend API отвечает 502: upstream не разрешается"
    В compose frontend имя `api-gateway` подставляется через `extra_hosts` —
    переменная `API_GATEWAY_ADDR`, по умолчанию `host-gateway`. Если шлюз поднят
    в другом compose-проекте, укажите его адрес явно. nginx продолжит раздавать
    SPA и автоматически повторит DNS-разрешение upstream.

## Полный сброс

Выполняется в каталоге сервиса и сбрасывает только его данные:

```bash
docker compose down -v --remove-orphans   # -v удаляет Redis/TaskIQ и RabbitMQ этого compose-проекта
docker compose up -d --build
```
