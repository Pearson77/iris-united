# Наблюдаемость ИРИС: Dozzle и Beszel

Операционный контур состоит только из Dozzle и Beszel. Grafana, Prometheus,
Loki, Alloy, Alertmanager, cAdvisor, Node Exporter, Blackbox Exporter, Redis
Exporter и Postgres Exporter больше не входят в deployment.

Бизнес-аудит остаётся отдельным контуром: события `audit.actions` и `bot.hooks`
идут через RabbitMQ в `logs-consumer` и PostgreSQL. Контейнерные логи в Dozzle
не доказывают факт выполнения бизнес-действия.

## Компоненты

| Компонент | Образ | Host port | Данные |
|---|---|---:|---|
| Dozzle | `amir20/dozzle:v10.6.12` | `127.0.0.1:8082` | `dozzle-data` |
| Beszel Hub | `henrygd/beszel:0.18.7` | `127.0.0.1:8090` | `beszel-data` |
| Beszel Agent | `henrygd/beszel-agent:0.18.7` | Unix socket | `beszel-agent-data` |

Dozzle читает Docker stdout и показывает live CPU/RAM/network. Actions,
browser shell и MCP отключены. Beszel хранит историю ресурсов и алерты; Hub и
Agent общаются через именованный Unix socket.

## Публичный доступ

Docker публикует UI только на loopback. Host nginx открывает:

- `https://irip24.ru/dozzle/`;
- `https://irip24.ru/beszel/`.

Dozzle защищён nginx Basic Auth. У Beszel нет дополнительной аутентификации на
edge: вход и управление сессией выполняет сам Beszel.

Создание файла на Ubuntu:

```bash
sudo apt-get install apache2-utils
sudo install -d -m 0750 -o root -g www-data /home/secrets/nginx
sudo htpasswd -c /home/secrets/nginx/observability.htpasswd mikhail
sudo chown root:www-data /home/secrets/nginx/observability.htpasswd
sudo chmod 0640 /home/secrets/nginx/observability.htpasswd
```

Basic Auth файл требуется только для Dozzle. Проверка после деплоя:

```bash
curl -I https://irip24.ru/dozzle/  # ожидается 401 без пароля
curl -u mikhail -I https://irip24.ru/dozzle/
curl -I https://irip24.ru/beszel/  # страница входа самого Beszel
```

## Первичная привязка Beszel Agent

Первый deploy поднимает Hub без Agent.

1. Откройте `/beszel/` и создайте пользователя Beszel.
2. В **Add System** задайте имя VPS и Host `/beszel_socket/beszel.sock`.
3. Сохраните выданные значения на VPS:

   ```bash
   sudo install -d -m 0700 /home/secrets/env
   sudo install -m 0600 /dev/null /home/secrets/env/beszel-agent.env
   sudo editor /home/secrets/env/beszel-agent.env
   ```

   ```dotenv
   KEY="ssh-ed25519 ..."
   TOKEN=...
   ```

4. Повторите deploy. Workflow обнаружит файл и включит профиль
   `beszel-agent` автоматически.

## Проверка production

```bash
cd /home/run/iris-infra
docker compose -f docker-compose.yaml -f docker-compose.prod.yaml ps
docker compose -f docker-compose.yaml -f docker-compose.prod.yaml \
  exec -T dozzle /dozzle healthcheck
docker compose -f docker-compose.yaml -f docker-compose.prod.yaml \
  exec -T beszel /beszel health --url http://localhost:8090
sudo nginx -t
```

После создания agent env:

```bash
docker compose --profile beszel-agent \
  -f docker-compose.yaml -f docker-compose.prod.yaml \
  ps beszel beszel-agent
```

## Очистка старого Grafana/Prometheus/Loki-стека на production

Обычный deploy с `--remove-orphans` удалит старые контейнеры, но намеренно
сохранит тома и образы. Очистку выполняйте только после того, как Dozzle и
Beszel проверены.

### 1. Проверить точные цели

