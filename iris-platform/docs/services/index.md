# Сервисы

Страницы этого раздела хранятся здесь, в `iris-platform/docs/services/`, и версионируются Git.
При сборке нет копирования из репозиториев сервисов: `iris-platform` — единственный
источник исходников сайта.

## Карта

| Сервис | Ответственность | Префикс | Порт | Схема БД |
|---|---|---|---|---|
| [api-gateway](gateway.md) | BFF, сессия, proxy, rate limit, кэш, сводный OpenAPI | `/api/gateway` | 8080 | — |
| [users-service](users.md) | профили, аккаунты, оргструктура, роли, права, сессии | `/api/users` | 8010 | `users` |
| [priem-service](priem.md) | источники, снимки, сравнения, выгрузки приёмной кампании | `/api/priem` | 8000 | `stats` |
| [sender-service](sender.md) | рассылки, переписка с ботом, расписания, план доставки | `/api/sender` | 8007 | `sender` |
| [bot-service](bot.md) | вебхуки и исходящие вызовы MAX и Telegram | `/api/bot` | 8020 | `bot` |
| [files-service](files.md) | реестр файлов, единственный доступ к приватному S3 и NextCloud | `/api/files` | 8050 | `files` |
| [events-service](events.md) | мероприятия института, участники и отчёты | `/api/events` | 8060 | `events` |
| [proactive-students](proactive.md) | «Инициативный студент»: баллы, рейтинг, достижения, каталог призов | `/api/proactive` | 8100 | `proactive` |
| [logs-service](logs.md) | аудит и хуки ботов, приём событий RabbitMQ | `/api/logs` | 8030 | `logs` |
| [frontend](frontend.md) | Vue SPA и nginx-edge | — | 7777 | — |
| [iris-infra](infra.md) | общие Redis и RabbitMQ, сеть `iris` | — | 6379, 5672, 15672 | — |

## Процессы

Часть доменов запускает больше одного процесса. Все они собираются из **одного
образа** и различаются только командой:

| Процесс | Образ | Команда |
|---|---|---|
| `priem-worker` | `priem-service` | `taskiq worker workers.taskiq_app:broker workers.tasks --workers=1 --max-async-tasks=1` |
| `priem-scheduler` | `priem-service` | `taskiq scheduler workers.taskiq_app:scheduler workers.tasks` |
| `sender-worker` | `sender-service` | `taskiq worker src.taskiq_app:broker src.tasks` |
| `sender-scheduler` | `sender-service` | `taskiq scheduler src.taskiq_app:scheduler src.tasks` |
| `logs-consumer` | `logs-service` | `python -m src.consumer` |

Отсюда правило: воркер нельзя обновить отдельно от API своего домена — у них общий
тег образа.

## Ограничения на масштабирование

Не всё можно запустить в несколько реплик:

| Сервис | Реплик | Почему |
|---|---|---|
| `bot-service` | **строго одна** | token bucket лимита Telegram (~30 msg/s на бота) живёт в процессе; две реплики удвоят фактическую скорость и уронят рассылку в 429 |
| `sender-service` | одна при недоступном Redis | состояние диалога регистрации переезжает в память процесса |
| `priem-scheduler` | **строго одна** | две реплики опубликуют двойные циклы синхронизации |
| `sender-scheduler` | **строго одна** | две реплики опубликуют двойные задания рассылок |
| `priem-worker` | одна | блокировка параллельной синхронизации пока живёт в процессе |
| `sender-worker` | одна или больше | Redis Streams распределяет задачи, отправка сериализуется блокировками БД |
| остальные | сколько угодно | состояние в PostgreSQL и Redis |

## Что общего у всех

- собственный `Dockerfile` с автономным build context;
- собственный `docker-compose.yaml`, поднимающий только этот сервис и его
  локальную инфраструктуру (в проде её заменяет `iris-infra`);
- собственный `docker-compose.prod.yaml` и `.github/workflows/deploy.yml`;
- `.env.example` с полным набором переменных;
- проверка прав по заголовку `X-User-Permissions` от шлюза;
- `/internal/*` под `X-Internal-Token`, структурно закрытый снаружи;
- неблокирующая отгрузка аудита и хуков ботов в RabbitMQ;
- `GET /health`.
