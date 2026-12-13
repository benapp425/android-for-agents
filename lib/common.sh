# shellcheck shell=bash
# Shared paths, config, and logging. Sourced by androidctl.

if [[ -z "${ROOT:-}" ]]; then
  ROOT=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fi

# shellcheck disable=SC1091
source "$ROOT/share/blissos.env"
# shellcheck disable=SC1091
source "$ROOT/share/fdroid.env"

: "${ANDROID_AGENT_HOME:=${XDG_DATA_HOME:-$HOME/.local/share}/android-for-agents}"

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

info() {
  printf '%s\n' "$*" >&2
}

config_key_ok() {
  case "$1" in
    ANDROID_AGENT_BACKEND | ANDROID_AGENT_ACCEL | ANDROID_AGENT_ADB_PORT | \
      ANDROID_AGENT_ADB_SERIAL | ANDROID_AGENT_VNC_DISPLAY | \
      ANDROID_AGENT_MEMORY_MB | ANDROID_AGENT_CPUS | ANDROID_AGENT_DISK_SIZE | \
      ANDROID_AGENT_VIDEO | ANDROID_AGENT_VIRT_WIFI)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

load_config() {
  local file="$ANDROID_AGENT_HOME/config.env"
  [[ -f "$file" ]] || return 0
  local line key val
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^[A-Z0-9_]+= ]] || continue
    key=${line%%=*}
    val=${line#*=}
    if [[ "$val" == \"*\" && "$val" == *\" ]]; then
      val=${val:1:${#val}-2}
    fi
    case "$val" in
      *$'\n'* | *$'\r'*) continue ;;
    esac
    config_key_ok "$key" || continue
    printf -v "$key" '%s' "$val"
    # shellcheck disable=SC2163
    export "${key?}"
  done <"$file"
}

write_config() {
  local tmp
  mkdir -p "$ANDROID_AGENT_HOME"
  chmod 700 "$ANDROID_AGENT_HOME"
  tmp=$(mktemp "$ANDROID_AGENT_HOME/config.env.XXXXXX")
  chmod 600 "$tmp"
  cat >"$tmp" <<EOF
ANDROID_AGENT_BACKEND=${ANDROID_AGENT_BACKEND}
ANDROID_AGENT_ACCEL=${ANDROID_AGENT_ACCEL}
ANDROID_AGENT_ADB_PORT=${ANDROID_AGENT_ADB_PORT}
ANDROID_AGENT_VNC_DISPLAY=${ANDROID_AGENT_VNC_DISPLAY}
ANDROID_AGENT_MEMORY_MB=${ANDROID_AGENT_MEMORY_MB}
ANDROID_AGENT_CPUS=${ANDROID_AGENT_CPUS}
ANDROID_AGENT_DISK_SIZE=${ANDROID_AGENT_DISK_SIZE}
ANDROID_AGENT_VIDEO=${ANDROID_AGENT_VIDEO}
ANDROID_AGENT_VIRT_WIFI=${ANDROID_AGENT_VIRT_WIFI}
EOF
  mv "$tmp" "$ANDROID_AGENT_HOME/config.env"
}

iso_path() { printf '%s\n' "$ANDROID_AGENT_HOME/$BLISS_ISO_NAME"; }
disk_path() { printf '%s\n' "$ANDROID_AGENT_HOME/disk.img"; }
kernel_path() { printf '%s\n' "$ANDROID_AGENT_HOME/boot/kernel"; }
initrd_path() { printf '%s\n' "$ANDROID_AGENT_HOME/boot/initrd.img"; }
pid_path() { printf '%s\n' "$ANDROID_AGENT_HOME/qemu.pid"; }
log_path() { printf '%s\n' "$ANDROID_AGENT_HOME/qemu.log"; }
monitor_sock() { printf '%s\n' "$ANDROID_AGENT_HOME/qemu-monitor.sock"; }
serial_sock() { printf '%s\n' "$ANDROID_AGENT_HOME/serial.sock"; }

adb_serial() {
  if [[ -n "${ANDROID_AGENT_ADB_SERIAL:-}" ]]; then
    printf '%s\n' "$ANDROID_AGENT_ADB_SERIAL"
  else
    printf '127.0.0.1:%s\n' "${ANDROID_AGENT_ADB_PORT:-5555}"
  fi
}

export_tool_env() {
  export ANDROID_AGENT_HOME
  ANDROID_AGENT_ADB_SERIAL=$(adb_serial)
  export ANDROID_AGENT_ADB_SERIAL
  export ANDROID_AGENT_ADB="${ANDROID_AGENT_ADB:-adb}"
  ANDROID_AGENT_MONITOR_SOCK=$(monitor_sock)
  export ANDROID_AGENT_MONITOR_SOCK
  ANDROID_AGENT_SERIAL_SOCK=$(serial_sock)
  export ANDROID_AGENT_SERIAL_SOCK
  export ANDROID_AGENT_ACCEL="${ANDROID_AGENT_ACCEL:-tcg}"
  export ANDROID_AGENT_ROOT="$ROOT"
}

have_privilege() {
  [[ "$(id -u)" -eq 0 ]] && return 0
  sudo -n true 2>/dev/null
}

run_privileged() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
    return
  fi
  if sudo -n true 2>/dev/null; then
    sudo -n "$@"
    return
  fi
  return 127
}

valid_package_name() {
  [[ "$1" =~ ^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$ ]]
}

require_int() {
  [[ "$1" =~ ^[0-9]+$ ]] || die "expected an integer, got: $1"
}
