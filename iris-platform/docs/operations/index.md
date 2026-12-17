# Эксплуатация

Всё, что нужно, чтобы запустить систему, настроить её и починить.

<div class="grid cards" markdown>

- :material-laptop: **[Локальный запуск](local.md)**

    Как поднять сервис, как связать несколько, частые проблемы.

- :material-cog: **[Конфигурация](configuration.md)**

    Переменные окружения, что с чем обязано совпадать.

- :material-cloud-upload: **[Деплой](deploy.md)**

    Production-оверлеи, секреты и обязательный quality gate.

- :material-console: **[Скрипты](scripts.md)**

    Разовые миграции и backfill, порядок безопасного запуска.

- :material-lifebuoy: **[Разбор инцидентов](runbook.md)**

    Симптом → причина → что проверить.

</div>

!!! info "Команды выполняются в репозитории сервиса"
    Единого места, откуда управляется вся система, нет: у каждого сервиса свой
    `docker-compose.yaml`, и `docker compose` работает в его каталоге.
    `iris-platform` запускает только сайт документации.

## Ежедневное

```bash
# Состояние конкретного сервиса
cd ../priem-service && docker compose ps

# Здоровье через шлюз
curl -s localhost:7777/api/gateway/health
curl -s -b cookies.txt localhost:7777/api/gateway/services/health   # нужна сессия

# Логи
docker compose logs --tail=200 -f priem-service priem-worker priem-scheduler

# Пересборка после правки кода
docker compose up -d --build
```

## Правила, о которых легко забыть

!!! warning "Фоновые процессы обновляются вместе с API"
    `priem-service`, `priem-worker` и `priem-scheduler` — один образ.
    Один compose-деплой должен обновлять все три процесса домена.

!!! warning "bot-service — одна реплика"
    Лимит скорости Telegram живёт в процессе. Вторая реплика удвоит фактическую
    скорость отправки и уронит большую рассылку в 429.

!!! warning "Перед скриптом — дамп"
    Скрипты из [`scripts/`](scripts.md) пишут в базу напрямую, минуя сервисы.
    Откатить их можно только восстановлением из дампа.

!!! warning "Пустой `INTERNAL_SERVICE_TOKEN` отключает проверку"
    Внутренние маршруты пропускают всех, если токен пуст. `priem-service` роняет
    старт в production без него; у остальных такой защиты нет.

## Порядок запуска

Внутри одного репозитория зависимости выражены healthcheck'ами, и
`docker compose up -d` поднимает его сервисы в правильном порядке.

HTTP healthcheck наследует только API-процесс. Миграции, TaskIQ worker/scheduler
и `logs-consumer` запускаются из того же образа другой командой, поэтому Compose
явно отключает у них HTTP-проверку: отсутствие HTTP-сервера не должно делать
исправный фоновый процесс `unhealthy`.

Между репозиториями такой связи нет — порядок держите сами. Сервис поднимется и
без соседей, но вызовы к ним будут падать, пока те не появятся:

```
postgres, redis, rabbitmq
  → files-service
    → users-service
      → priem-service, sender-service, logs-service
        → bot-service
          → api-gateway
            → frontend
```

`files-service` идёт раньше users-service, потому что тот обращается к нему за
аватарами; `bot-service` — после доменов, которым он пересылает события.
