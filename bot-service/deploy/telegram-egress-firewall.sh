#!/bin/sh
# Пропускает трафик из docker-сети iris на CONNECT-прокси telegram-egress.
#
# Прокси слушает gateway сети, то есть адрес самого хоста: пакет из контейнера
# идёт не в FORWARD, а в цепочку INPUT, для которой Docker правил не создаёт.
# При политике INPUT DROP он теряется молча, и bot-service видит только таймаут.
#
# Имя bridge-интерфейса живёт ровно столько, сколько сама сеть, поэтому правило
# нельзя сохранить статически: скрипт каждый раз выводит его из сети заново.
set -eu

NETWORK="${IRIS_NETWORK:-iris}"
PORT="${TELEGRAM_EGRESS_BIND_PORT:-3129}"

if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
    echo "сеть $NETWORK ещё не создана — правило не нужно"
    exit 0
fi

# Имя можно задать опцией сети; иначе Docker берёт br- и 12 символов её id.
bridge="$(
    docker network inspect \
        -f '{{ index .Options "com.docker.network.bridge.name" }}' "$NETWORK"
)"
if [ -z "$bridge" ]; then
    bridge="br-$(docker network inspect -f '{{.Id}}' "$NETWORK" | cut -c1-12)"
fi

if ! ip link show "$bridge" >/dev/null 2>&1; then
    echo "интерфейс $bridge не найден: сеть $NETWORK не поднята" >&2
    exit 1
fi

if iptables -C INPUT -i "$bridge" -p tcp --dport "$PORT" -j ACCEPT 2>/dev/null; then
    echo "правило для $bridge:$PORT уже на месте"
    exit 0
fi

iptables -I INPUT 1 -i "$bridge" -p tcp --dport "$PORT" -j ACCEPT
echo "правило для $bridge:$PORT добавлено"
