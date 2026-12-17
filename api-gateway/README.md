# api-gateway

Самостоятельный BFF и прокси-шлюз ИРИС. Это единственная прикладная точка
входа для публичных API; web-контейнер перед ним только раздаёт SPA и пересылает
HTTP без бизнес-логики.

Маршруты, контракт заголовков и правила кэша — в [docs/gateway.md](docs/gateway.md)

## Контракты

- Сохраняет публичные префиксы `/api/users`, `/api/priem`, `/api/sender`,
  `/api/bot`, `/api/logs`, `/api/files` и удаляет префикс перед upstream.
- Для защищённых API проверяет cookie через `users-service GET /verify`, удаляет
  входящие `X-User-*` и формирует доверенные заголовки из ответа users-service.
- `/internal/*`, а также отдельные Swagger/OpenAPI каждого downstream-сервиса,
  через шлюз не публикуются.
- Тела запросов и ответов передаются потоково, поэтому загрузки до 1 ГБ не
  буферизуются шлюзом.
- JSON-ответы `GET` кэшируются в Redis отдельно для пользователя и сервиса.
  Успешная изменяющая операция увеличивает версию namespace этого сервиса.
- Fixed-window rate limiter хранится в Redis; лимиты входа и вебхуков вынесены
  отдельно. Ответы содержат `X-RateLimit-*`, а при превышении — `429` и
  `Retry-After`.
- Единая документация: `/api/docs`, `/api/redoc`, `/api/openapi.json`. Схемы
  компонентов namespace-ятся именем сервиса, internal-операции отфильтровываются.
  Префикс `/api` не косметика: корневой `/docs` публично отдан документации
  платформы (`iris-platform`), и адрес схемы внутри Swagger обязан совпадать с
  публичным.

## BFF endpoints

| Метод | Путь | Доступ | Назначение |
|---|---|---|---|
| `GET` | `/api/gateway/health` | публичный | liveness шлюза и backend состояния |
| `GET` | `/api/gateway/services/health` | сессия | единый health-срез downstream-сервисов |

## Локальная проверка

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
uvicorn src.main:app --host 127.0.0.1 --port 8080
```

Если Redis недоступен и `API_GATEWAY_REDIS_REQUIRED=false`, процесс использует
in-memory fallback. Он предназначен только для разработки: между репликами
лимиты и кэш в таком режиме не разделяются.
