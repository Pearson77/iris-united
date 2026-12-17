# priem-service — приёмная кампания

Актуальное описание источников, снимков, агрегатов и сравнений приёмной кампании,
модели прав раздела и правил синхронизации.

## Контекст и цель

Институт ведёт приёмную кампанию на площадке МИРЭА. Данные о поданных заявлениях,
конкурсных списках и зачислении живут во внешнем API и меняются в течение дня.
Раньше сервис назывался `stats-service` — по единственному, что от него требовалось:
показать таблицу цифр. Сейчас он владеет всей приёмной кампанией: конфигурацией
источников, историей снимков, сравнением с прошлыми годами, выгрузками и отчётами
в MAX. «Статистика» осталась одним из его разделов, отсюда переименование.

Три вещи, на которых держится модель:

1. **Снимок неизменяем.** Синхронизация не обновляет цифры, а добавляет новую
   строку с датой. История приёмной кампании — это последовательность снимков, а
   не текущее состояние.
2. **Импорт и синхронизация — разные операции.** Деплой добавляет или обновляет
   конфигурацию источников и **не** обращается к API МИРЭА. Обычный запуск не
   делает ни того, ни другого.
3. **Прав ровно два.** Раздел не дробится на «право на экспорт» и «право на
   синхронизацию» — см. ниже.

## Границы сервиса

- Порт `8000`, внешний префикс `/api/priem` (`root_path` в `src/presentation/app_creator.py`).
- Схема PostgreSQL — **`stats`**. Историческое имя: при переименовании сервиса схему
  намеренно не трогали, миграции данных нет. Переопределяется `STATS_DB_SCHEMA`.
- Наружу ходит только в API МИРЭА (чтение) и в bot-service (отправка отчётов).
- Внутрь принимает только `POST /internal/bot-commands` от bot-service.

Сервис написан синхронным доменным и SQL-слоем. Async API выполняет такие операции
в thread pool, поэтому тяжёлая выборка или построение PNG не блокирует event loop.

## Данные

Схема создаётся идемпотентно при старте (`src/infrastructure/database/connection.py`),
Alembic здесь не используется — `alembic/versions` пуст намеренно. Почти все таблицы
хранят доменный объект как `payload_json`: форма ответа МИРЭА нестабильна, и
раскладывать её по колонкам значило бы ломать схему на каждое их изменение.

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `direction_sources` | Конфигурация источника (направление + URL API) | `id` (TEXT PK), `payload_json` |
| `snapshots` | Снимок бюджетного конкурса за дату | `id`, `direction_source_id`, `snapshot_date`, `captured_at`, `payload_json` |
| `paid_snapshots` | То же для платного приёма | те же поля |
| `entrant_snapshots` | Пофамильный состав подавших | те же поля |
| `historical_baselines` | Загруженные вручную итоги прошлых лет | `id`, `payload_json` |
| `site_updates` | Обнаруженные изменения на стороне источника | `id`, `detected_at`, `state_key` (UNIQUE, NULL), `payload_json` |
| `exports` | Реестр сформированных выгрузок | `id`, `payload_json` |
| `action_logs` | Буфер журнала действий перед отправкой в logs-service | `id`, `payload_json` |
| `bot_settings` | Настройки отчётов в MAX, ровно одна строка | `id` (CHECK id = 1), `payload_json` |

```mermaid
erDiagram
    direction_sources ||--o{ snapshots : "бюджет"
    direction_sources ||--o{ paid_snapshots : "платное"
    direction_sources ||--o{ entrant_snapshots : "поимённо"
    direction_sources ||--o{ site_updates : "изменения источника"
    historical_baselines }o--|| snapshots : "сравнение по годам"
```

Частичный уникальный индекс `ux_site_updates_state_key` — механизм дедупликации:
одно и то же изменение источника не порождает вторую запись, а `state_key IS NULL`
допускает произвольное число записей без ключа состояния.

## Источники и синхронизация

!!! info "Кампания завершена"
    `ADMISSION_SYNC_ENABLED=false` блокирует ручные и плановые обновления с сайта
    ПК. Даже уже опубликованная TaskIQ-задача завершается без внешнего запроса и
    без записи снимка. Сохранённая статистика остаётся доступной, а обзорные
    графики читают зафиксированный период с 12.07.2026 по 12.08.2026.

`links.txt` — список адресов конкурсных списков. Он не хранится в Git: положите файл
в корень репозитория, тот же путь монтируется в `priem-worker` и в `bootstrap`.

```powershell
$env:PYTHONPATH = 'src'
python -m tools.bootstrap_data --links ./links.txt          # только конфигурация
python -m tools.bootstrap_data --links ./links.txt --sync   # и сразу синхронизация
```

В контейнере то же самое — профиль `tools`:

```bash
docker compose --profile tools run --rm bootstrap
```

Цикл синхронизации (`src/workers/tasks.py`, решение принимает
`src/workers/scheduler.py`):

