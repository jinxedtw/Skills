#!/usr/bin/env bash
# Existing containers only. No start, network changes, APK or firewall operations.
set -Eeuo pipefail
web=${WEB_CONTAINER:-ws-scrcpy}
android=${ANDROID_CONTAINER:-redroid11}
for name in "$web" "$android"; do
  [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || exit 2
  timeout 10 docker inspect --type container -f '{{.Name}} {{.State.Status}} {{json .HostConfig.PortBindings}} {{range .Mounts}}{{.Source}}:{{.Destination}} {{end}}' "$name"
done
[[ ${1:-} == inspect ]] && exit 0
serial=${ADB_SERIAL:-$android:5555}
[[ $serial =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*:[0-9]{1,5}$ ]] || exit 2
port=${WEB_PORT:-8000}
[[ $port =~ ^[0-9]{1,5}$ ]] && ((10#$port > 0 && 10#$port <= 65535)) || exit 2
host=${WEB_BIND:-127.0.0.1}
[[ $host == 0.0.0.0 ]] && host=127.0.0.1
[[ $host =~ ^[0-9.]+$ ]] || exit 2
adb_cmd() { timeout 6 docker exec "$web" adb "$@"; }
for ((attempt=0; attempt<6; attempt++)); do
  adb_cmd connect "$serial" >/dev/null 2>&1 || true
  if [[ $(adb_cmd -s "$serial" get-state) == device && $(adb_cmd -s "$serial" shell getprop sys.boot_completed | tr -d '\r\n') == 1 ]] &&
    curl --noproxy '*' -fsS --max-time 5 "http://$host:$port/" >/dev/null; then
    printf 'LOCAL_HTTP_OK=true\nADB_SERIAL=%s\nPUBLIC_VERIFIED=false\n' "$serial"
    exit 0
  fi
  sleep 2
done
echo 'Local readiness not confirmed' >&2
exit 1
