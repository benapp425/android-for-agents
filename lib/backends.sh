# shellcheck shell=bash
# Optional redroid and Waydroid backends. QEMU is the default.
# Neither stock image ships BlissOS's ARM native bridge, so an arm64-only
# app that runs under BlissOS may not run here. Both need binder, which
# many cloud kernels omit. This file was not exercised on a binder-less host.

redroid_name() { printf 'android-for-agents\n'; }

require_redroid() {
  binder_usable || die "redroid needs binder (/dev/binder). This kernel does not have it. Use the QEMU backend."
  command -v docker >/dev/null 2>&1 || die "redroid needs docker. Use the QEMU backend."
  docker info >/dev/null 2>&1 || die "docker is installed but the daemon is not usable. Use the QEMU backend."
}

start_redroid() {
  local dry=$1
  require_redroid
  local name port
  name=$(redroid_name)
  port=$ANDROID_AGENT_ADB_PORT
  if [[ "$dry" == 1 ]]; then
    info "would docker-run redroid/redroid:12.0.0-latest on 127.0.0.1:${port}"
    return 0
  fi
  if docker ps --format '{{.Names}}' | grep -qx "$name"; then
    info "redroid container already running"
    return 0
  fi
  docker rm -f "$name" >/dev/null 2>&1 || true
  mkdir -p "$ANDROID_AGENT_HOME/redroid-data"
  chmod 700 "$ANDROID_AGENT_HOME/redroid-data"
  info "Starting redroid. This container is privileged because redroid needs binder devices."
  info "Stock redroid does not include BlissOS ARM translation."
  docker run -d --name "$name" --privileged \
    -v "$ANDROID_AGENT_HOME/redroid-data:/data" \
    -p "127.0.0.1:${port}:5555" \
    redroid/redroid:12.0.0-latest \
    androidboot.redroid_width=1080 \
    androidboot.redroid_height=1920 \
    androidboot.redroid_dpi=480 \
    androidboot.redroid_fps=30 \
    androidboot.redroid_gpu_mode=guest \
    androidboot.use_memfd=1 \
    >/dev/null
  info "redroid started. adb: 127.0.0.1:${port}"
}

stop_redroid() {
  local name
  name=$(redroid_name)
  command -v docker >/dev/null 2>&1 || return 0
  docker stop "$name" >/dev/null 2>&1 || true
  docker rm "$name" >/dev/null 2>&1 || true
  info "stopped"
}

status_redroid() {
  local name
  name=$(redroid_name)
  printf 'backend: redroid\n'
  printf 'adb: %s\n' "$(adb_serial)"
  if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' | grep -qx "$name"; then
    printf 'state: running\n'
  else
    printf 'state: stopped\n'
  fi
}

require_waydroid() {
  binder_usable || die "Waydroid needs binder (/dev/binder). This kernel does not have it. Use the QEMU backend."
  command -v waydroid >/dev/null 2>&1 || die "waydroid is not installed. Use the QEMU backend."
}

waydroid_ip() {
  waydroid status 2>/dev/null | awk -F: '/IP address/ {gsub(/ /,"",$2); print $2; exit}'
}

start_waydroid() {
  local dry=$1
  require_waydroid
  if [[ "$dry" == 1 ]]; then
    info "would run: waydroid session start"
    return 0
  fi
  info "Starting Waydroid. Stock Waydroid does not include BlissOS ARM translation."
  waydroid session start >/dev/null 2>&1 &
  local ip
  ip=""
  for _ in $(seq 1 30); do
    ip=$(waydroid_ip || true)
    if [[ -n "$ip" ]]; then
      break
    fi
    sleep 1
  done
  [[ -n "$ip" ]] || die "Waydroid did not report an IP address"
  local rc=0
  python3 - "$ip" <<'PY' || rc=$?
import ipaddress, sys
ip = ipaddress.ip_address(sys.argv[1])
if not (ip.is_loopback or ip.is_private):
    sys.exit(2)
PY
  case "$rc" in
    2) die "Waydroid reported a non-private IP ($ip); refusing to connect" ;;
    0) ;;
    *) die "could not validate Waydroid IP" ;;
  esac
  ANDROID_AGENT_ADB_SERIAL="${ip}:5555"
  export ANDROID_AGENT_ADB_SERIAL
  printf 'ANDROID_AGENT_ADB_SERIAL=%s\n' "$ANDROID_AGENT_ADB_SERIAL" >"$ANDROID_AGENT_HOME/runtime.env"
  chmod 600 "$ANDROID_AGENT_HOME/runtime.env"
  command adb connect "$ANDROID_AGENT_ADB_SERIAL" >/dev/null 2>&1 || true
  info "Waydroid adb: $ANDROID_AGENT_ADB_SERIAL"
}

stop_waydroid() {
  command -v waydroid >/dev/null 2>&1 || return 0
  waydroid session stop >/dev/null 2>&1 || true
  rm -f "$ANDROID_AGENT_HOME/runtime.env"
  info "stopped"
}

status_waydroid() {
  printf 'backend: waydroid\n'
  if command -v waydroid >/dev/null 2>&1 && waydroid status 2>/dev/null | grep -q 'Session:.*RUNNING'; then
    printf 'state: running\n'
  else
    printf 'state: stopped\n'
  fi
  printf 'adb: %s\n' "$(adb_serial)"
}
