# shellcheck shell=bash
# adb helpers that do not take secrets. Sourced by androidctl.

adb_do() {
  local serial
  serial=$(adb_serial)
  command adb -s "$serial" "$@"
}

ensure_adb_connection() {
  local serial
  serial=$(adb_serial)
  command adb connect "$serial" >/dev/null 2>&1 || true
}

cmd_tap() {
  [[ $# -eq 2 ]] || die "usage: androidctl tap X Y"
  require_int "$1"
  require_int "$2"
  if (( $1 > 10000 || $2 > 10000 )); then
    die "coordinate out of range"
  fi
  ensure_adb_connection
  adb_do shell input tap "$1" "$2" >/dev/null
}

cmd_swipe() {
  [[ $# -ge 4 && $# -le 5 ]] || die "usage: androidctl swipe X1 Y1 X2 Y2 [MS]"
  local x1=$1 y1=$2 x2=$3 y2=$4 dur=${5:-300}
  require_int "$x1"
  require_int "$y1"
  require_int "$x2"
  require_int "$y2"
  require_int "$dur"
  ensure_adb_connection
  adb_do shell input swipe "$x1" "$y1" "$x2" "$y2" "$dur" >/dev/null
}

cmd_key() {
  [[ $# -eq 1 ]] || die "usage: androidctl key KEYCODE"
  local key=$1
  key=${key#KEYCODE_}
  key="KEYCODE_${key}"
  [[ "$key" =~ ^KEYCODE_[A-Z0-9_]+$ ]] || die "bad keycode: $1"
  ensure_adb_connection
  adb_do shell input keyevent "$key" >/dev/null
}

cmd_text() {
  [[ $# -ge 1 ]] || die "usage: androidctl text STRING"
  info "typing text the agent already knows. For a password, use: androidctl type-secret"
  export_tool_env
  python3 "$ROOT/tools/input_text.py" --send -- "$*"
}

cmd_launch() {
  [[ $# -eq 1 ]] || die "usage: androidctl launch PACKAGE"
  valid_package_name "$1" || die "bad package name: $1"
  ensure_adb_connection
  adb_do shell monkey -p "$1" -c android.intent.category.LAUNCHER 1
}

cmd_timezone() {
  [[ $# -eq 1 ]] || die "usage: androidctl timezone Area/City"
  local tz=$1
  [[ "$tz" =~ ^[A-Za-z0-9+_.-]+(/[A-Za-z0-9+_.-]+){0,2}$ ]] || die "bad timezone: $tz"
  ensure_adb_connection
  adb_do shell setprop persist.sys.timezone "$tz" >/dev/null
  # Transaction 3 is AlarmManager.setTimeZone on the Android 12 builds this
  # image is based on. If the code has moved, the setprop above still sticks
  # for the next boot.
  adb_do shell service call alarm 3 s16 "$tz" >/dev/null 2>&1 || true
  info "persist.sys.timezone=$tz"
  info "Apps that already read the zone may need: androidctl stop && androidctl start"
}

cmd_fsck() {
  if qemu_running; then
    die "stop the guest before checking the disk"
  fi
  [[ -f "$(disk_path)" ]] || die "no disk image. Run: androidctl setup"
  fsck_repair "$(disk_path)"
  info "filesystem check finished"
}

cmd_screenshot() {
  local out=${1:-}
  if [[ -z "$out" ]]; then
    mkdir -p "$ANDROID_AGENT_HOME/screenshots"
    out="$ANDROID_AGENT_HOME/screenshots/screen-$(date +%Y%m%d-%H%M%S).png"
  fi
  mkdir -p "$(dirname -- "$out")"
  export_tool_env
  python3 "$ROOT/tools/screenshot.py" "$out"
  printf '%s\n' "$out"
}

cmd_ui() {
  export_tool_env
  python3 "$ROOT/tools/ui.py" dump "$@"
}

cmd_tap_text() {
  export_tool_env
  python3 "$ROOT/tools/ui.py" tap "$@"
}

cmd_wait_text() {
  export_tool_env
  python3 "$ROOT/tools/ui.py" wait "$@"
}

cmd_type_secret() {
  export_tool_env
  python3 "$ROOT/tools/type_secret.py" "$@"
}

cmd_install() {
  export_tool_env
  python3 "$ROOT/tools/install_app.py" "$@"
}

cmd_enable_adb() {
  export_tool_env
  python3 "$ROOT/tools/serial_cmd.py" \
    "setprop service.adb.tcp.port 5555" \
    "setprop persist.adb.tcp.port 5555" \
    "stop adbd" \
    "start adbd"
  info "Sent adb-tcp commands on the serial socket. They only work if the guest is at a root shell there."
}

cmd_log() {
  [[ -f "$(log_path)" ]] || die "no qemu log yet"
  tail -n 80 "$(log_path)"
}
