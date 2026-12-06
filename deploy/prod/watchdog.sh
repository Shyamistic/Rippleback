#!/bin/sh
# Restarts any container of this stack that Docker reports unhealthy. A restart policy only covers a
# container that exited; one that hangs stays "unhealthy" until something restarts it. This is that
# something. It needs the Docker socket and nothing else (see the watchdog service in compose.yaml).
#
# A container is restarted at most once a minute, so one that cannot become healthy is not restarted
# in a loop that starves the rest of the VM. Every restart is one line on this container's output.
prefix="${RB_WATCHDOG_PREFIX:-rb-prod}"
every="${RB_WATCHDOG_INTERVAL_S:-15}"
cooldown=60
mkdir -p /tmp/last
echo "watchdog: watching ${prefix}-* every ${every}s"
while true; do
  now=$(date +%s)
  for name in $(docker ps --filter "name=^${prefix}-" --filter "health=unhealthy" --format '{{.Names}}' 2>/dev/null); do
    case "$name" in
      "${prefix}-watchdog") continue ;;
    esac
    last=$(cat "/tmp/last/${name}" 2>/dev/null || echo 0)
    if [ $((now - last)) -lt "$cooldown" ]; then
      continue
    fi
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) watchdog: ${name} is unhealthy, restarting"
    echo "$now" > "/tmp/last/${name}"
    docker restart --time 10 "$name" >/dev/null 2>&1 || echo "watchdog: restart of ${name} failed"
  done
  sleep "$every"
done
