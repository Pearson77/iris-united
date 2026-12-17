# Документация ИРИС

Схемы, справочник сервисов и инструменты импорта. Исходные таблицы в демонстрационную копию не входят.

```powershell
python -m venv .venv-docs
./.venv-docs/Scripts/pip install -r requirements-docs.txt
./.venv-docs/Scripts/mkdocs serve      # http://127.0.0.1:8000
```

Или контейнером, без установки Python:

```bash
docker compose up -d                    # http://127.0.0.1:8001 — live-reload
docker compose run --rm docs-build      # собрать site/
```

Порт 8002 (`docs-site`) отдаёт собранный `site/` под nginx — ровно то, что
публикуется на `irip24.ru/docs`. До первой сборки он возвращает 404.

## Разделы документации

| Раздел | Что внутри |
|---|---|
| [Обзор](docs/index.md) | карта репозиториев, быстрый старт, глоссарий |
| [Архитектура](docs/architecture/index.md) | границы, путь запроса, владение данными, модель доступа, наблюдаемость |
| [Сервисы](docs/services/index.md) | модели данных, маршруты, права и ограничения каждого сервиса |
| [Эксплуатация](docs/operations/index.md) | запуск, конфигурация, деплой, скрипты, разбор инцидентов |
| [Справочник](docs/reference/permissions.md) | каталог прав, HTTP-контракт, темы RabbitMQ, порты |

### Как собирается раздел «Сервисы»

Страницы сервисов — обычные Git-файлы в `docs/services/`. Они собираются вместе
с остальным сайтом и не копируются из runtime-репозиториев. Изменения контракта
или архитектуры сервиса нужно сопровождать правкой соответствующей страницы
в `iris-platform`.

> Mermaid-диаграммы Material подгружает с `unpkg.com` в браузере. В сети без
> внешнего доступа блоки останутся текстом; сам сайт при этом работает. Если
> нужен полностью автономный сайт — положите `mermaid.min.js` в
> `docs/assets/` и подключите его через `extra_javascript` в `mkdocs.yml`.

## Скрипты и данные

[scripts](scripts) — разовые миграционные и backfill-скрипты; перед `--apply`
всегда выполняйте dry-run и резервную копию PostgreSQL. Каждый скрипт обращается к
БД напрямую и рассчитан на запуск с хоста, а не из контейнера. Описание каждого —
в [docs/operations/scripts.md](docs/operations/scripts.md).

## Как запустить сами сервисы

У каждого репозитория свой автономный compose: он поднимает этот сервис и его
локальные Redis и RabbitMQ, но не соседей — их адреса задаются в `.env`.

**PostgreSQL контейнером не поднимается нигде**: база работает standalone, а
контейнеры доходят до неё через `postgres:host-gateway`. Поднимите её отдельно
до первого запуска.

```bash
cd ../priem-service
cp .env.example .env       # заполнить CHANGE_ME
docker compose up -d --build
curl -s localhost:8000/health
```

Общие Redis и RabbitMQ для связки нескольких сервисов даёт репозиторий
`iris-infra`. Единого способа поднять всю систему одной командой нет — см.
[docs/operations/local.md](docs/operations/local.md) и
[docs/operations/deploy.md](docs/operations/deploy.md).