1. Запрос к API МИРЭА с таймаутом `MIREA_API_TIMEOUT_SECONDS` и
   `MIREA_API_RETRY_COUNT` повторами. Сырой ответ используется только в памяти
   текущего запуска и не сохраняется в базе.
2. Разбор и построение снимка за сегодняшнюю дату.
3. Сравнение контрольной суммы с предыдущей: расхождение порождает запись
   `site_updates`.
4. Инвалидация затронутых пространств кэша.

Параллельный запуск одного источника блокируется — иначе два цикла записали бы два
снимка за одну дату.

**Расписание.** Singleton-процесс TaskIQ scheduler публикует
`scheduled_cycle_task` каждые
`SYNC_INTERVAL_SECONDS` (900 с). Задача сама решает, что делать:
`should_sync` — прошло ли достаточно времени с прошлой синхронизации;
`should_send_report` — наступило ли `FINAL_SNAPSHOT_TIME` (23:55) в поясе
`APP_TIMEZONE`. Финальный снимок дня и отчёт в MAX привязаны к местному времени, а
не к UTC, поэтому пояс — обязательная настройка, а не косметика.

## Кэш

`NamespaceCache` (`src/infrastructure/cache.py`) — Redis с версионированными
пространствами имён и запасным хранением в памяти. Пространства: `sources`,
`stats`, `comparison`, `historical`, `site-updates`, `bot`, `sync`, `health`.

Чтение кладётся в кэш, изменяющая операция увеличивает версию своего пространства —
прежние ключи становятся недостижимы. Точечного удаления нет.

Кэш шлюза и кэш сервиса независимы: api-gateway кэширует HTTP-ответ на 15 секунд по
своему ключу, priem-service — результат выборки по своему. Ручная синхронизация
сбрасывает оба (POST через шлюз инвалидирует и его namespace).

## Права

Раздел закрыт **ровно двумя** грантами. Отдельных прав на экспорт или на запуск
синхронизации нет и быть не должно.

| Право | Что открывает |
|---|---|
| `admission.view` | все страницы раздела, кроме вкладки «Данные», и все скачивания |
| `admission.data.manage` | вкладку «Данные», историю обновлений и запуск синхронизации; включает `admission.view` |

Смежное принадлежит другим владельцам: конфигурация источников — это
`integrations.manage.global`, ручная отправка отчёта в MAX — `bots.manage.global`.
Ни то, ни другое в admission-гранты не входит.

Проверка — вхождение кода в заголовок `X-User-Permissions`
(`src/presentation/api/dependencies.py`). Заголовок формирует api-gateway из ответа
users-service `/verify` и присылает **эффективный** набор: замыкание графа `implies`
с раскрытым `system.admin`. Сервису не нужно ничего дораскрывать — только проверить
пересечение множеств. `system.admin` добавляется к любому требованию как wildcard.

Отсутствие `X-User-Name` или пустой набор прав — 401, недостаточные права — 403.

## Маршруты

| Метод | Путь | Право |
|---|---|---|
| `GET` | `/health` | публичный (в gateway) |
| `GET` | `/stats/daily`, `/stats/daily/latest`, `/stats/daily/range` | `admission.view` |
| `GET` | `/stats/daily/final-period`, `/stats/paid/daily/final-period` | `admission.view` |
| `GET` | `/stats/paid/daily*` | `admission.view` |
| `GET` | `/stats/directions/{source_id}` | `admission.view` |
| `GET` | `/stats/comparison`, `/stats/paid/comparison` | `admission.view` |
| `POST` | `/exports/daily`, `/exports/paid/daily`, `/exports/comparison`, `/exports/paid/comparison` | `admission.view` |
| `GET` | `/historical` | `admission.view` |
| `POST` | `/historical/import`, `DELETE /historical/{id}` | `integrations.manage.global` |
| `GET` | `/sources` | `admission.data.manage` |
| `POST` | `/sources/import-links`, `PUT /sources/{id}`, `POST /sources/{id}/test-fetch` | `integrations.manage.global` |
| `POST` | `/sync/run`, `/sync/run/{source_id}` | `admission.data.manage` |
| `GET` | `/sync/status` | `admission.data.manage` |
| `GET` | `/site-updates`, `/site-updates/{id}/download` | `admission.data.manage` |
| `GET` | `/bot/settings`, `/bot/report-roles` | `bots.view.global` |
| `PUT` | `/bot/settings` | `bots.manage.global` |
| `POST` | `/bot/send-daily`, `/bot/send-comparison` | `bots.manage.global` |
| `POST` | `/internal/bot-commands` | `X-Internal-Token` |

Пути внутри сервиса начинаются с `/stats` — это раздел статистики, а не имя сервиса.
Снаружи они выглядят как `/api/priem/stats/daily/latest`.

`/internal/*` наружу не публикуется: api-gateway возвращает на такие пути 404
структурно, независимо от токена (`ServiceRoute.is_blocked`). Токен —
`INTERNAL_SERVICE_TOKEN`, общий для всех сервисов; при пустом значении проверка
пропускается, поэтому в production `validate_startup_security` роняет старт без него.

## Выгрузки и отчёты

