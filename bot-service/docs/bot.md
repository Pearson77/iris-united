# bot-service — шлюз к MAX и Telegram

Актуальное описание приёма вебхуков, проверки подписей, маршрутизации событий и
исходящих вызовов к API мессенджеров.

## Контекст и цель

Система общается со студентами и сотрудниками через двух ботов: MAX и Telegram.
У каждого свой протокол вебхуков, свой формат апдейтов, свои лимиты и своя модель
загрузки файлов.

bot-service — **единственный владелец токенов мессенджеров** и единственный, кто
делает к ним HTTP-вызовы. Ни priem-service, ни sender-service не знают ни токена, ни
адреса Bot API. Из этого следует главное свойство системы: любое сообщение,
отправленное пользователю, прошло через один сервис и попало в один журнал.

Порт `8020`, внешний префикс `/api/bot`, схема PostgreSQL `bot`.

## Что здесь хранится, а что нет

Схема `bot` держит ровно одну таблицу:

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `webhook_configs` | Настройки вебхука одного канала | `channel` (PK: `max`/`telegram`), `url`, `secret`, `update_types`, `enabled`, `last_status`, `last_error`, `last_registered_at`, `updated_by` |

Всё остальное — тексты, аудитории, снимки, журналы — принадлежит другим сервисам.
Апдейты не накапливаются в БД: они разбираются, превращаются в доменное событие и
уходят дальше по HTTP, а события хуков уезжают в logs-service через RabbitMQ
(`bot.hooks`). Технические raw-логи остаются в Docker stdout и читаются Dozzle.

`MAX_WEBHOOK_SECRET` и `TELEGRAM_WEBHOOK_SECRET` из `.env` — только **начальные**
значения. После первого старта они попадают в `webhook_configs` и дальше
редактируются через API и админку.

!!! warning "После выката — перерегистрировать вебхук MAX"
    Набор типов апдейтов хранится в `webhook_configs.update_types`, и у боевой
    инсталляции там лежит то, что было выбрано при первой регистрации. Расширения
    константы `MAX_UPDATE_TYPES` в коде мало: `WebhookConfigRepository.ensure`
    **дописывает** недостающие типы в сохранённую строку (не затирая ручной выбор),
    но подписку у MAX это не меняет. Пока в админке не нажата «Зарегистрировать»,
    события беседы — `bot_added`, `bot_removed` и остальные — не приходят вовсе.

## Приём вебхука

```mermaid
flowchart TD
    P["MAX / Telegram"] --> W["POST /api/bot/webhook[/telegram]"]
    W --> S{"подпись/секрет верны?"}
    S -->|нет| X["отказ, событие в bot.hooks"]
    S -->|да| D["разбор апдейта"]
    D --> T{"тип события"}
    T -->|команда статистики| PR["priem-service<br/>/internal/bot-commands"]
    T -->|команда отчёта| SE1["sender-service<br/>/internal/bot-commands"]
    T -->|нажатие кнопки| SE2["sender-service<br/>/internal/callbacks"]
    T -->|bot_started, /start| SE3["sender-service<br/>/internal/bot-started"]
    T -->|входящее сообщение| SE4["sender-service<br/>/internal/inbound-messages"]
    T -->|данные пользователя| US["users-service<br/>/internal/bot-users"]
```

Подписка MAX запрашивает восемь типов апдейтов: `bot_started`, `message_created`,
`message_callback` и пять событий беседы — `bot_added`, `bot_removed`,
`chat_title_changed`, `user_added`, `user_removed`. Последние пять появились вместе
с сущностью чата в sender-service и без неё не нужны.

Публичный URL вебхука знает кто угодно — он лежит в настройках у провайдера. Секрет
(`X-Telegram-Bot-Api-Secret-Token` у Telegram, подпись у MAX) — единственное, что
отличает настоящий апдейт от подделки, поэтому проверка идёт до любого разбора тела.

`/api/bot/webhook` и `/api/bot/webhook/telegram` — единственные публичные пути без
сессии: провайдер не носит cookie. Api-gateway пропускает их без `/verify`, но
считает по отдельному bucket rate-limit (`webhook`, 300 запросов в окно).

### Куда что уходит

`InternalRouter` (`src/routing.py`) — единственное место, где сформулирована
маршрутизация. Все вызовы идут под `X-Internal-Token` и **не роняют обработку
апдейта**: ошибка соседа пишется в лог предупреждением, а не превращается в 5xx
провайдеру, иначе мессенджер начал бы ретраить апдейт по кругу.

