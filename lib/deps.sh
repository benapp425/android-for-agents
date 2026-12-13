# shellcheck shell=bash
# Host package checks. Sourced by androidctl.

missing_packages() {
  local pkgs=()
  command -v qemu-system-x86_64 >/dev/null 2>&1 || pkgs+=(qemu-system-x86)
  command -v adb >/dev/null 2>&1 || pkgs+=(adb)
  command -v apksigner >/dev/null 2>&1 || pkgs+=(apksigner)
  command -v aapt >/dev/null 2>&1 || pkgs+=(aapt)
  command -v bsdtar >/dev/null 2>&1 || pkgs+=(libarchive-tools)
  command -v curl >/dev/null 2>&1 || pkgs+=(curl)
  command -v mkfs.ext4 >/dev/null 2>&1 || pkgs+=(e2fsprogs)
  command -v debugfs >/dev/null 2>&1 || pkgs+=(e2fsprogs)
  command -v openssl >/dev/null 2>&1 || pkgs+=(openssl)
  command -v python3 >/dev/null 2>&1 || pkgs+=(python3)
  command -v unzip >/dev/null 2>&1 || pkgs+=(unzip)
  if ((${#pkgs[@]} == 0)); then
    return 0
  fi
  printf '%s\n' "${pkgs[@]}" | awk '!seen[$0]++'
}

require_tools() {
  local install_flag=$1
  local pkgs=()
  local line
  if missing_packages >/dev/null; then
    :
  fi
  while IFS= read -r line; do
    [[ -n "$line" ]] && pkgs+=("$line")
  done < <(missing_packages || true)
  if ((${#pkgs[@]} == 0)); then
    if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
      info "python3-tk is not installed. The desktop password window needs it. The localhost web form works without it."
    fi
    return 0
  fi
  if [[ "$install_flag" != install ]]; then
    info "Missing packages: ${pkgs[*]}"
    info "Install them with: sudo apt-get install -y ${pkgs[*]}"
    info "Or re-run: androidctl setup --install-deps"
    return 1
  fi
  command -v apt-get >/dev/null 2>&1 || die "missing tools (${pkgs[*]}). This machine has no apt-get; install them with your distro's packages."
  have_privilege || die "need root or passwordless sudo to install: ${pkgs[*]}"
  run_privileged apt-get update
  run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install -y "${pkgs[@]}"
}

warn_optional_tools() {
  if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
    info "optional: python3-tk is not installed, so the desktop password window is unavailable."
  fi
  if ! command -v ffmpeg >/dev/null 2>&1; then
    info "optional: ffmpeg is not installed. Screenshots still work; PNG encoding does not need it."
  fi
}
