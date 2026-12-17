# frontend

Vue 3 SPA системы ИРИС и тонкий статический edge на nginx. Порт — `7777`.
Единственный адрес, который знает интерфейс, — `api-gateway`.

Структура приложения, модель навигации и правила гейтинга по правам —
в [docs/frontend.md](docs/frontend.md).

## Состав

- SPA: Vue 3 + TypeScript, Pinia, vue-router, сборка Vite;
- edge: nginx раздаёт `dist`, проксирует единый `/api/*` на
  `api-gateway:8080`, а `/docs` — на `docs-site:8002`, сайт документации
  платформы из репозитория `iris-platform`;
- `src/config/navigation.ts` — единственный источник маршрутов, меню, редиректов и
  хлебных крошек.

Фронтенд ничего не защищает: скрытая кнопка — удобство, решение всегда за бэкендом.

## Разработка

```powershell
npm ci
npm run dev
```

Vite слушает `127.0.0.1:5173` и проксирует единый `/api/*` на gateway. Адрес переопределяется переменной
`GATEWAY_URL` (по умолчанию `http://127.0.0.1:8080`).

Рабочий бэкенд поднимается из репозитория `iris-platform`.

```powershell
npm run typecheck
npm run build
```

## Запуск в контейнере

```powershell
docker compose up -d --build
```

Собирает образ и поднимает edge на `http://localhost:7777`. Backend при этом не
поднимается. Для автономного запуска имена `api-gateway` и `docs-site`
подставляются через `extra_hosts`; в общей Docker-сети nginx обновляет их адреса
динамически и не падает, если соседний сервис временно отсутствует.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `API_GATEWAY_ADDR` | `host-gateway` | куда указывает имя `api-gateway`; для шлюза в другом compose-проекте укажите его IP |
| `DOCS_SITE_ADDR` | `host-gateway` | то же для сайта документации (`iris-platform`, порт 8002) |
| `FRONTEND_IMAGE` | `irip24/frontend:local` | имя собираемого образа |