| Событие | Получатель | Путь |
|---|---|---|
| Команда статистики (`/bak`, `/mag`, `/last`, …) | priem-service | `/internal/bot-commands` |
| Общая команда бота (`/help`, `/admin_help`) | sender-service | `/internal/user-bot-commands` |
| Административный отчёт (`/report`) | sender-service | `/internal/bot-commands` |
| Нажатие callback-кнопки | sender-service | `/internal/callbacks` |
| `bot_started` и `/start` (единый вход в регистрацию) | sender-service | `/internal/bot-started` |
| Входящее сообщение | sender-service | `/internal/inbound-messages` |
| Профиль пользователя бота | users-service | `/internal/bot-users` |
| События беседы (`bot_added`, `bot_removed`, `chat_title_changed`, `user_added`, `user_removed`) | sender-service | `/internal/chat-events` |

Для Telegram в тело добавляется `channel`, для MAX — нет: MAX исторически был
единственным каналом, и его форма запроса осталась значением по умолчанию.

Нажатие кнопки уезжает вместе с `chat_id` беседы, в которой её нажали; у личной
переписки поле пустое. Различать их обязан именно bot-service: личный диалог MAX тоже
имеет `chat_id`, и беседу от переписки один на один отличает только `chat_type`, а в
Telegram — `chat.type`. На доставку ответа это не влияет — он в любом случае уходит
нажавшему личным сообщением, — но в журнале действий видно, где кнопку нажали.

Перед переключением production-контейнера деплой проверяет
`sender-service /internal/capabilities`. Новый bot-service не выкатывается, пока
сосед не объявит поддержку пользовательских команд, регистрации студентов и
опроса. Это исключает окно, в котором `/help` и `/admin_help` терялись с 404.

## Привязка пользователя к профилю

`forward_bot_user` отправляет в users-service `max_user_id` (или `user_id` для
Telegram) вместе с ФИО из мессенджера. Дальше есть два режима:

- `AUTO_REGISTER_BOT_USERS=false` (по умолчанию) — профиль **не** заводится
  автоматически. Идентификатор мессенджера остаётся свободным, и сценарий
  регистрации в sender-service может привязать его к настоящему профилю сотрудника
  по ФИО;
- `AUTO_REGISTER_BOT_USERS=true` — upsert профиля с ролью `student`.

Порядок именно такой, а не наоборот: если автозаведение включено, куратор, впервые
написавший боту, получит новый пустой профиль вместо привязки к существующему, и
разводить их придётся руками.

## Исходящие вызовы

| Метод | Путь | Назначение |
|---|---|---|
| `POST` | `/internal/{channel}/messages` | отправка сообщения |
| `PUT` / `DELETE` | `/internal/{channel}/messages/{id}` | изменение и отзыв |
| `POST` | `/internal/telegram/messages/with-file` | отправка файла в Telegram |
| `POST` | `/internal/max/uploads` | загрузка файла в MAX |
| `POST` | `/internal/{channel}/callbacks/{id}/answer` | подтверждение callback |
| `GET` | `/internal/max/chats` | беседы, в которых состоит бот |
| `GET` | `/internal/max/chats/{id}` | одна беседа и членство бота в ней |
| `DELETE` | `/internal/max/chats/{id}/membership` | выход бота из беседы |

`{channel}` — `max` или `telegram`. Различие моделей загрузки файлов сознательно не
пряталось за общим интерфейсом: MAX требует предварительной загрузки и возвращает
токен, Telegram принимает файл вместе с сообщением и возвращает переиспользуемый
`file_id`. Общая абстракция здесь стоила бы дороже, чем два честных маршрута.

`/internal/*` требует `X-Internal-Token` и наружу не публикуется: api-gateway
структурно возвращает 404 на такие пути.

### Беседы отдаются нормализованными

`src/channels/max/chats.py` приводит объект беседы MAX к контракту bot-service:
`chat_id`, `type`, `status`, `title`, `link`, `description`, `participants_count`,
`owner_id`, `last_event_at` (ISO-8601 вместо миллисекунд эпохи), `is_public`.
Сущностью чата владеет sender-service, и он не обязан знать, как поля называются у
MAX: если мессенджер их переименует, правится один файл.

404 от MAX на `GET /internal/max/chats/{id}` **не превращается в 502**: ответ
`{"status": "not_found"}` — это состояние сущности, которое вызывающий записывает
себе, а не сбой интеграции, который надо ретраить.

