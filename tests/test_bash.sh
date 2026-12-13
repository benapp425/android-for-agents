#!/usr/bin/env bash
# Shell-level checks: doctor, dry-run argv, and the ext4 disk layout.
set -euo pipefail

ROOT=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck disable=SC1091
source "$ROOT/lib/common.sh"
# shellcheck disable=SC1091
source "$ROOT/lib/detect.sh"
# shellcheck disable=SC1091
source "$ROOT/lib/image.sh"
# shellcheck disable=SC1091
source "$ROOT/lib/qemu.sh"

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export ANDROID_AGENT_HOME="$tmp/home"

doctor_out=$("$ROOT/androidctl" doctor)
printf '%s\n' "$doctor_out" | grep -q '^backend: qemu$' || fail "doctor backend"
printf '%s\n' "$doctor_out" | grep -q '^accel: ' || fail "doctor accel"
if kvm_usable; then
  printf '%s\n' "$doctor_out" | grep -q '^kvm: available$' || fail "kvm should be available"
  printf '%s\n' "$doctor_out" | grep -q '^accel: kvm$' || fail "accel should be kvm"
else
  printf '%s\n' "$doctor_out" | grep -q '^kvm: unavailable$' || fail "kvm should be unavailable"
  printf '%s\n' "$doctor_out" | grep -q '^accel: tcg$' || fail "accel should be tcg"
fi
if binder_usable; then
  printf '%s\n' "$doctor_out" | grep -q '^binder: available$' || fail "binder"
else
  printf '%s\n' "$doctor_out" | grep -q '^binder: unavailable$' || fail "binder"
fi
printf '%s\n' "$doctor_out" | grep -q "^image_sha256: $BLISS_SHA256$" || fail "pinned hash not in doctor"

dry=$("$ROOT/androidctl" setup --dry-run)
printf '%s\n' "$dry" | grep -q "^iso_sha256: $BLISS_SHA256$" || fail "dry-run hash"
printf '%s\n' "$dry" | grep -q "^iso_url: $BLISS_URL$" || fail "dry-run url"
printf '%s\n' "$dry" | grep -q 'SRC=/bliss' || fail "dry-run cmdline missing SRC=/bliss"
printf '%s\n' "$dry" | grep -q 'HWACCEL=0' || fail "dry-run cmdline missing HWACCEL=0"
printf '%s\n' "$dry" | grep -q 'SETUPWIZARD=0' || fail "dry-run cmdline missing SETUPWIZARD=0"
printf '%s\n' "$dry" | grep -q 'video=1080x1920' || fail "dry-run video"
printf '%s\n' "$dry" | grep -q '127.0.0.1:' || fail "dry-run should bind localhost"
if printf '%s\n' "$dry" | grep -q '0.0.0.0'; then
  fail "dry-run must not bind all interfaces"
fi
if kvm_usable; then
  printf '%s\n' "$dry" | grep -q -- '-accel kvm' || fail "kvm accel flag"
  printf '%s\n' "$dry" | grep -q -- '-cpu host' || fail "kvm cpu"
else
  printf '%s\n' "$dry" | grep -F -q -- '-accel tcg\,thread=multi\,tb-size=1024' || fail "tcg accel flag"
  printf '%s\n' "$dry" | grep -q -- '-cpu max' || fail "tcg cpu"
fi

# Force the other accel string too, without booting.
ANDROID_AGENT_HOME="$tmp/home2" "$ROOT/androidctl" setup --dry-run --accel kvm >"$tmp/kvm.txt"
grep -q -- '-accel kvm' "$tmp/kvm.txt" || fail "forced kvm argv"
grep -q -- '-cpu host' "$tmp/kvm.txt" || fail "forced kvm cpu"
ANDROID_AGENT_HOME="$tmp/home3" "$ROOT/androidctl" setup --dry-run --accel tcg >"$tmp/tcg.txt"
grep -F -q -- '-accel tcg\,thread=multi\,tb-size=1024' "$tmp/tcg.txt" || fail "forced tcg argv"

# iso_member finds root files in an archive bsdtar can read.
stage=$tmp/stage
mkdir -p "$stage"
printf 'kern' >"$stage/kernel"
printf 'init' >"$stage/initrd.img"
printf 'sys' >"$stage/system.sfs"
mkdir -p "$stage/nested"
printf 'wrong' >"$stage/nested/kernel"
tar -cf "$tmp/fake.iso" -C "$stage" kernel initrd.img system.sfs nested/kernel
# shellcheck disable=SC2034
ISO_FILE=$tmp/fake.iso
[[ "$(iso_member kernel)" == kernel ]] || fail "iso_member should prefer the shorter root path"
[[ "$(iso_member initrd.img)" == initrd.img ]] || fail "iso_member initrd"
[[ "$(iso_member system.sfs)" == system.sfs ]] || fail "iso_member system"

tree=$tmp/tree
mkdir -p "$tree"
printf 'kern' >"$tree/kernel"
printf 'init' >"$tree/initrd.img"
printf 'sys' >"$tree/system.sfs"
img=$tmp/disk.img
make_sparse_ext4 "$img" 32M
install_tree_debugfs "$img" "$tree"
assert_disk_layout "$img"
listing=$(debugfs -R "ls bliss" "$img")
printf '%s\n' "$listing" | grep -q kernel || fail "debugfs kernel"
printf '%s\n' "$listing" | grep -q 'initrd.img' || fail "debugfs initrd"
printf '%s\n' "$listing" | grep -q 'system.sfs' || fail "debugfs system"
printf '%s\n' "$listing" | grep -q data || fail "debugfs data"

if have_privilege; then
  img2=$tmp/disk-mount.img
  make_sparse_ext4 "$img2" 64M
  install_tree_mount "$img2" "$tree"
  assert_disk_layout "$img2"
else
  echo "skip mount-path disk test (no passwordless sudo)"
fi

echo "bash tests ok"