`POST /exports/*` строит PNG или XLSX и складывает файл в `EXPORT_STORAGE_DIR`
(`./data/exports`, монтируется томом). Каталог не попадает в Git и не входит в
build-контекст образа.

Отчёты в MAX уходят через bot-service (`BOT_SERVICE_INTERNAL_URL`), а не напрямую в
API мессенджера: приёмная кампания не знает про токены ботов.
`MAX_ALLOWED_CHAT_IDS` — чаты, которым разрешено дёргать команды бота.

**Получатели отчётов — роли системы.** В настройках хранятся `report_role_ids`, а не
идентификаторы людей: перед отправкой сервис разворачивает роли в профили через
users-service (`USERS_SERVICE_INTERNAL_URL`, `POST /internal/audience/resolve` с
системным контекстом) и берёт у них `max_user_id`. Человек, попавший в роль,
начинает получать отчёты без правки настроек, а уволенный — перестаёт. Если роли
не выбраны или users-service не ответил, работает запасной список: сохранённые
`report_user_ids` (в админ-панели не редактируются) и затем `MAX_REPORT_USER_IDS`.

Каталог ролей для админ-панели отдаёт `GET /bot/report-roles` под правом
`bots.view.global`: страница настроек живёт под правами ботов, а публичный
`/api/users/roles` закрыт правом на управление доступом. Недоступный users-service
здесь — 502, и пикер получателей деградирует, не роняя остальную страницу.

Флаг `report_on_site_update` включает и выключает рассылку отчёта в личные
сообщения после каждого обновления сайта ПК. Выключенный флаг не влияет на журнал
обновлений: событие и PNG сохраняются, в `max_notification` пишется причина
`site_update_reports_disabled`.

Команды бота (`/stats` и прочие) приходят от bot-service на
`POST /internal/bot-commands` — bot-service остаётся единственным, кто говорит с
мессенджерами. Строка команды `/stats` не переименовывалась: это пользовательский
интерфейс в MAX и Telegram.

## Конфигурация

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `DATABASE_URL` | SQLite-файл | PostgreSQL системы |
| `STATS_DB_SCHEMA` | `stats` | схема PostgreSQL |
| `REDIS_URL` | `redis://localhost:6379/0` | кэш и значения по умолчанию для TaskIQ |
| `TASKIQ_BROKER_URL` | `REDIS_URL` | Redis Streams broker задач |
| `TASKIQ_SCHEDULE_SOURCE_URL` | `REDIS_URL` | Redis-хранилище расписаний |
| `INTERNAL_SERVICE_TOKEN` | пусто | защита `/internal/*`; обязателен в production |
| `BOT_SERVICE_INTERNAL_URL` | `http://bot-service:8020` | отправка сообщений и файлов |
| `USERS_SERVICE_INTERNAL_URL` | `http://users-service:8010` | роли получателей отчётов и их профили |
| `FRONTEND_ORIGINS` | localhost-адреса | разрешённые Origin (CORS и CSRF) |
| `MIREA_API_TIMEOUT_SECONDS` | `20` | таймаут одного внешнего запроса |
| `MIREA_API_RETRY_COUNT` | `3` | повторы внешнего запроса |
| `SYNC_INTERVAL_SECONDS` | `900` | интервал задания TaskIQ scheduler |
| `ADMISSION_SYNC_ENABLED` | `false` | разрешает ручное и плановое обновление с сайта ПК |
| `FINAL_SNAPSHOT_TIME` | `23:55` | время финального снимка дня |
| `APP_TIMEZONE` | `Europe/Moscow` | пояс расписания |
| `EXPORT_STORAGE_DIR` | `./data/exports` | каталог выгрузок |
| `MAX_ALLOWED_CHAT_IDS` | пусто | чаты, которым разрешены команды |
| `MAX_REPORT_USER_IDS` | пусто | запасные получатели отчётов, если роли не выбраны |
| `RABBITMQ_URL`, `RABBITMQ_EXCHANGE`, `RABBITMQ_ROUTING_KEY_*` | `amqp://…@rabbitmq:5672/`, `iris.events`, `audit.actions` / `bot.hooks` | отгрузка аудита в logs-service |
| `LOG_INSTANCE` | `priem-service` | подпись инстанса в JSON stdout/Dozzle (`priem-worker` / `priem-scheduler`) |

## Журналы

`src/app_logger.py` неблокирующе шлёт в RabbitMQ только аудит. Операционные логи
пишутся в JSON stdout и просматриваются через Dozzle; недоступность RabbitMQ не роняет
основной запрос.

## Запуск и тесты

```powershell
Copy-Item .env.example .env
docker compose up -d --build
```

Локальный compose поднимает API на `http://127.0.0.1:8000`, PostgreSQL, Redis, RabbitMQ
и TaskIQ worker с отдельным scheduler. Соседние сервисы не поднимаются —
bot-service задаётся через `.env`.

```powershell
python -m pytest tests -q
```

Тесты по умолчанию используют изолированное хранилище; PostgreSQL-контракт
проверяется отдельными тестами подключения и SQL-адаптера.
