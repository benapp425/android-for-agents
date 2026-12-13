# shellcheck shell=bash
# QEMU lifecycle for the BlissOS guest. Sourced by androidctl.

kernel_append() {
  local append
  append="root=/dev/ram0 SRC=/bliss androidboot.selinux=permissive HWACCEL=0 console=ttyS0 video=${ANDROID_AGENT_VIDEO} SETUPWIZARD=0"
  if [[ "${ANDROID_AGENT_VIRT_WIFI}" == 1 ]]; then
    append+=" VIRT_WIFI=1"
  fi
  printf '%s\n' "$append"
}

qemu_running() {
  qemu_pid >/dev/null 2>&1
}

qemu_pid() {
  local pidfile pid
  pidfile=$(pid_path)
  [[ -f "$pidfile" ]] || return 1
  pid=$(tr -d '[:space:]' <"$pidfile")
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  [[ -d "/proc/$pid" ]] || return 1
  if [[ -r "/proc/$pid/cmdline" ]] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'qemu-system'; then
    printf '%s\n' "$pid"
    return 0
  fi
  return 1
}

build_qemu_cmd() {
  local accel=$1
  local append kernel initrd disk mem cpus port display
  append=$(kernel_append)
  kernel=$(kernel_path)
  initrd=$(initrd_path)
  disk=$(disk_path)
  mem=$ANDROID_AGENT_MEMORY_MB
  cpus=$ANDROID_AGENT_CPUS
  port=$ANDROID_AGENT_ADB_PORT
  display=$ANDROID_AGENT_VNC_DISPLAY
  QEMU_CMD=(qemu-system-x86_64)
  if [[ "$accel" == kvm ]]; then
    QEMU_CMD+=(-accel kvm -cpu host)
  else
    # thread=multi and a large translation-block cache are what make pure
    # software emulation (no /dev/kvm) tolerable. -cpu max exposes SSE4.2,
    # which this BlissOS build warns it needs.
    QEMU_CMD+=(-accel "tcg,thread=multi,tb-size=1024" -cpu max)
  fi
  # Commas here belong to QEMU's option syntax (drive, netdev, monitor), not to the array.
  # shellcheck disable=SC2054
  QEMU_CMD+=(
    -smp "$cpus"
    -m "$mem"
    -kernel "$kernel"
    -initrd "$initrd"
    -append "$append"
    -drive "file=${disk},format=raw,if=virtio,cache=writeback"
    -device virtio-vga
    -display none
    -vnc "127.0.0.1:${display}"
    -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:${port}-:5555"
    -device virtio-net-pci,netdev=n0
    -device virtio-tablet-pci
    -device virtio-keyboard-pci
    -monitor "unix:$(monitor_sock),server,nowait"
    -serial "unix:$(serial_sock),server,nowait"
    -pidfile "$(pid_path)"
    -rtc base=utc,clock=host
    -daemonize
  )
}

print_qemu_cmd() {
  local part
  for part in "${QEMU_CMD[@]}"; do
    printf '%q ' "$part"
  done
  printf '\n'
}

port_in_use() {
  local port=$1
  python3 - "$port" <<'PY'
import socket, sys
port = int(sys.argv[1])
s = socket.socket()
s.settimeout(0.2)
try:
    rc = s.connect_ex(("127.0.0.1", port))
finally:
    s.close()
sys.exit(0 if rc == 0 else 1)
PY
}

prepare_guest_files() {
  [[ -f "$(kernel_path)" ]] || die "kernel is missing. Run: androidctl setup"
  [[ -f "$(initrd_path)" ]] || die "initrd is missing. Run: androidctl setup"
  [[ -f "$(disk_path)" ]] || die "disk image is missing. Run: androidctl setup"
  mkdir -p "$ANDROID_AGENT_HOME"
  # A previous crash can leave the socket in the filesystem, and QEMU will
  # refuse to bind it.
  rm -f "$(monitor_sock)" "$(serial_sock)" "$(pid_path)"
}

# e2fsck exits 1 when it repaired something. That is success.
fsck_repair() {
  local img=$1 rc=0
  e2fsck -p "$img" || rc=$?
  if ((rc > 1)); then
    die "e2fsck could not repair $img (exit $rc)"
  fi
}

