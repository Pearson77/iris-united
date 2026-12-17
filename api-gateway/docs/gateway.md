# api-gateway — маршрутизация, идентичность и кэш

Актуальное описание того, как публичный HTTP-запрос превращается во внутренний,
где принимается решение о доступе и почему шлюз не может стать местом бизнес-логики.

## Контекст и цель

После разъезда сервисов по репозиториям публичный контур системы должен остаться
одним. Иначе каждый сервис завёл бы собственную проверку сессии, собственный
CORS и собственный Swagger, а фронтенд — таблицу из шести адресов.

`api-gateway` — единственная прикладная точка входа. Nginx перед ним раздаёт SPA
и пересылает HTTP без бизнес-логики; всё остальное — здесь:

1. **Публичные префиксы** (`/api/users`, `/api/priem`, …) и снятие префикса перед
   upstream. Downstream-сервис не знает, под каким именем он опубликован.
2. **Идентичность**: проверка сессии в users-service и формирование доверенных
   заголовков `X-User-*`.
3. **Изоляция внутреннего контура**: `/internal/*` и Swagger отдельных сервисов
   наружу не выходят.
4. **Кэш и rate limit** в общем Redis.
5. **Единый OpenAPI**, собранный по HTTP-контрактам, а не импортом чужих приложений.

Шлюз намеренно не знает, что означает то или иное право. Он передаёт эффективный
набор permissions вниз и не интерпретирует его.

## Таблица маршрутов

Маршруты объявлены в `src/routing.py` и параметризованы `API_GATEWAY_*_SERVICE_URL`.

| `name` | Публичный префикс | Upstream по умолчанию | Auth | Публичные пути |
|---|---|---|---|---|
| `users` | `/api/users` | `http://users-service:8010` | нет¹ | все |
| `priem` | `/api/priem` | `http://priem-service:8000` | да | `/health` |
| `sender` | `/api/sender` | `http://sender-service:8007` | да | `/health` |
| `bot` | `/api/bot` | `http://bot-service:8020` | да | `/webhook`, `/webhook/telegram` |
| `logs` | `/api/logs` | `http://logs-service:8030` | да | `/health` |
| `files` | `/api/files` | `http://files-service:8050` | да | `/health` |

¹ users-service владеет `/login`, `/refresh`, `/logout` и сам проверяет все свои
защищённые маршруты. Если бы шлюз вызывал `/verify` перед `/login`, вход зависел бы
от наличия сессии — то есть был бы невозможен.

`name` — не только подпись. Это одновременно namespace кэша, bucket rate-limit и
префикс компонентов в сводном OpenAPI (`priem__Item`). Переименование маршрута
меняет всё три вещи разом и сбрасывает кэш.

### Что закрыто всегда

`ServiceRoute.is_blocked` возвращает 404 для `/internal`, `/internal/*`, `/docs`,
`/redoc` и `/openapi.json` любого downstream-сервиса. Это структурный запрет, а не
настройка: внутренние API защищены ещё и `INTERNAL_SERVICE_TOKEN`, но наружу они не
публикуются в принципе.

## Путь запроса

```mermaid
flowchart TD
    R["Запрос /api/priem/stats/daily/latest"] --> M{"find_service"}
    M -->|нет маршрута| N404["404"]
    M --> B{"is_blocked"}
    B -->|/internal, /docs| N404
    B --> A{"requires_auth"}
    A -->|да| V["users-service GET /verify"]
    V -->|4xx/5xx| E["ответ users-service как есть"]
    V -->|ok| RL
    A -->|публичный путь| RL{"rate limit"}
    RL -->|превышен| T429["429 + Retry-After"]
    RL --> C{"кэш GET"}
    C -->|HIT| H["ответ из Redis"]
    C -->|MISS| U["upstream /stats/daily/latest"]
    U --> S["стриминг ответа + запись в кэш"]
```

### Идентичность

`AuthVerifier` (`src/security.py`) вызывает `GET {users_service_url}/verify`,
передавая только `cookie`, `authorization`, `user-agent`, `X-Real-IP` и
`X-Original-Uri`. Ответ users-service — источник всех пяти заголовков:

| Заголовок | Содержимое |
|---|---|
| `X-User-Id` | идентификатор профиля |
| `X-User-Name` | логин |
| `X-User-Roles` | коды ролей |
| `X-User-Highest-Role` | роль с максимальным `level` — **только подпись** |
| `X-User-Permissions` | **эффективный** набор прав: замыкание `implies` с раскрытым `system.admin` |

