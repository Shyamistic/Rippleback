#!/bin/sh
# Restarts any container of this stack that Docker reports unhealthy. A restart policy only covers a
# container that exited; one that hangs stays "unhealthy" until something restarts it. This is that
# something. It needs the Docker socket and nothing else (see the watchdog service in compose.yaml).
#
# It also restarts the gateway when it is alive but slow: the Docker health check only asks whether
# the port is open, and a gateway whose event loop is stalled still has the port open (live bug 4:
# /healthz took 4.9 s at 2% CPU after about four hours). Every round it times GET /healthz inside
# the gateway container with bash's /dev/tcp (no python, no curl), and restarts the container after
# three rounds in a row slower than 2 s.
#
# A container is restarted at most once a minute, so one that cannot become healthy is not restarted
# in a loop that starves the rest of the VM. Every restart is one line on this container's output.
prefix="${RB_WATCHDOG_PREFIX:-rb-prod}"
every="${RB_WATCHDOG_INTERVAL_S:-15}"
slow_ms="${RB_WATCHDOG_SLOW_MS:-2000}"
slow_rounds="${RB_WATCHDOG_SLOW_ROUNDS:-3}"
max_rounds="${RB_WATCHDOG_MAX_ROUNDS:-0}"
cooldown=60
gateway="${prefix}-gateway"
slow=0
state="${RB_WATCHDOG_STATE_DIR:-/tmp/last}"
mkdir -p "$state"
echo "watchdog: watching ${prefix}-* every ${every}s; gateway /healthz over ${slow_ms} ms ${slow_rounds} times in a row restarts it"

restart() {
  name="$1"
  reason="$2"
  now=$(date +%s)
  last=$(cat "${state}/${name}" 2>/dev/null || echo 0)
  if [ $((now - last)) -lt "$cooldown" ]; then
    return 1
  fi
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) watchdog: ${name} ${reason}, restarting"
  echo "$now" > "${state}/${name}"
  docker restart --time 10 "$name" >/dev/null 2>&1 || echo "watchdog: restart of ${name} failed"
  return 0
}

# Prints the milliseconds one GET /healthz took; exits 124 when it took over 6 s, other codes when
# the port refused or the answer was not a 200 (the Docker health check covers those).
probe_gateway() {
  docker exec "$gateway" timeout 6 bash -c '
    exec 3<>/dev/tcp/127.0.0.1/8080 || exit 3
    s=${EPOCHREALTIME/[.,]/}
    printf "GET /healthz HTTP/1.0\r\nHost: localhost\r\n\r\n" >&3
    IFS= read -r line <&3 || exit 4
    e=${EPOCHREALTIME/[.,]/}
    case "$line" in *" 200 "*) echo $(( (e - s) / 1000 )) ;; *) exit 5 ;; esac
  ' 2>/dev/null
}

check_gateway_speed() {
  health=$(docker inspect -f '{{.State.Health.Status}}' "$gateway" 2>/dev/null)
  if [ "$health" != "healthy" ]; then
    slow=0
    return
  fi
  took=$(probe_gateway)
  rc=$?
  if [ "$rc" -eq 124 ]; then
    took=6000
  elif [ "$rc" -ne 0 ]; then
    slow=0
    return
  fi
  if [ "${took:-0}" -gt "$slow_ms" ]; then
    slow=$((slow + 1))
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) watchdog: ${gateway} /healthz took ${took} ms (${slow} of ${slow_rounds})"
    if [ "$slow" -ge "$slow_rounds" ]; then
      restart "$gateway" "answered /healthz slower than ${slow_ms} ms ${slow_rounds} times in a row" && slow=0
    fi
  else
    slow=0
  fi
}

round=0
while true; do
  for name in $(docker ps --filter "name=^${prefix}-" --filter "health=unhealthy" --format '{{.Names}}' 2>/dev/null); do
    case "$name" in
      "${prefix}-watchdog") continue ;;
    esac
    restart "$name" "is unhealthy"
  done
  check_gateway_speed
  round=$((round + 1))
  if [ "$max_rounds" -gt 0 ] && [ "$round" -ge "$max_rounds" ]; then
    break
  fi
  sleep "$every"
done