fsck_if_needed() {
  local disk rc=0
  disk=$(disk_path)
  e2fsck -n "$disk" >/dev/null 2>&1 || rc=$?
  if ((rc == 0)); then
    return 0
  fi
  info "Disk filesystem is dirty (often from a hard stop). Running e2fsck -p."
  fsck_repair "$disk"
}

launch_qemu() {
  local accel=$1
  build_qemu_cmd "$accel"
  : >"$(log_path)"
  umask 077
  "${QEMU_CMD[@]}" >>"$(log_path)" 2>&1
}

start_qemu() {
  local dry=$1
  apply_defaults
  validate_settings
  local accel=$ANDROID_AGENT_ACCEL
  if [[ "$accel" == kvm ]] && ! kvm_usable; then
    info "Config asks for KVM, but /dev/kvm is not usable. Using TCG."
    accel=tcg
    ANDROID_AGENT_ACCEL=tcg
  fi
  if [[ "$dry" == 1 ]]; then
    build_qemu_cmd "$accel"
    print_qemu_cmd
    return 0
  fi
  if qemu_running; then
    info "already running (pid $(qemu_pid))"
    return 0
  fi
  prepare_guest_files
  fsck_if_needed
  local adb_port vnc_port
  adb_port=$ANDROID_AGENT_ADB_PORT
  vnc_port=$((5900 + ANDROID_AGENT_VNC_DISPLAY))
  if port_in_use "$adb_port"; then
    die "127.0.0.1:${adb_port} is already in use"
  fi
  if port_in_use "$vnc_port"; then
    die "127.0.0.1:${vnc_port} (VNC display :${ANDROID_AGENT_VNC_DISPLAY}) is already in use"
  fi
  local avail
  avail=$(mem_available_mb)
  if ((avail > 0 && avail < ANDROID_AGENT_MEMORY_MB)); then
    info "MemAvailable is about ${avail} MB and the guest wants ${ANDROID_AGENT_MEMORY_MB} MB. On a ballooned VM that number under-reports. If the host starts killing processes, lower ANDROID_AGENT_MEMORY_MB in $ANDROID_AGENT_HOME/config.env and start again."
  fi
  info "Starting QEMU ($accel, ${ANDROID_AGENT_CPUS} vCPU, ${ANDROID_AGENT_MEMORY_MB} MB)."
  if ! launch_qemu "$accel"; then
    if [[ "$accel" == kvm ]] && grep -q 'failed to initialize kvm' "$(log_path)"; then
      info "KVM failed to initialize. Falling back to TCG."
      accel=tcg
      ANDROID_AGENT_ACCEL=tcg
      rm -f "$(monitor_sock)" "$(serial_sock)" "$(pid_path)"
      launch_qemu "$accel" || die "QEMU failed to start. See $(log_path)"
    else
      die "QEMU failed to start. See $(log_path)"
    fi
  fi
  sleep 1
  if ! qemu_running; then
    if [[ "$accel" == kvm ]] && grep -q 'failed to initialize kvm' "$(log_path)"; then
      info "KVM failed to initialize. Falling back to TCG."
      accel=tcg
      ANDROID_AGENT_ACCEL=tcg
      rm -f "$(monitor_sock)" "$(serial_sock)" "$(pid_path)"
      launch_qemu "$accel" || die "QEMU failed to start. See $(log_path)"
      sleep 1
    fi
  fi
  if ! qemu_running; then
    info "QEMU exited immediately. Last log lines:"
    tail -n 30 "$(log_path)" >&2 || true
    die "QEMU is not running"
  fi
  # Remember the accel that actually started, for wait timeouts and type-secret delays.
  local saved_backend=$ANDROID_AGENT_BACKEND
  ANDROID_AGENT_BACKEND=qemu
  ANDROID_AGENT_ACCEL=$accel
  write_config
  ANDROID_AGENT_BACKEND=$saved_backend
  info "started pid $(qemu_pid)"
  info "adb will be 127.0.0.1:${ANDROID_AGENT_ADB_PORT} once the guest finishes booting"
  info "VNC (localhost only): 127.0.0.1:${vnc_port}"
  if [[ "$accel" == tcg ]]; then
    info "Software emulation: first boot often takes about 15 minutes. Run: androidctl wait"
  else
    info "Run: androidctl wait"
  fi
}