Клиентские `x-user-*`, `host`, `x-real-ip`, `x-forwarded-*` вырезаются из запроса
**до** подстановки доверенных (`_SPOOFABLE` в `src/proxy.py`). Подделать личность
заголовком нельзя: шлюз не пересылает входящие значения ни при каких условиях.

Downstream-сервису достаточно проверки вхождения в `X-User-Permissions` — раскрывать
`implies` заново не нужно. Там, где решение зависит от области (чья это рассылка, к
каким кафедрам привязан человек), сервис запрашивает актуальный контекст у
users-service под `X-Internal-Token`, а не доверяет заголовкам.

Ошибка проверки возвращается клиенту **как есть**, с телом и кодом users-service.
Недоступность самого users-service — 503.

### Тело запроса и ответа

Запрос и ответ передаются потоково (`request.stream()` → `client.send(stream=True)`),
поэтому загрузка файла на 1 ГБ не буферизуется в памяти шлюза. Исключение —
кэшируемый JSON: он читается целиком, но только после проверок размера и типа.

`Accept-Encoding` принудительно ставится в `identity`: шлюз работает с несжатым
телом, сжатие — задача edge.

Таймаут upstream превращается в 504, сетевая ошибка — в 502. Оба — с JSON-телом.

## Кэш

| Условие | Значение |
|---|---|
| Метод | только `GET` |
| TTL | `API_GATEWAY_CACHE_TTL_SECONDS` (15 с по умолчанию), `0` выключает кэш маршрута |
| Тип ответа | только `application/json` / `*+json`, статус 200 |
| Не кэшируется | `Set-Cookie`, `Cache-Control: no-store\|private`, запросы с `Range`, запросы с `Cache-Control: no-cache\|no-store` |
| Размер | больше `API_GATEWAY_CACHE_MAX_BODY_BYTES` (2 МиБ) — отдаётся, но не сохраняется |

Ответ маркируется заголовком `X-Gateway-Cache`: `HIT`, `MISS` или `BYPASS`.

**Ключ кэша** — sha256 от `{service, version, path, query, principal, accept-language}`.
`principal` для вошедшего пользователя — это не только `user_id`, но и отпечаток его
ролей и прав (`_identity_cache_principal`). Отзыв роли меняет отпечаток, значит
меняет ключ: старый ответ не может быть отдан после понижения доступа даже в пределах
TTL. Для анонима principal — хеш cookie/authorization либо IP.

**Инвалидация** — версионированием namespace: успешный не-GET по маршруту
увеличивает `version` этого сервиса, и все прежние ключи становятся недостижимы.
Точечного удаления нет и не нужно.

## Rate limit

Fixed window в Redis (Lua-скрипт `INCR` + `EXPIRE`). Bucket выбирается по маршруту:

| Bucket | Когда | Переменная | По умолчанию |
|---|---|---|---:|
| `auth` | `/api/users/login`, `/api/users/refresh` | `API_GATEWAY_AUTH_RATE_LIMIT_REQUESTS` | 20 |
| `webhook` | `/api/bot/webhook`, `/api/bot/webhook/telegram` | `API_GATEWAY_WEBHOOK_RATE_LIMIT_REQUESTS` | 300 |
| имя маршрута | всё остальное | `API_GATEWAY_RATE_LIMIT_REQUESTS` | 120 |

Окно — `API_GATEWAY_RATE_LIMIT_WINDOW_SECONDS` (60 с). Счётчик ведётся по
`bucket:principal`, где principal — `user:<id>` для вошедшего и `ip:<addr>` иначе.
Каждый ответ несёт `X-RateLimit-Limit`, `-Remaining`, `-Reset`; при превышении —
429 и `Retry-After`.

## Состояние: Redis и fallback

`GatewayStore` держит кэш, версии namespace и счётчики лимитов. Если Redis
недоступен:

- `API_GATEWAY_REDIS_REQUIRED=false` — процесс переходит на in-process fallback.
  Это режим разработки: между репликами кэш и лимиты в нём не разделяются, то есть
  лимит фактически умножается на число реплик;
- `API_GATEWAY_REDIS_REQUIRED=true` (production override) — старт падает.

Текущий backend виден в `GET /api/gateway/health` полем `state_backend`.

