# iris-infra

Общая инфраструктура ИРИС:

- Redis;
- RabbitMQ;
- Dozzle для контейнерных логов;
- Beszel для нагрузки, истории ресурсов и алертов;
- внешняя Docker-сеть `iris`.

Прежний Grafana/Prometheus/Loki-контур удалён. Бизнес-аудит и хуки ботов
по-прежнему проходят через RabbitMQ в PostgreSQL `logs-service`; Dozzle не
является их заменой.

```bash
docker compose up -d
docker compose ps
```

Локальные адреса:

- RabbitMQ: `http://127.0.0.1:15672`;
- Dozzle: `http://127.0.0.1:8082/dozzle/`;
- Beszel: `http://127.0.0.1:8090`.

Production, первичная настройка и удаление данных старого стека описаны в
[docs/observability.md](docs/observability.md).
