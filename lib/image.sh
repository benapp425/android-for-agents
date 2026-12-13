# shellcheck shell=bash
# Download the pinned BlissOS ISO and build a bootable ext4 disk.
# Sourced by androidctl.
#
# The disk is a whole-disk ext4 image (no partition table) with:
#   /bliss/kernel
#   /bliss/initrd.img
#   /bliss/system.sfs
#   /bliss/data/          empty directory; the guest bind-mounts this as /data
# QEMU direct-boots the kernel and initrd from the host. The guest initramfs
# scans block devices for $SRC/system.sfs (SRC=/bliss) and, when bliss/data
# is a directory on ext4, keeps app data there. That is the manual-install
# layout BlissOS documents, and it is what the initramfs in this ISO implements.
# The interactive installer is not used.

SETUP_MOUNTS=()

cleanup_mounts() {
  local m
  if ((${#SETUP_MOUNTS[@]} == 0)); then
    return 0
  fi
  for m in "${SETUP_MOUNTS[@]}"; do
    if [[ -n "$m" ]] && mountpoint -q "$m" 2>/dev/null; then
      run_privileged umount "$m" || run_privileged umount -l "$m" || true
    fi
    if [[ -n "$m" && -d "$m" ]]; then
      rm -rf "$m"
    fi
  done
  SETUP_MOUNTS=()
}

iso_sha256() {
  sha256sum "$1" | awk '{print $1}'
}

iso_hash_ok() {
  local file=$1
  local got
  [[ -f "$file" ]] || return 1
  got=$(iso_sha256 "$file")
  [[ "$got" == "$BLISS_SHA256" ]]
}

# Print the archive member whose basename matches want, preferring the
# shortest path (the ISO root over a nested copy).
iso_member() {
  local want=$1
  local name base best="" bestlen=99999 len
  [[ -n "${ISO_FILE:-}" && -f "$ISO_FILE" ]] || return 1
  while IFS= read -r name; do
    [[ -z "$name" || "$name" == */ ]] && continue
    base=${name##*/}
    [[ "${base,,}" == "${want,,}" ]] || continue
    len=${#name}
    if ((len < bestlen)); then
      best=$name
      bestlen=$len
    fi
  done < <(bsdtar -tf "$ISO_FILE")
  [[ -n "$best" ]] || return 1
  printf '%s\n' "$best"
}

download_iso() {
  local dest
  dest=$(iso_path)
  if iso_hash_ok "$dest"; then
    info "ISO already present and the pinned SHA-256 matches."
    return 0
  fi
  if [[ -f "$dest" ]]; then
    info "ISO is present but the checksum does not match the pin. Downloading again."
    rm -f "$dest"
  fi
  local tmp="${dest}.partial"
  info "Downloading BlissOS 15.9.2 Go+GApps (about 2 GB)."
  info "URL: $BLISS_URL"
  curl -fL --retry 5 --retry-delay 2 -C - -o "$tmp" "$BLISS_URL"
  if ! iso_hash_ok "$tmp"; then
    rm -f "$tmp"
    die "downloaded ISO does not match pinned SHA-256 $BLISS_SHA256"
  fi
  mv "$tmp" "$dest"
  chmod 644 "$dest"
  info "ISO checksum matches the pin."
}

make_sparse_ext4() {
  local img=$1 size=$2
  rm -f "$img"
  truncate -s "$size" "$img"
  mkfs.ext4 -F -q -L bliss -b 4096 -m 0 "$img"
  chmod 600 "$img"
}

# Copy a prepared tree (kernel, initrd.img, system.sfs) into /bliss using
# debugfs, so this works without permission to mount loop devices.
install_tree_debugfs() {
  local img=$1 src=$2
  local cmd kernel initrd system
  kernel=$src/kernel
  initrd=$src/initrd.img
  if [[ -f "$src/system.sfs" ]]; then
    system=$src/system.sfs
  elif [[ -f "$src/system.img" ]]; then
    system=$src/system.img
  else
    die "tree $src has neither system.sfs nor system.img"
  fi
  [[ -f "$kernel" && -f "$initrd" ]] || die "tree $src is missing kernel or initrd.img"
  case "$kernel$initrd$system$img" in
    *[[:space:]]*)
      die "debugfs install cannot handle whitespace in paths"
      ;;
  esac
  cmd=$(mktemp)
  {
    printf 'mkdir bliss\n'
    printf 'mkdir bliss/data\n'
    printf 'write %s bliss/kernel\n' "$kernel"
    printf 'write %s bliss/initrd.img\n' "$initrd"
    if [[ "$(basename "$system")" == system.img ]]; then
      printf 'write %s bliss/system.img\n' "$system"
    else
      printf 'write %s bliss/system.sfs\n' "$system"
    fi
    if [[ -f "$src/ramdisk.img" ]]; then
      printf 'write %s bliss/ramdisk.img\n' "$src/ramdisk.img"
    fi
  } >"$cmd"
  debugfs -w -f "$cmd" "$img"
  rm -f "$cmd"
}

disk_mount() {
  local img=$1
  DISK_MNT=$(mktemp -d)
  SETUP_MOUNTS+=("$DISK_MNT")
  run_privileged mount -o loop "$img" "$DISK_MNT"
}

install_tree_mount() {
  local img=$1 src=$2
  local system_name=system.sfs
  [[ -f "$src/kernel" && -f "$src/initrd.img" ]] || die "tree $src is missing kernel or initrd.img"
  if [[ -f "$src/system.sfs" ]]; then
    system_name=system.sfs
  elif [[ -f "$src/system.img" ]]; then
    system_name=system.img
  else
    die "tree $src has neither system.sfs nor system.img"
  fi
  disk_mount "$img"
  run_privileged mkdir -p "$DISK_MNT/bliss/data"
  run_privileged cp -a "$src/kernel" "$DISK_MNT/bliss/kernel"
  run_privileged cp -a "$src/initrd.img" "$DISK_MNT/bliss/initrd.img"
  run_privileged cp -a "$src/$system_name" "$DISK_MNT/bliss/$system_name"
  if [[ -f "$src/ramdisk.img" ]]; then
    run_privileged cp -a "$src/ramdisk.img" "$DISK_MNT/bliss/ramdisk.img"
  fi
  run_privileged chmod 755 "$DISK_MNT/bliss" "$DISK_MNT/bliss/data"
  run_privileged chmod 644 "$DISK_MNT/bliss/kernel" "$DISK_MNT/bliss/initrd.img" "$DISK_MNT/bliss/$system_name"
  sync
  run_privileged umount "$DISK_MNT"
  rm -rf "$DISK_MNT"
  SETUP_MOUNTS=()
}

extract_member_as_user() {
  local member=$1 dest=$2
  local tmp base
  mkdir -p "$(dirname "$dest")"
  if [[ "$member" == */* ]]; then
    tmp=$(mktemp -d)
    bsdtar -x -f "$ISO_FILE" -C "$tmp" "$member"
    cp "$tmp/$member" "$dest"
    rm -rf "$tmp"
  else
    base=$(dirname "$dest")
    bsdtar -x -f "$ISO_FILE" -C "$base" "$member"
    if [[ "$base/$member" != "$dest" ]]; then
      mv "$base/$member" "$dest"
    fi
  fi
  chmod 644 "$dest"
}

extract_member_privileged() {
  local member=$1 dest_dir=$2 dest_name=$3
  local tmp
  if [[ "$member" == */* ]]; then
    tmp=$(mktemp -d)
    bsdtar -x -f "$ISO_FILE" -C "$tmp" "$member"
    run_privileged cp "$tmp/$member" "$dest_dir/$dest_name"
    rm -rf "$tmp"
  else
    run_privileged bsdtar -x -f "$ISO_FILE" -C "$dest_dir" "$member"
    if [[ "$member" != "$dest_name" ]]; then
      run_privileged mv "$dest_dir/$member" "$dest_dir/$dest_name"
    fi
  fi
  run_privileged chmod 644 "$dest_dir/$dest_name"
}

install_iso_onto_disk() {
  local disk=$1
  local kmem imem smem
  kmem=$(iso_member kernel) || die "ISO has no kernel"
  imem=$(iso_member initrd.img) || die "ISO has no initrd.img"
  if ! smem=$(iso_member system.sfs); then
    smem=$(iso_member system.img) || die "ISO has neither system.sfs nor system.img"
  fi
  mkdir -p "$ANDROID_AGENT_HOME/boot"
  extract_member_as_user "$kmem" "$(kernel_path)"
  extract_member_as_user "$imem" "$(initrd_path)"

  if have_privilege; then
    info "Copying the system onto the disk. system.sfs is about 2 GB."
    disk_mount "$disk"
    run_privileged mkdir -p "$DISK_MNT/bliss/data"
    run_privileged chmod 755 "$DISK_MNT/bliss" "$DISK_MNT/bliss/data"
    extract_member_privileged "$kmem" "$DISK_MNT/bliss" kernel
    extract_member_privileged "$imem" "$DISK_MNT/bliss" initrd.img
    if [[ "${smem##*/}" == "system.img" || "${smem##*/}" == "SYSTEM.IMG" ]]; then
      extract_member_privileged "$smem" "$DISK_MNT/bliss" system.img
    else
      extract_member_privileged "$smem" "$DISK_MNT/bliss" system.sfs
    fi
    if rmem=$(iso_member ramdisk.img); then
      extract_member_privileged "$rmem" "$DISK_MNT/bliss" ramdisk.img
    fi
    sync
    run_privileged umount "$DISK_MNT"
    rm -rf "$DISK_MNT"
    SETUP_MOUNTS=()
  else
    info "No permission to mount loop devices. Falling back to debugfs. Copying system.sfs (about 2 GB) this way is slower."
    local stage
    stage=$(mktemp -d)
    extract_member_as_user "$kmem" "$stage/kernel"
    extract_member_as_user "$imem" "$stage/initrd.img"
    if [[ "${smem##*/}" == "system.img" || "${smem##*/}" == "SYSTEM.IMG" ]]; then
      extract_member_as_user "$smem" "$stage/system.img"
    else
      extract_member_as_user "$smem" "$stage/system.sfs"
    fi
    install_tree_debugfs "$disk" "$stage"
    rm -rf "$stage"
  fi
}

assert_disk_layout() {
  local img=$1
  local listing
  listing=$(debugfs -R "ls bliss" "$img" 2>/dev/null || true)
  printf '%s\n' "$listing" | grep -q 'kernel' || die "disk is missing /bliss/kernel"
  printf '%s\n' "$listing" | grep -q 'initrd.img' || die "disk is missing /bliss/initrd.img"
  printf '%s\n' "$listing" | grep -q 'data' || die "disk is missing /bliss/data"
  if ! printf '%s\n' "$listing" | grep -q 'system.sfs'; then
    printf '%s\n' "$listing" | grep -q 'system.img' || die "disk is missing /bliss/system.sfs"
  fi
}

check_disk_fs() {
  local img=$1
  # e2fsck prints to stdout. -n is read-only. Exit 0 means clean.
  e2fsck -f -n "$img"
}

build_disk() {
  local force=$1
  local disk stamp
  disk=$(disk_path)
  stamp="$ANDROID_AGENT_HOME/disk.stamp"
  if [[ "$force" != 1 && -f "$disk" && -f "$stamp" ]]; then
    local recorded
    recorded=$(awk '{print $1; exit}' "$stamp")
    if [[ "$recorded" == "$BLISS_SHA256" ]]; then
      info "Disk already built for this ISO. Pass --force to rebuild it."
      return 0
    fi
  fi
  if qemu_running; then
    die "the guest is running. Stop it before rebuilding the disk."
  fi
  info "Creating a ${ANDROID_AGENT_DISK_SIZE} sparse ext4 disk at $disk"
  make_sparse_ext4 "$disk" "$ANDROID_AGENT_DISK_SIZE"
  install_iso_onto_disk "$disk"
  assert_disk_layout "$disk"
  check_disk_fs "$disk"
  printf '%s %s\n' "$BLISS_SHA256" "$ANDROID_AGENT_DISK_SIZE" >"$stamp"
  chmod 600 "$stamp" "$disk"
  info "Disk ready. The first boot initializes /bliss/data and takes a while."
}
