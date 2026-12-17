# bot-service

## Мини-приложение MAX

В кабинете MAX привяжите к боту HTTPS-адрес портала с параметром `?via=max`. Для демостенда это `https://hack.irip24.ru/?via=max`. В окружении бота укажите `MAX_BOT_TOKEN` и `MAX_BOT_USERNAME`, подключите вебхук для `bot_started` и `message_created`.

В личном диалоге отправьте `/app`. Кнопки `open_app` передают `proactive` или `requests` через `start_param`. Портал проверяет обычную сессию и права пользователя. При первом входе потребуется авторизация. Меню также появляется при запуске без токена привязки и по `/help`.

Проверка без подключения MAX — `python -m pytest -q tests/test_max_app.py` из каталога сервиса. Тест проверяет обе кнопки и отсутствие меню в группе.

Единый шлюз к API MAX и Telegram. Сервис хранит токены мессенджеров, принимает
вебхуки, проверяет их подписи и передаёт доменные события в priem-service и
sender-service. Порт — `8020`, внешний префикс — `/api/bot`, схема БД — `bot`.

Маршрутизация событий, лимиты и сетевые обходы — в [docs/bot.md](docs/bot.md)

## Ответственность

- регистрация и удаление вебхуков;
- приём событий MAX и Telegram;
- отправка, изменение и удаление сообщений по внутреннему API;
- пересылка команд статистики в priem-service;
- пересылка регистрации сотрудников и ответов на рассылки в sender-service;
- публикация аудита и хуков в logs-service через RabbitMQ; raw-логи остаются в Docker stdout и читаются Dozzle.

Другие сервисы не обращаются к API мессенджеров напрямую.

## Маршруты

| Метод | Путь | Назначение |
|---|---|---|
| `POST` | `/api/bot/webhook` | вебхук MAX |
| `POST` | `/api/bot/webhook/telegram` | вебхук Telegram |
| `GET` | `/api/bot/webhooks` | сохранённые настройки обоих вебхуков |
| `PUT/DELETE` | `/api/bot/webhooks/{channel}` | изменение настройки или отписка сохранённого URL |
| `GET/DELETE` | `/api/bot/webhooks/{channel}/remote` | просмотр и удаление фактических подписок провайдера |
| `POST` | `/api/bot/webhooks/{channel}/register` | регистрация вебхука у провайдера |
| `GET/PUT` | `/api/bot/profiles/{channel}` | просмотр и изменение имени и описания бота |
| `POST/DELETE` | `/api/bot/profiles/{channel}/avatar` | замена или удаление аватара бота |
| `POST` | `/internal/{channel}/messages` | отправка сообщения |
| `PUT/DELETE` | `/internal/{channel}/messages/{id}` | изменение или удаление сообщения |
| `POST` | `/internal/telegram/messages/with-file` | отправка файла в Telegram |
| `POST` | `/internal/max/uploads` | загрузка файла в MAX |
| `POST` | `/internal/{channel}/callbacks/{id}/answer` | подтверждение callback |

Публичные маршруты управления используют права `bots.view.global` и
`bots.manage.global`. Маршруты `/internal/*` требуют `X-Internal-Token` и не
проксируются gateway.

## Конфигурация

Основные переменные находятся в `.env.example`. `MAX_BOT_TOKEN` и
`TELEGRAM_BOT_TOKEN` принадлежат только этому сервису. URL и секреты вебхуков после
первичной инициализации хранятся в `bot.webhook_configs` и редактируются через API.

## Запуск и тесты

```powershell
cd bot-service
python -m venv .venv
./.venv/Scripts/pip install -r requirements-dev.txt
cp .env.example .env
$env:PYTHONPATH='.'
./.venv/Scripts/python -m uvicorn src.main:app --host 127.0.0.1 --port 8020 --reload
./.venv/Scripts/python -m pytest tests -v
```

Для локального приёма вебхуков требуется публичный HTTPS-адрес.

## Telegram через host network в production

Сам `bot-service` остаётся в общей Docker-сети `iris`: это сохраняет DNS-имена
PostgreSQL, RabbitMQ и соседних сервисов. Только HTTPS-туннели к
`api.telegram.org:443` проходят через сервис `telegram-egress` с
`network_mode: host`.

Deploy определяет gateway сети `iris`, запускает на нём закрытый CONNECT-прокси и
передаёт его адрес в `TELEGRAM_API_PROXY`. Прокси слушает только внутренний адрес
Docker bridge, принимает только `CONNECT api.telegram.org:443` и использует
исходящий IPv4-маршрут хоста. Healthcheck идёт через собственный слушающий сокет
прокси и завершает TLS handshake с Telegram внутри туннеля. Публичный порт на VPS
не открывается; WireGuard-конфиг и `NET_ADMIN` контейнеру больше не требуются.

Firewall хоста должен пропускать трафик из bridge-сети `iris` на порт прокси —
подробности в [docs/bot.md](docs/bot.md#сетевая-доступность-telegram).