```bash
cd /home/run/iris-infra

docker ps -a --format '{{.Names}}\t{{.Image}}' | grep -E \
  '^(grafana|prometheus|loki|alloy|alertmanager|node-exporter|cadvisor|blackbox-exporter|redis-exporter|postgres-exporter)\b' || true

docker volume ls --format '{{.Name}}' | grep -E \
  '^iris-infra_(grafana-data|prometheus-data|loki-data|alloy-data|alertmanager-data)$' || true

docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E \
  '^(grafana/grafana|grafana/loki|grafana/alloy|prom/prometheus|prom/alertmanager|prom/node-exporter|gcr.io/cadvisor/cadvisor|prom/blackbox-exporter|oliver006/redis_exporter|prometheuscommunity/postgres-exporter):' || true
```

Если Compose project на сервере имеет не имя `iris-infra`, возьмите реальные
имена томов из второй команды и не продолжайте с именами из примера.

### 2. Опционально сохранить архивы данных

```bash
sudo install -d -m 0700 /home/backups/iris-observability-retired

for volume in \
  iris-infra_grafana-data \
  iris-infra_prometheus-data \
  iris-infra_loki-data \
  iris-infra_alloy-data \
  iris-infra_alertmanager-data
do
  docker volume inspect "$volume" >/dev/null 2>&1 || continue
  docker run --rm \
    -v "$volume:/data:ro" \
    -v /home/backups/iris-observability-retired:/backup \
    alpine:3.21 \
    tar czf "/backup/${volume}.tgz" -C /data .
done

sha256sum /home/backups/iris-observability-retired/*.tgz
```

### 3. Удалить только старые контейнеры

Сначала повторно проверьте список. Затем:

```bash
for container in \
  grafana prometheus loki alloy alertmanager node-exporter cadvisor \
  blackbox-exporter redis-exporter postgres-exporter
do
  docker container inspect "$container" >/dev/null 2>&1 || continue
  docker rm "$container"
done
```

Если какой-то старый контейнер всё ещё запущен, команда не станет останавливать
его принудительно: сначала разберитесь, почему новый deploy его не удалил.

### 4. Удалить только старые тома

Это необратимо без архивов из шага 2:

```bash
for volume in \
  iris-infra_grafana-data \
  iris-infra_prometheus-data \
  iris-infra_loki-data \
  iris-infra_alloy-data \
  iris-infra_alertmanager-data
do
  docker volume inspect "$volume" >/dev/null 2>&1 || continue
  docker volume rm "$volume"
done
```

Не удаляйте `redis-data`, `rabbitmq-data`, `dozzle-data`, `beszel-data`,
`beszel-agent-data` и `beszel-socket`.

### 5. Удалить закреплённые образы старого стека

```bash
for image in \
  grafana/grafana:11.5.1 \
  grafana/loki:3.3.2 \
  grafana/alloy:v1.6.1 \
  prom/prometheus:v3.1.0 \
  prom/alertmanager:v0.28.0 \
  prom/node-exporter:v1.8.2 \
  gcr.io/cadvisor/cadvisor:v0.52.1 \
  prom/blackbox-exporter:v0.25.0 \
  oliver006/redis_exporter:v1.67.0 \
  prometheuscommunity/postgres-exporter:v0.16.0
do
  docker image inspect "$image" >/dev/null 2>&1 || continue
  docker image rm "$image"
done
```

Docker откажется удалить образ, если его ещё использует контейнер. Не
добавляйте `-f`: сначала найдите такой контейнер через `docker ps -a`.

### 6. Финальная проверка

```bash
docker ps --format '{{.Names}}\t{{.Status}}' | sort
docker volume ls --format '{{.Name}}' | sort
docker image ls --format '{{.Repository}}:{{.Tag}}' | sort
curl -u mikhail -I https://irip24.ru/dozzle/
curl -I https://irip24.ru/beszel/
```

В списке observability должны остаться только `dozzle`, `beszel` и после
привязки `beszel-agent`.