## Публичное управление

| Метод | Путь | Право |
|---|---|---|
| `GET` | `/api/bot/webhooks` | `bots.view.global` |
| `GET` | `/api/bot/webhooks/{channel}/remote` | `bots.view.global` |
| `DELETE` | `/api/bot/webhooks/{channel}/remote?url=...` | `bots.manage.global` |
| `PUT` / `DELETE` | `/api/bot/webhooks/{channel}` | `bots.manage.global` |
| `POST` | `/api/bot/webhooks/{channel}/register` | `bots.manage.global` |
| `GET` | `/api/bot/profiles/{channel}` | `bots.view.global` |
| `PUT` | `/api/bot/profiles/{channel}` | `bots.manage.global` |
| `POST` / `DELETE` | `/api/bot/profiles/{channel}/avatar` | `bots.manage.global` |

MAX и Telegram наружу имеют один контракт профиля. MAX обновляется через загрузку
изображения и `PATCH /me`; Telegram — через профильные методы Bot API. Telegram-фото
отдаётся через bot-service, поэтому токен бота не попадает в URL браузера.

Права проверяются по заголовку `X-User-Permissions`, который формирует api-gateway
из ответа users-service `/verify`. Набор эффективный — раскрывать `implies` заново не
нужно.

## Лимиты и одна реплика

Telegram отвечает 429 на превышение ~30 сообщений в секунду **на бота**, а не на
соединение. `RateLimiter` (`src/channels/telegram/rate_limit.py`) — token bucket на
`TELEGRAM_MAX_MESSAGES_PER_SECOND` (25 по умолчанию, с запасом).

Bucket живёт **в процессе**. Поэтому bot-service обязан оставаться единственной
репликой: две реплики удвоят фактическую скорость отправки и уронят большую рассылку
в 429. Это зафиксировано комментарием в корневом compose и здесь.

### Сетевая доступность Telegram

`api.telegram.org` доступен не из любой сети, и отказ выглядит как таймаут, а не как
отказ в соединении. Для этого есть три ручки:

| Переменная | Когда нужна |
|---|---|
| `TELEGRAM_API_PROXY` | нет прямого маршрута до Bot API |
| `TELEGRAM_API_BASE` | используется альтернативный хост Bot API |
| `TELEGRAM_API_IP_FAMILY` | `auto` / `ipv4` / `ipv6` — если одно семейство режется молчаливым дропом TCP, попытка по нему висит до таймаута; тогда рабочее указывают явно |

Production сохраняет `bot-service` в общей сети `iris`, чтобы не ломать Docker DNS
для PostgreSQL, RabbitMQ и внутренних HTTP API. Отдельный сервис
`telegram-egress` запускается с `network_mode: host`: он принимает на gateway сети
`iris` только `CONNECT api.telegram.org:443` и открывает upstream-соединение из
сетевого namespace хоста. Deploy вычисляет gateway через `docker network inspect` и
передаёт адрес обоим контейнерам; публичный интерфейс VPS прокси не слушает.
Upstream прокси принудительно использует IPv4 и тратит свой бюджет короткими
попытками по всем адресам `api.telegram.org` по кругу: SYN до Telegram теряется
молча, и одна длинная попытка сжигала весь таймаут на одном потерянном пакете.
Если DNS отдаёт единственный адрес и он заблокирован, перебирать нечего —
`TELEGRAM_EGRESS_UPSTREAM_ADDRS` (список через запятую) закрепляет адреса,
которые с этого хоста реально отвечают. TLS терминирует клиент, поэтому подмена
адреса не ломает проверку сертификата. Healthcheck проходит весь путь
целиком: подключается к собственному слушающему сокету, отправляет `CONNECT` и
выполняет TLS handshake с `api.telegram.org` уже внутри туннеля. Проверка только
upstream оставляла контейнер «здоровым» с нерабочим bind.

Firewall хоста должен пропускать трафик из bridge-сети `iris` на порт прокси: пакет
идёт в адрес хоста и попадает в цепочку `INPUT`, а Docker правил для него не
добавляет. При политике `INPUT DROP` пакеты теряются молча, и `bot-service` видит
только таймаут.

Правило нельзя сохранить статически: имя bridge-интерфейса живёт ровно столько,
сколько сама сеть. За это отвечает
[`deploy/telegram-egress-firewall.sh`](../deploy/telegram-egress-firewall.sh),
который выводит интерфейс из сети и добавляет правило идемпотентно, и unit
[`deploy/telegram-egress-firewall.service`](../deploy/telegram-egress-firewall.service),
запускающий его при загрузке и при каждом рестарте `docker.service`:

