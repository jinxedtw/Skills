#!/usr/bin/env bash
# Run on the selected Ubuntu server as root, after reading review.md.
# PUBLIC_HOST is the confirmed SSH target. Default UI binding is loopback.
set -Eeuo pipefail
[[ ${EUID} -eq 0 ]] || { echo '请先获取 root 权限' >&2; exit 1; }
source /etc/os-release
[[ ${ID:-} == ubuntu ]] || { echo '只支持 Ubuntu' >&2; exit 1; }
: "${PUBLIC_HOST:?请设置已确认的 SSH 目标 PUBLIC_HOST}"
WEB_PORT=${WEB_PORT:-8000}
ADB_PORT=${ADB_PORT:-5556}
WEB_BIND=${WEB_BIND:-127.0.0.1}
WEB_CONTAINER=${WEB_CONTAINER:-ws-scrcpy}
ANDROID_CONTAINER=${ANDROID_CONTAINER:-redroid16}
REVIEW_NETWORK=${REVIEW_NETWORK:-remote-review}
APK_DIR=${APK_DIR:-/home/ubuntu/apk}
DATA_DIR=${DATA_DIR:-/var/lib/remote-server/$ANDROID_CONTAINER}
WEB_IMAGE=${WEB_IMAGE:-scavin/ws-scrcpy}
ANDROID_IMAGE=${ANDROID_IMAGE:-redroid/redroid:16.0.0-latest}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ANDROID_WIDTH=${ANDROID_WIDTH:-1080}
ANDROID_HEIGHT=${ANDROID_HEIGHT:-2400}
ANDROID_DPI=${ANDROID_DPI:-420}
for value in "$ANDROID_WIDTH" "$ANDROID_HEIGHT" "$ANDROID_DPI"; do
  [[ $value =~ ^[1-9][0-9]{1,4}$ ]] || { echo '显示参数无效' >&2; exit 1; }
