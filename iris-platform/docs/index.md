# ИРИС — Информационный Ресурс Института для Студентов

Внутренняя система ИРИП: учёт пользователей и структуры института, приёмная
кампания, рассылки, боты MAX и Telegram, централизованные журналы.

Пользователь работает с единым Vue-интерфейсом; всё остальное скрыто за
`api-gateway`. Студенты и часть сотрудников общаются с системой через ботов и в
веб-интерфейс не заходят вовсе.

## Из чего состоит

Десять репозиториев в организации [`irip24`](https://github.com/irip24): восемь
runtime'ов, `iris-infra` с общей инфраструктурой и этот, платформенный.

```mermaid
flowchart LR
    U["Браузер"] --> FE["frontend<br/>Vue SPA + nginx edge"]
    M["MAX / Telegram"] --> BO
    FE --> G["api-gateway<br/>BFF, сессия, кэш, OpenAPI"]
    G --> US["users-service"]
    G --> PR["priem-service"]
    G --> SE["sender-service"]
    G --> BO["bot-service"]
    G --> LO["logs-service"]
    G --> FI["files-service"]

    PRS["priem-scheduler"] --> RD
    SES["sender-scheduler"] --> RD
    PR --> RD
    SE --> RD
    RD -. TaskIQ .-> PW["priem-worker"]
    RD -. TaskIQ .-> SEW["sender-worker"]
    BO --> MAXAPI["MAX API"]
    BO --> TGAPI["Telegram API"]
    US --> FI
    SE --> FI

    US & PR & SE & BO & LO & FI --> PG[("PostgreSQL<br/>standalone на хосте")]
    G --> RD[("Redis")]
    US & PR & SE & BO & FI --> KF[("RabbitMQ")]
    KF --> LC["logs-consumer"]
    LC --> PG
```

| Репозиторий | Ответственность | Префикс | Порт |
|---|---|---|---:|
| [api-gateway](services/gateway.md) | BFF, проверка сессии, proxy, rate limit, кэш, единый OpenAPI | `/api/gateway` | 8080 |
| [users-service](services/users.md) | профили, аккаунты, оргструктура, роли, права, сессии | `/api/users` | 8010 |
| [priem-service](services/priem.md) | источники, снимки приёмной кампании, сравнения, выгрузки | `/api/priem` | 8000 |
| [sender-service](services/sender.md) | рассылки, диалоги, расписания, планы доставки | `/api/sender` | 8007 |
| [bot-service](services/bot.md) | вебхуки и исходящие вызовы MAX и Telegram | `/api/bot` | 8020 |
| [files-service](services/files.md) | реестр файлов и единственный доступ к приватному S3 | `/api/files` | 8050 |
| [logs-service](services/logs.md) | аудит, хуки ботов и приём событий RabbitMQ | `/api/logs` | 8030 |
| [frontend](services/frontend.md) | сборка и раздача Vue SPA, тонкий HTTP edge | — | 7777 |
| [iris-infra](services/infra.md) | общие Redis и RabbitMQ, Docker-сеть `iris` | — | 6379, 5672, 15672 |
| **iris-platform** | эта документация, скрипты, исходные данные | `/docs` | 8002 |

Каждый runtime поднимается **собственным** `docker-compose.yaml` и деплоится
**собственным** `.github/workflows/deploy.yml`. Команды «поднять всю систему» нет:
локально сервисы запускаются по одному, в проде их связывает Docker-сеть `iris`,
общие Redis и RabbitMQ из `iris-infra` и **standalone-PostgreSQL на хосте** —
контейнера с базой нет ни в одном репозитории. См. [«Деплой»](operations/deploy.md).

## С чего начать

<div class="grid cards" markdown>

- :material-rocket-launch: **[Быстрый старт](overview/quickstart.md)**

    Склонировать репозитории, поднять базу и нужные сервисы.

- :material-sitemap: **[Архитектура](architecture/index.md)**

    Границы сервисов, путь запроса, владение данными, модель доступа.

- :material-server: **[Эксплуатация](operations/index.md)**

    Конфигурация, деплой, миграционные скрипты, разбор инцидентов.

- :material-book-open-variant: **[Справочник](reference/permissions.md)**

    Каталог прав, HTTP-контракт, темы RabbitMQ, карта портов.

</div>

## Как устроена эта документация

Все разделы, включая «Сервисы», живут в `iris-platform/docs/` и версионируются
вместе. Сборка не читает файлы из соседних репозиториев, поэтому одинаково работает
в отдельном checkout'е, на CI и на сервере.

Если контракт или архитектура сервиса меняется, соответствующую страницу в
`docs/services/` нужно обновить отдельным или согласованным коммитом в `iris-platform`.

!!! tip "Собрать сайт локально"

    === "venv"

        ```powershell
        python -m venv .venv-docs
        ./.venv-docs/Scripts/pip install -r requirements-docs.txt
        ./.venv-docs/Scripts/mkdocs serve      # http://127.0.0.1:8000
        ```

    === "Docker"

        ```bash
        docker compose up -d                 # http://127.0.0.1:8001 — live-reload
        docker compose run --rm docs-build   # http://127.0.0.1:8002/docs/ — как в проде
        ```

        Compose этого репозитория поднимает **только** сайт документации:
        сервисы системы запускаются из своих репозиториев.

        В проде тот же `docs-site` публикуется на `irip24.ru/docs` — сайт
        собирается на сервере, см. [«Деплой»](operations/deploy.md#сайт-документации).

    `mkdocs build --strict` и локально, и в деплое падает на битой ссылке,
    якоре или ошибке конфигурации. Отсутствие других checkout'ов на результат не влияет.

    Mermaid-диаграммы Material подгружает с `unpkg.com` в браузере: в сети без
    внешнего доступа они останутся текстом.