stop_qemu() {
  local force=$1
  local pid
  if ! pid=$(qemu_pid); then
    rm -f "$(pid_path)" "$(monitor_sock)" "$(serial_sock)"
    info "stopped"
    return 0
  fi
  if [[ "$force" != 1 ]]; then
    local serial
    serial=$(adb_serial)
    if command adb connect "$serial" >/dev/null 2>&1; then
      local state
      state=$(command adb -s "$serial" get-state 2>/dev/null || true)
      if [[ "$state" == device ]]; then
        info "Asking Android to power off."
        command adb -s "$serial" shell reboot -p >/dev/null 2>&1 || true
        for _ in $(seq 1 40); do
          if ! qemu_pid >/dev/null; then
            rm -f "$(pid_path)" "$(monitor_sock)" "$(serial_sock)"
            info "stopped"
            return 0
          fi
          sleep 1
        done
        info "The guest did not power off. Sending SIGTERM."
      fi
    fi
  fi
  if pid=$(qemu_pid); then
    kill "$pid" 2>/dev/null || true
    sleep 2
  fi
  if pid=$(qemu_pid); then
    kill -9 "$pid" 2>/dev/null || true
    sleep 1
  fi
  rm -f "$(pid_path)" "$(monitor_sock)" "$(serial_sock)"
  if [[ "$force" == 1 ]]; then
    info "stopped (hard power-off). If the next boot complains, run: androidctl fsck"
  else
    info "stopped"
  fi
}

status_qemu() {
  local pid state boot serial
  serial=$(adb_serial)
  if pid=$(qemu_pid); then
    printf 'state: running\n'
    printf 'pid: %s\n' "$pid"
  else
    printf 'state: stopped\n'
    printf 'pid: \n'
  fi
  printf 'backend: qemu\n'
  printf 'accel: %s\n' "${ANDROID_AGENT_ACCEL:-unknown}"
  printf 'adb: %s\n' "$serial"
  printf 'vnc: 127.0.0.1:%s\n' $((5900 + ${ANDROID_AGENT_VNC_DISPLAY:-5}))
  printf 'disk: %s\n' "$(disk_path)"
  printf 'log: %s\n' "$(log_path)"
  if pid=$(qemu_pid); then
    state=$(command adb -s "$serial" get-state 2>/dev/null || true)
    if [[ -z "$state" ]]; then
      command adb connect "$serial" >/dev/null 2>&1 || true
      state=$(command adb -s "$serial" get-state 2>/dev/null || true)
    fi
    printf 'adb_state: %s\n' "${state:-disconnected}"
    boot=$(command adb -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)
    printf 'boot_completed: %s\n' "${boot:-0}"
  else
    printf 'adb_state: \n'
    printf 'boot_completed: \n'
  fi
  if [[ -f "$ANDROID_AGENT_HOME/last-boot-completed" ]]; then
    printf 'last_boot_completed: %s\n' "$(cat "$ANDROID_AGENT_HOME/last-boot-completed")"
  fi
}

wait_boot() {
  local timeout=${1:-}
  apply_defaults
  if [[ -z "$timeout" ]]; then
    if [[ "${ANDROID_AGENT_ACCEL}" == kvm ]]; then
      timeout=600
    else
      timeout=2400
    fi
  fi
  require_int "$timeout"
  local serial deadline n boot
  serial=$(adb_serial)
  deadline=$((SECONDS + timeout))
  n=0
  info "Waiting up to ${timeout}s for sys.boot_completed on ${serial}."
  while ((SECONDS < deadline)); do
    if [[ "${ANDROID_AGENT_BACKEND:-qemu}" == qemu ]] && ! qemu_pid >/dev/null; then
      info "QEMU exited while waiting. Last log lines:"
      tail -n 40 "$(log_path)" >&2 || true
      die "guest exited before boot completed"
    fi
    command adb connect "$serial" >/dev/null 2>&1 || true
    boot=$(command adb -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)
    if [[ "$boot" == 1 ]]; then
      date -Is >"$ANDROID_AGENT_HOME/last-boot-completed"
      info "boot completed"
      return 0
    fi
    n=$((n + 1))
    if ((n % 6 == 1)); then
      info "still booting ($((deadline - SECONDS))s left)"
    fi
    sleep 5
  done
  die "timed out after ${timeout}s waiting for sys.boot_completed"
}
