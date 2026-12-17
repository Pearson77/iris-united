# priem-service

Сервис приёмной кампании: хранит источники и снимки, строит агрегаты и
сравнения, создаёт PNG/XLSX и отправляет отчёты через bot-service.

Подробная модель данных и контракты — в [docs/priem.md](docs/priem.md)

## Состав

- FastAPI API с внешним префиксом `/api/priem`;
- асинхронный TaskIQ worker и отдельный scheduler; в архивном режиме их задачи
  не обращаются к сайту ПК;
- Redis для очереди и кеша;
- PostgreSQL, схема `stats` (историческое имя, при переименовании сервиса
  намеренно не менялось — миграции данных нет);
- raw-SQL репозитории в `src/infrastructure/repositories`.

Сервис работает синхронным доменным и SQL-слоем. Async API выполняет такие
операции в thread pool, поэтому тяжёлая выборка или построение отчёта не
блокирует event loop. Результаты чтения кешируются по пространствам имён;
изменяющие операции увеличивают версию соответствующего пространства.

## Источники и синхронизация

Конфигурация источников хранится в PostgreSQL. API, worker и деплой не читают
локальный список ссылок и не требуют отдельного файла в рабочей директории.

Кампания 2026 завершена, поэтому `ADMISSION_SYNC_ENABLED=false` блокирует и
ручную, и плановую синхронизацию. Оставшиеся в Redis задания завершаются без
обращения к сайту ПК и без записи снимков. История остаётся доступной; архивные
графики показывают зафиксированный период с 12.07.2026 по 12.08.2026.

## Запуск отдельно

Создайте `.env` из шаблона и укажите PostgreSQL и Redis:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Локальный compose поднимает API на `http://127.0.0.1:8000`, Redis, RabbitMQ,
TaskIQ worker и singleton scheduler.

## Основные переменные

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | PostgreSQL системы |
| `REDIS_URL` | кеш и значения по умолчанию для TaskIQ |
| `TASKIQ_BROKER_URL` | Redis Streams broker, по умолчанию `REDIS_URL` |
| `TASKIQ_SCHEDULE_SOURCE_URL` | хранилище расписаний, по умолчанию `REDIS_URL` |
| `INTERNAL_SERVICE_TOKEN` | защита внутренних маршрутов |
| `BOT_SERVICE_INTERNAL_URL` | отправка сообщений и файлов через bot-service |
| `FRONTEND_ORIGINS` | разрешённые Origin для браузера |
| `MIREA_API_TIMEOUT_SECONDS` | таймаут одного внешнего запроса |
| `MIREA_API_RETRY_COUNT` | число повторов внешнего запроса |
| `ADMISSION_SYNC_ENABLED` | разрешает обновление с сайта ПК; сейчас `false` |
| `SYNC_INTERVAL_SECONDS` | период проверки планового задания |
| `FINAL_SNAPSHOT_TIME` | время финального снимка |
| `APP_TIMEZONE` | часовой пояс расписания |
| `EXPORT_STORAGE_DIR` | каталог временных выгрузок |

## API

| Метод | Путь | Назначение |
|---|---|---|
| `GET` | `/health` | состояние БД и кеша |
| `GET/PUT` | `/sources`, `/sources/{id}` | источники |
| `POST` | `/sync/run`, `/sync/run/{id}` | явная синхронизация; `409` в архивном режиме |
| `GET` | `/stats/daily*`, `/stats/paid/daily*` | дневная статистика |
| `GET` | `/stats/daily/final-period`, `/stats/paid/daily/final-period` | зафиксированный период 12.07–12.08 |
| `GET` | `/stats/comparison`, `/stats/paid/comparison` | сравнение с историей |
| `POST` | `/exports/*` | PNG/XLSX |
| `GET` | `/site-updates` | история изменений источников |
| `GET/PUT` | `/bot/settings` | настройки отчётов |
| `POST` | `/internal/bot-commands` | команды от bot-service |

Gateway проверяет пользовательскую сессию и передаёт `X-User-*`. Внутренние
маршруты gateway наружу не публикует.

## Тесты

```powershell
python -m pytest tests -q
```

Тесты по умолчанию используют изолированное хранилище; PostgreSQL-контракт
проверяется отдельными тестами подключения и SQL-адаптера.
