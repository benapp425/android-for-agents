# shellcheck shell=bash
# Host capability checks. Sourced by androidctl.

kvm_usable() {
  [[ -c /dev/kvm && -r /dev/kvm && -w /dev/kvm ]] || return 1
  python3 - <<'PY'
import os, sys
try:
    fd = os.open("/dev/kvm", os.O_RDWR)
except OSError:
    sys.exit(1)
else:
    os.close(fd)
PY
}

binder_usable() {
  [[ -e /dev/binder || -e /dev/binderfs/binder || -e /dev/binderfs/binder-control ]]
}

default_cpus() {
  local n
  n=$(nproc)
  if ((n > 6)); then
    n=6
  fi
  if ((n < 1)); then
    n=1
  fi
  printf '%s\n' "$n"
}

apply_defaults() {
  : "${ANDROID_AGENT_BACKEND:=qemu}"
  : "${ANDROID_AGENT_ADB_PORT:=5555}"
  : "${ANDROID_AGENT_VNC_DISPLAY:=5}"
  : "${ANDROID_AGENT_MEMORY_MB:=6144}"
  : "${ANDROID_AGENT_DISK_SIZE:=24G}"
  : "${ANDROID_AGENT_VIDEO:=1080x1920}"
  : "${ANDROID_AGENT_VIRT_WIFI:=0}"
  if [[ -z "${ANDROID_AGENT_CPUS:-}" ]]; then
    ANDROID_AGENT_CPUS=$(default_cpus)
  fi
  if [[ -z "${ANDROID_AGENT_ACCEL:-}" ]]; then
    if kvm_usable; then
      ANDROID_AGENT_ACCEL=kvm
    else
      ANDROID_AGENT_ACCEL=tcg
    fi
  fi
}

validate_settings() {
  [[ "$ANDROID_AGENT_BACKEND" == qemu || "$ANDROID_AGENT_BACKEND" == redroid || "$ANDROID_AGENT_BACKEND" == waydroid ]] ||
    die "backend must be qemu, redroid, or waydroid"
  [[ "$ANDROID_AGENT_ACCEL" == kvm || "$ANDROID_AGENT_ACCEL" == tcg ]] ||
    die "accel must be kvm or tcg"
  [[ "$ANDROID_AGENT_MEMORY_MB" =~ ^[0-9]+$ ]] || die "memory must be an integer (MB)"
  ((ANDROID_AGENT_MEMORY_MB >= 1024 && ANDROID_AGENT_MEMORY_MB <= 32768)) ||
    die "memory must be between 1024 and 32768 MB"
  [[ "$ANDROID_AGENT_CPUS" =~ ^[0-9]+$ ]] || die "cpus must be an integer"
  ((ANDROID_AGENT_CPUS >= 1 && ANDROID_AGENT_CPUS <= 16)) || die "cpus must be between 1 and 16"
  [[ "$ANDROID_AGENT_ADB_PORT" =~ ^[0-9]+$ ]] || die "adb port must be an integer"
  ((ANDROID_AGENT_ADB_PORT >= 1024 && ANDROID_AGENT_ADB_PORT <= 65535)) ||
    die "adb port must be between 1024 and 65535"
  [[ "$ANDROID_AGENT_VNC_DISPLAY" =~ ^[0-9]+$ ]] || die "vnc display must be an integer"
  ((ANDROID_AGENT_VNC_DISPLAY <= 99)) || die "vnc display must be 0-99"
  [[ "$ANDROID_AGENT_DISK_SIZE" =~ ^([0-9]+)([GM])$ ]] || die "disk size must look like 24G or 16384M"
  local disk_n=${BASH_REMATCH[1]} disk_u=${BASH_REMATCH[2]}
  if [[ "$disk_u" == G ]]; then
    ((disk_n >= 8 && disk_n <= 128)) || die "disk size must be between 8G and 128G"
  else
    ((disk_n >= 8192 && disk_n <= 131072)) || die "disk size must be between 8192M and 131072M"
  fi
  [[ "$ANDROID_AGENT_VIDEO" =~ ^([0-9]+)x([0-9]+)$ ]] || die "video must look like 1080x1920"
  local vw=${BASH_REMATCH[1]} vh=${BASH_REMATCH[2]}
  ((vw >= 320 && vw <= 4096 && vh >= 320 && vh <= 4096)) || die "video size out of range"
  [[ "$ANDROID_AGENT_VIRT_WIFI" == 0 || "$ANDROID_AGENT_VIRT_WIFI" == 1 ]] ||
    die "ANDROID_AGENT_VIRT_WIFI must be 0 or 1"
}

mem_available_mb() {
  local kb
  kb=$(awk '/MemAvailable:/ {print $2; exit}' /proc/meminfo)
  if [[ -z "$kb" ]]; then
    printf '0\n'
    return
  fi
  printf '%s\n' $((kb / 1024))
}

tool_path() {
  local bin=$1
  if command -v "$bin" >/dev/null 2>&1; then
    command -v "$bin"
  else
    printf 'missing\n'
  fi
}

doctor() {
  apply_defaults
  local kvm binder accel
  if kvm_usable; then
    kvm="available"
  else
    kvm="unavailable"
  fi
  if binder_usable; then
    binder="available"
  else
    binder="unavailable"
  fi
  if [[ "$kvm" == available ]]; then
    accel="kvm"
  else
    accel="tcg"
  fi
  printf 'backend: qemu\n'
  printf 'accel: %s\n' "$accel"
  printf 'kvm: %s\n' "$kvm"
  printf 'binder: %s\n' "$binder"
  printf 'qemu: %s\n' "$(tool_path qemu-system-x86_64)"
  printf 'adb: %s\n' "$(tool_path adb)"
  printf 'apksigner: %s\n' "$(tool_path apksigner)"
  printf 'aapt: %s\n' "$(tool_path aapt)"
  printf 'bsdtar: %s\n' "$(tool_path bsdtar)"
  printf 'openssl: %s\n' "$(tool_path openssl)"
  printf 'docker: %s\n' "$(tool_path docker)"
  printf 'waydroid: %s\n' "$(tool_path waydroid)"
  printf 'memory_available_mb: %s\n' "$(mem_available_mb)"
  printf 'guest_memory_mb: %s\n' "$ANDROID_AGENT_MEMORY_MB"
  printf 'cpus: %s\n' "$ANDROID_AGENT_CPUS"
  printf 'data_dir: %s\n' "$ANDROID_AGENT_HOME"
  printf 'image: BlissOS %s (Android %s, API %s)\n' "15.9.2 Go+GApps" "$BLISS_ANDROID" "$BLISS_API"
  printf 'image_sha256: %s\n' "$BLISS_SHA256"
  if [[ "$kvm" == available ]]; then
    printf 'note: KVM is available, so QEMU will use hardware virtualization.\n'
  else
    printf 'note: KVM is not available, so QEMU will use TCG software emulation. First boot is slow (about 15 minutes on the reference host) and each tap takes a few seconds.\n'
  fi
  if [[ "$binder" == available ]]; then
    printf 'note: binder is available. redroid (if docker works) and Waydroid can be selected with "androidctl setup --backend redroid" or "--backend waydroid". They are faster than TCG but their stock images do not include BlissOS ARM translation, so an arm64-only app may not run. QEMU + BlissOS stays the default.\n'
  else
    printf 'note: binder is not available, so redroid and Waydroid cannot run on this kernel. QEMU is the path that works here.\n'
  fi
}
