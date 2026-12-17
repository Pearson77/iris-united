# HTTP-контракт

## Публичные префиксы

Принадлежат `api-gateway`. Downstream-сервис получает путь **без** префикса и о
нём не знает.

| Префикс | Сервис | Требует сессию | Публичные пути |
|---|---|---|---|
| `/api/users` | users-service | нет¹ | все |
| `/api/priem` | priem-service | да | `/health` |
| `/api/sender` | sender-service | да | `/health` |
| `/api/bot` | bot-service | да | `/webhook`, `/webhook/telegram` |
| `/api/logs` | logs-service | да | `/health` |
| `/api/files` | files-service | да | `/health` |
| `/api/gateway` | сам шлюз | `/health` — нет, `/services/health` — да | — |

¹ users-service владеет `/login`, `/refresh`, `/logout` и сам проверяет свои
защищённые маршруты. Иначе вход зависел бы от наличия сессии.

Плюс сводная документация без префикса: `/openapi.json`, `/docs`, `/redoc`.

## Всегда закрыто

`ServiceRoute.is_blocked` возвращает **404** независимо от токена и сессии:

- `/<prefix>/internal` и `/<prefix>/internal/*`;
- `/<prefix>/docs`, `/<prefix>/redoc`, `/<prefix>/openapi.json`.

Второе не косметика: сводный OpenAPI намеренно скрывает internal-операции, и
прямой доступ к схеме сервиса обошёл бы эту фильтрацию.

## Заголовки

### Шлюз → сервис

Формируются **только** из ответа `GET /api/users/verify`. Одноимённые клиентские
заголовки вырезаются до подстановки.

| Заголовок | Содержимое |
|---|---|
| `X-User-Id` | идентификатор профиля |
| `X-User-Name` | логин |
| `X-User-Roles` | коды ролей через запятую |
| `X-User-Highest-Role` | роль с максимальным `level` — только подпись |
| `X-User-Permissions` | **эффективный** набор прав через запятую |
| `X-Real-IP`, `X-Forwarded-For` | адрес клиента |
| `X-Forwarded-Proto`, `X-Forwarded-Host` | исходная схема и хост |
| `X-Forwarded-Prefix` | публичный префикс маршрута |

`X-User-Permissions` — замыкание графа `implies` с раскрытым `system.admin`.
Сервису достаточно проверки вхождения.

### Вырезаются из клиентского запроса

`host`, `x-real-ip`, `x-forwarded-for`, `x-forwarded-host`, `x-forwarded-proto`,
`x-user-id`, `x-user-name`, `x-user-roles`, `x-user-highest-role`,
`x-user-permissions`, плюс hop-by-hop (`connection`, `keep-alive`,
`transfer-encoding`, `upgrade`, …).

`Accept-Encoding` принудительно ставится в `identity`.

### Сервис → сервис

| Заголовок | Значение |
|---|---|
| `X-Internal-Token` | `INTERNAL_SERVICE_TOKEN`, общий на систему |

### Ответ шлюза

| Заголовок | Значения |
|---|---|
| `X-Gateway-Cache` | `HIT`, `MISS`, `BYPASS` |
| `X-RateLimit-Limit`, `-Remaining`, `-Reset` | состояние лимита |
| `Retry-After` | только при 429 |

## Cookie

| Имя | TTL | Свойства |
|---|---|---|
| `users_access_token` | 15 мин | httpOnly, `Secure` в проде, `SameSite=lax` |
| `users_refresh_token` | 30 дней | то же |

Токены непрозрачные и серверные, не JWT — отзыв мгновенный.

## Коды ответов

| Код | Кто вернул | Значение |
|---|---|---|
| 401 | сервис / users-service | нет сессии либо пустой набор прав |
| 403 | сервис | прав не хватает; либо неверный `X-Internal-Token` |
| 404 | шлюз | маршрут не найден **или** заблокирован |
| 413 | nginx-edge | превышен `client_max_body_size` |
| 429 | шлюз | лимит; в ответе `Retry-After` |
| 502 | шлюз | upstream недоступен |
| 503 | шлюз | недоступен users-service — проверить сессию нечем |
| 504 | шлюз | upstream молчал дольше 180 с |

Ошибка проверки сессии возвращается клиенту **как есть** — с телом и кодом
users-service.

## Rate limit

Fixed window, счётчик по `bucket:principal`.

| Bucket | Когда | По умолчанию |
|---|---|---:|
| `auth` | `/api/users/login`, `/api/users/refresh` | 20 |
| `webhook` | `/api/bot/webhook`, `/api/bot/webhook/telegram` | 300 |
| имя маршрута | всё остальное | 120 |

Окно — 60 с. Principal: `user:<id>` для вошедшего, `ip:<addr>` иначе.

## Кэш

Кэшируется только `GET`, только `application/json` / `*+json`, только статус 200.

**Не кэшируется:** ответы с `Set-Cookie`, `Cache-Control: no-store|private`,
запросы с `Range` или `Cache-Control: no-cache|no-store`. Тела больше 2 МиБ
отдаются, но не сохраняются.

**Ключ** — sha256 от `{сервис, версия namespace, путь, query, принципал,
accept-language}`. Принципал вошедшего включает отпечаток его ролей и прав:
отзыв роли меняет ключ немедленно.

**Инвалидация** — успешный не-GET увеличивает версию namespace сервиса.

## Внутренние API

Требуют `X-Internal-Token`, снаружи недоступны.

| Сервис | Маршрут | Кто зовёт |
|---|---|---|
| users-service | `GET /internal/profiles/{id}/authorization` | sender, priem |
| users-service | `POST /internal/profiles/scope-info` | sender (снимок принадлежности для области видимости переписки) |
| users-service | `POST /internal/study-groups/search` | sender (подбор учебной группы по вводу человека в боте) |
| users-service | `POST /internal/registration/approve` | sender (создание студента по одобренной заявке или привязка к профилю) |
| users-service | `POST /internal/bot-users` | bot |
| priem-service | `POST /internal/bot-commands` | bot |
| sender-service | `POST /internal/callbacks` | bot |
| sender-service | `POST /internal/bot-commands` | bot |
| sender-service | `POST /internal/bot-started` | bot |
| sender-service | `POST /internal/inbound-messages` | bot |
| bot-service | `POST /internal/{channel}/messages` | sender, priem |
| bot-service | `PUT\|DELETE /internal/{channel}/messages/{id}` | sender |
| bot-service | `POST /internal/telegram/messages/with-file` | sender |
| bot-service | `POST /internal/max/uploads` | sender |
| bot-service | `POST /internal/{channel}/callbacks/{id}/answer` | sender |
| files-service | `POST /internal/files`, `/internal/files/register` | users, sender |
| files-service | `GET\|PUT /internal/files/{id}[/content]` | users, sender |
| files-service | `POST /internal/files/{id}/copy` | sender |
| files-service | `DELETE /internal/files/{id}` | users, sender |

## Сводный OpenAPI

Шлюз параллельно тянет `{upstream}/openapi.json` и склеивает схемы — без импорта
чужих приложений.

При склейке пути `/internal*` выбрасываются, каждый путь получает публичный
префикс, `operationId` и компоненты префиксуются именем сервиса (`priem__Item`),
защищённые операции размечаются схемой `GatewaySession`. Недоступные сервисы не
роняют сборку — их имена уходят в `x-unavailable-services`.

Результат кэшируется на 60 с.

!!! warning "`operationId` зависит от имени маршрута"
    Смена `name` маршрута в шлюзе — ломающее изменение для клиентов,
    сгенерированных по схеме: меняются и `operationId`, и имена компонентов.