## Сводный OpenAPI

`OpenAPIAggregator` параллельно тянет `{upstream}/openapi.json` каждого сервиса и
склеивает схемы. Импорта чужих FastAPI-приложений нет — только HTTP-контракт,
поэтому шлюзу не нужны зависимости downstream-сервисов.

При склейке:

- пути `/internal*` выбрасываются;
- каждый путь получает публичный префикс маршрута;
- `operationId` и все компоненты префиксуются именем сервиса (`priem__Item`), иначе
  одноимённые схемы разных сервисов затирали бы друг друга;
- операции размечаются тегом-заголовком маршрута и, если путь защищён, схемой
  безопасности `GatewaySession` (cookie `users_access`);
- недоступные сервисы не роняют сборку — их имена уходят в `x-unavailable-services`.

Результат кэшируется на `API_GATEWAY_OPENAPI_CACHE_TTL_SECONDS` (60 с) и отдаётся на
`/api/openapi.json`, `/api/docs`, `/api/redoc`.

!!! note "Почему под `/api`, а не в корне"
    Публично корневой `/docs` отдан сайту документации платформы
    (`iris-platform`), и Swagger шлюза живёт на `irip24.ru/api/docs`. Префикс
    задан в самом шлюзе, а не rewrite'ом на edge: страница Swagger ссылается на
    схему абсолютным путём, и при переписывании пути на edge эта ссылка указывала
    бы в SPA. Заодно `127.0.0.1:8080/api/docs` при отладке работает ровно так же,
    как публичный адрес.

## Собственные endpoint'ы

| Метод | Путь | Доступ | Назначение |
|---|---|---|---|
| `GET` | `/api/gateway/health` | публичный | liveness шлюза и имя backend'а состояния |
| `GET` | `/api/gateway/services/health` | сессия | параллельный опрос `/health` всех upstream; 503, если хоть один упал |
| `GET` | `/api/openapi.json`, `/api/docs`, `/api/redoc` | публичный | сводная документация |
| `GET` | `/` | публичный | редирект на `/api/docs` |

## Конфигурация

Все переменные — с префиксом `API_GATEWAY_` (`src/config.py`, pydantic-settings).

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `*_SERVICE_URL` | имена сервисов Compose | адреса upstream |
| `REDIS_URL` | `redis://redis:6379/0` | общее состояние |
| `REDIS_REQUIRED` | `false` | запрет in-process fallback |
| `CACHE_TTL_SECONDS` | `15` | TTL ответов; `0` — выключить |
| `OPENAPI_CACHE_TTL_SECONDS` | `60` | TTL сводной схемы |
| `CACHE_MAX_BODY_BYTES` | `2097152` | верхняя граница кэшируемого тела |
| `RATE_LIMIT_REQUESTS` / `_WINDOW_SECONDS` | `120` / `60` | общий лимит |
| `AUTH_RATE_LIMIT_REQUESTS` | `20` | лимит входа |
| `WEBHOOK_RATE_LIMIT_REQUESTS` | `300` | лимит вебхуков |
| `CONNECT_TIMEOUT_SECONDS` | `5` | соединение с upstream |
| `REQUEST_TIMEOUT_SECONDS` | `180` | ответ upstream |
| `HEALTH_TIMEOUT_SECONDS` | `3` | опрос `/health` |

## Эксплуатация

- Шлюз не публикуется наружу напрямую: в Compose порт привязан к `127.0.0.1`, а
  внешний трафик приходит через frontend-edge по приватной сети. Поэтому
  `client_ip()` доверяет `X-Real-IP`.
- Добавление сервиса — это новая запись в `build_service_routes` и новая переменная
  `API_GATEWAY_<NAME>_SERVICE_URL`. Ничего больше: кэш, лимиты, health и OpenAPI
  подхватят маршрут сами.
- Смена `name` маршрута — ломающее изменение: меняются ключи кэша, bucket лимита и
  `operationId` в сводной схеме. Клиенты, завязанные на `operationId`, это заметят.

## Тесты

```powershell
python -m pytest tests -q
```

`tests/test_routing.py` фиксирует снятие префикса и запрет internal, `test_proxy.py` —
вырезание подделанных `X-User-*`, кэш HIT/MISS и инвалидацию после `POST`,
`test_openapi.py` — namespace-ing и фильтрацию internal, `test_store.py` — лимиты и
версии namespace.