done
[[ $PUBLIC_HOST =~ ^[a-zA-Z0-9.-]+$ ]] || { echo 'PUBLIC_HOST 格式无效' >&2; exit 1; }
for port in "$WEB_PORT" "$ADB_PORT"; do
  [[ $port =~ ^[0-9]{1,5}$ ]] && ((10#$port >= 1 && 10#$port <= 65535)) || { echo '端口无效' >&2; exit 1; }
done
for name in "$WEB_CONTAINER" "$ANDROID_CONTAINER" "$REVIEW_NETWORK"; do
  [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || { echo '容器或网络名称无效' >&2; exit 1; }
done
[[ $APK_DIR == /* && $DATA_DIR == /* ]] || { echo '持久化目录必须是绝对路径' >&2; exit 1; }
[[ $WEB_BIND == 127.0.0.1 || ${PUBLIC_ACCESS_CONFIGURED:-no} == yes ]] || {
  echo '非回环网页绑定前，须先配置认证代理或允许来源限制，再设置 PUBLIC_ACCESS_CONFIGURED=yes' >&2; exit 1;
}
for cmd in docker curl timeout ss python3; do
  command -v "$cmd" >/dev/null || { echo "缺少依赖 $cmd；参见 review.md" >&2; exit 1; }
done
docker info >/dev/null
# Only attempt a currently installed module. Never install/reboot a kernel here.
if [[ ! -e /dev/binder && ! -e /dev/binderfs/binder ]]; then
  modprobe binder_linux devices=binder,hwbinder,vndbinder || {
    echo 'binder 模块不可用；停止部署，请检查匹配当前内核的模块' >&2; exit 1;
  }
fi
# Android 16 profile needs ashmem as well as binder. Never change/reboot kernels here.
modprobe ashmem_linux || { echo 'Android 16 需要 ashmem；请先准备兼容内核，保留现有容器与数据' >&2; exit 1; }
# Persist only this profile's module loading; do not overwrite site-specific files.
mkdir -p /etc/modules-load.d /etc/modprobe.d
[[ -e /etc/modules-load.d/remote-server-emulator.conf ]] || printf 'binder_linux\nashmem_linux\n' > /etc/modules-load.d/remote-server-emulator.conf
[[ -e /etc/modprobe.d/remote-server-emulator.conf ]] || printf 'options binder_linux devices=binder,hwbinder,vndbinder\n' > /etc/modprobe.d/remote-server-emulator.conf
exists() { docker container inspect "$1" >/dev/null 2>&1; }
check_port() {
  if ss -H -ltn "sport = :$1" | read -r _; then
    echo "端口 $1 已被占用；请核对服务或指定空闲端口" >&2; exit 1
  fi
}
check_image() {
  local image
  image=$(docker inspect -f '{{.Config.Image}}' "$1")
  [[ $image == "$2" || ( "$1" == "$ANDROID_CONTAINER" && "$2" == redroid/redroid:16.0.0-latest && "$image" == remote-server/redroid16-arm64:20261224 ) ]] || { echo "已有容器 $1 镜像为 $image；与目标不符，不覆盖" >&2; exit 1; }
}
configured_port() {
  docker inspect --type container -f "{{range index .HostConfig.PortBindings \"$2/tcp\"}}{{.HostIp}}:{{.HostPort}}{{println}}{{end}}" "$1"
}
ensure_running() {
  local state
  state=$(docker inspect -f '{{.State.Status}}' "$1")
  case "$state" in
    running) ;;
    exited|created) docker start "$1" >/dev/null ;;
    *) echo "容器 $1 状态为 $state，停止并检查" >&2; exit 1 ;;
  esac
}
# Preflight all existing names and ports before creating anything.
if exists "$WEB_CONTAINER"; then
  check_image "$WEB_CONTAINER" "$WEB_IMAGE"
  mapping=$(configured_port "$WEB_CONTAINER" 8000)
  [[ $mapping == "$WEB_BIND:$WEB_PORT" ]] || {
    echo "已有网页映射为 $mapping；保留现状，请先检查访问限制并显式选用现有参数" >&2; exit 1;
  }
  mounts=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/apk"}}{{.Source}}{{end}}{{end}}' "$WEB_CONTAINER")
  [[ $mounts == "$APK_DIR" ]] || { echo '已有 /apk 挂载不符，请采用实际挂载目录' >&2; exit 1; }
else
  check_port "$WEB_PORT"
fi
if exists "$ANDROID_CONTAINER"; then
  check_image "$ANDROID_CONTAINER" "$ANDROID_IMAGE"
  mapping=$(configured_port "$ANDROID_CONTAINER" 5555)
  [[ $mapping == "127.0.0.1:$ADB_PORT" ]] || {
    echo "已有 ADB 映射为 $mapping；保留现状，请限制公网访问后再继续" >&2; exit 1;
  }
  mounts=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$ANDROID_CONTAINER")
  [[ $mounts == "$DATA_DIR" ]] || { echo '已有 /data 挂载不符，请采用实际数据目录' >&2; exit 1; }
else
  check_port "$ADB_PORT"
  if [[ $ANDROID_IMAGE == redroid/redroid:16.0.0-latest ]]; then
    python3 "$SCRIPT_DIR/prepare-nativebridge.py"
    ANDROID_IMAGE=remote-server/redroid16-arm64:20261224
  fi
fi
mkdir -p "$APK_DIR" "$DATA_DIR"
if { ! exists "$WEB_CONTAINER" || ! exists "$ANDROID_CONTAINER"; } && ! docker network inspect "$REVIEW_NETWORK" >/dev/null 2>&1; then
  docker network create --label remote-server.review=true "$REVIEW_NETWORK" >/dev/null
fi
if ! exists "$WEB_CONTAINER"; then
  docker run -d --name "$WEB_CONTAINER" --restart unless-stopped \
    --label remote-server.review=true --network "$REVIEW_NETWORK" \
    -v "$APK_DIR:/apk" -p "$WEB_BIND:$WEB_PORT:8000" "$WEB_IMAGE" >/dev/null
fi
if ! exists "$ANDROID_CONTAINER"; then
  docker run -d --name "$ANDROID_CONTAINER" --restart unless-stopped \
    --label remote-server.review=true --network "$REVIEW_NETWORK" --privileged \
    -v "$DATA_DIR:/data" -p "127.0.0.1:$ADB_PORT:5555" "$ANDROID_IMAGE" \
    androidboot.redroid_width="$ANDROID_WIDTH" androidboot.redroid_height="$ANDROID_HEIGHT" \
    androidboot.redroid_dpi="$ANDROID_DPI" androidboot.redroid_gpu_mode=guest >/dev/null
fi
for container in "$WEB_CONTAINER" "$ANDROID_CONTAINER"; do
  ensure_running "$container"
done
python3 "$SCRIPT_DIR/configure-emulator-ui.py" "$WEB_CONTAINER"
serial=${ADB_SERIAL:-$ANDROID_CONTAINER:5555}
[[ $serial =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*:[0-9]{1,5}$ ]] || { echo 'ADB_SERIAL 无效' >&2; exit 1; }
ready=no
deadline=$((SECONDS + 240))
for ((attempt=0; attempt<90 && SECONDS<deadline; attempt++)); do
  timeout 8 docker exec "$WEB_CONTAINER" adb connect "$serial" >/dev/null 2>&1 || true
  state=$(timeout 5 docker exec "$WEB_CONTAINER" adb -s "$serial" get-state 2>/dev/null || true)
  boot=$(timeout 5 docker exec "$WEB_CONTAINER" adb -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)
  if [[ $state == device && $boot == 1 ]]; then ready=yes; break; fi
  sleep 2
done
[[ $ready == yes ]] || { echo '模拟器未在有限重试内启动，请检查容器日志；保留现有容器与数据' >&2; exit 1; }
# Do not claim ARM support from properties alone: check both executable libraries.
docker exec "$ANDROID_CONTAINER" sh -c 'test -s /system/lib64/libndk_translation.so && test -s /system/lib64/libberberis_exec_region.so && test -e /system/lib64/libnb.so' || {
  echo 'ARM64 转译组件缺失；保留容器，请按 review.md 修复，不自动重建或清空数据' >&2; exit 1;
}
probe=$WEB_BIND
[[ $probe == 0.0.0.0 ]] && probe=127.0.0.1
ready=no
for ((attempt=0; attempt<15; attempt++)); do
  if curl --noproxy '*' -fsS --max-time 5 "http://$probe:$WEB_PORT/" >/dev/null; then ready=yes; break; fi
  sleep 2
done
[[ $ready == yes ]] || { echo '网页 HTTP 检查失败，请检查 ws-scrcpy 日志' >&2; exit 1; }
printf 'LOCAL_HTTP_OK=true\nADB_SERIAL=%s\nAPK_DIR=%s\n' "$serial" "$APK_DIR"
docker inspect -f 'CONTAINER={{.Name}} IMAGE_ID={{.Image}}' "$WEB_CONTAINER" "$ANDROID_CONTAINER"
if [[ $WEB_BIND == 127.0.0.1 ]]; then
  printf 'URL=http://127.0.0.1:%s/\n' "$WEB_PORT"
  printf '请经 SSH 隧道或已配置认证的反向代理访问；公网可达性尚未验证。\n'
else
  printf 'URL=http://%s:%s/\n公网可达性需要从访问端另行验证。\n' "$PUBLIC_HOST" "$WEB_PORT"
fi