```
install -m 755 deploy/telegram-egress-firewall.sh /usr/local/sbin/
install -m 644 deploy/telegram-egress-firewall.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now telegram-egress-firewall.service
```

После пересоздания сети `iris` (интерфейс сменится) правило обновит
`systemctl restart telegram-egress-firewall.service`.

`TELEGRAM_API_PROXY` в production принудительно указывает на этот прокси, а
`TELEGRAM_API_BASE` очищается. После запуска deploy выполняет `getMe` тем же
aiogram-клиентом, что использует приложение; при недоступности Telegram деплой
завершается ошибкой. Между повторными попытками startup пересоздаёт aiohttp connector,
чтобы не сохранять состояние неудачного подключения. Контейнеру `bot-service`
больше не нужны WireGuard-конфиг, `NET_ADMIN`, собственные DNS-серверы или изменение
маршрутов.

## Меню команд

`src/channels/max/commands.py` и `src/channels/telegram/commands.py` держат меню
команд. Оно регистрируется только явным вызовом внутреннего API и не изменяется при
старте сервиса. Для MAX клиент использует специальный метод `PATCH /me/commands`.

В меню обоих ботов регистрируются только три команды: `/start` (регистрация),
`/help` (памятка) и `/admin_help` (вызов администратора). Их ведёт sender-service.
Выгрузки приёмной кампании и административный `/report` в публичное меню не входят.

В MAX и Telegram команда вызова администратора одинаково называется `/admin_help`.
Диспетчер sender-service сохраняет `/admin-help` как совместимый псевдоним.

При старте bot-service выполняет только read-only запросы `GET /me` к MAX и
`getMe` к Telegram, чтобы определить аккаунты, под которыми он авторизован.

Команды (`/bak`, `/plat`, `/mag`, `/magplat`, `/last`, `/lastp`, `/full`, `/stats`)
не переименовывались при переименовании priem-service: это пользовательский
интерфейс в мессенджере, а не внутреннее имя.

## Конфигурация

| Переменная | Назначение |
|---|---|
| `MAX_BOT_TOKEN`, `MAX_API_BASE` | доступ к API MAX |
| `MAX_WEBHOOK_SECRET` | начальный секрет вебхука MAX |
| `TELEGRAM_BOT_TOKEN` | доступ к Bot API |
| `TELEGRAM_WEBHOOK_SECRET` | начальный секрет вебхука Telegram |
| `TELEGRAM_MAX_MESSAGES_PER_SECOND` | token bucket отправки |
| `TELEGRAM_API_PROXY`, `TELEGRAM_API_BASE`, `TELEGRAM_API_IP_FAMILY`, `TELEGRAM_API_TIMEOUT_SECONDS` | сетевые обходы |
| `PRIEM_SERVICE_INTERNAL_URL` | команды статистики |
| `SENDER_SERVICE_INTERNAL_URL` | рассылки, callbacks, регистрация |
| `USERS_SERVICE_INTERNAL_URL` | профили пользователей бота |
| `INTERNAL_SERVICE_TOKEN`, `INTERNAL_HTTP_TIMEOUT_SECONDS` | внутренние вызовы |
| `AUTO_REGISTER_BOT_USERS` | автозаведение профилей (по умолчанию выключено) |
| `DATABASE_URL`, `BOT_DB_SCHEMA` | PostgreSQL, схема `bot` |
| `RABBITMQ_URL`, `RABBITMQ_EXCHANGE`, `RABBITMQ_ROUTING_KEY_*` | отгрузка аудита и хуков в logs-service |

## Запуск и тесты

```powershell
Copy-Item .env.example .env
docker compose up -d --build
```

Локальный compose поднимает сервис на `http://127.0.0.1:8020`, PostgreSQL и RabbitMQ.
Соседние сервисы не поднимаются — их адреса задаются в `.env`.

Без Docker:

```powershell
python -m venv .venv
./.venv/Scripts/pip install -r requirements-dev.txt
$env:PYTHONPATH='.'
./.venv/Scripts/python -m uvicorn src.main:app --host 127.0.0.1 --port 8020 --reload
./.venv/Scripts/python -m pytest tests -v
```

Для реального приёма вебхуков нужен публичный HTTPS-адрес: и MAX, и Telegram не
доставляют апдейты на localhost.
