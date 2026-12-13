#!/usr/bin/env python3
"""Save a PNG of the guest screen.

Prefer `adb exec-out screencap`. If adb is not up yet, ask the QEMU monitor
for a PPM and encode a PNG with the standard library.
"""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


def _chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def ppm_to_png(ppm: bytes) -> bytes:
    if not ppm.startswith(b"P6"):
        raise ValueError("not a P6 PPM")
    # Header is ASCII tokens separated by whitespace, then one whitespace
    # byte, then raw RGB. QEMU writes "P6\\nW H\\n255\\n".
    index = 2
    tokens: list[bytes] = []
    while len(tokens) < 3:
        while index < len(ppm) and ppm[index] in b" \t\r\n":
            index += 1
        if index < len(ppm) and ppm[index] == ord("#"):
            while index < len(ppm) and ppm[index] not in b"\r\n":
                index += 1
            continue
        start = index
        while index < len(ppm) and ppm[index] not in b" \t\r\n":
            index += 1
        if start == index:
            raise ValueError("truncated PPM header")
        tokens.append(ppm[start:index])
    if index >= len(ppm) or ppm[index] not in b" \t\r\n":
        raise ValueError("truncated PPM header")
    index += 1
    width, height, depth = (int(token) for token in tokens)
    if depth != 255:
        raise ValueError("only 8-bit PPM is supported")
    expected = width * height * 3
    pixels = ppm[index : index + expected]
    if len(pixels) != expected:
        raise ValueError("truncated PPM pixels")
    raw = bytearray()
    stride = width * 3
    for row in range(height):
        raw.append(0)
        raw.extend(pixels[row * stride : (row + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")


def qemu_monitor(sock_path: str, command: str) -> str:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5)
    sock.connect(sock_path)
    buf = b""
    while b"(qemu)" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    sock.sendall(command.encode() + b"\n")
    buf = b""
    while b"(qemu)" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    sock.close()
    return buf.decode("utf-8", "replace")


def screendump_png(sock_path: str, dest: Path) -> None:
    # The monitor takes the path as the rest of the line, so keep it free of spaces.
    if any(ch.isspace() for ch in str(dest)):
        fd, tmp_name = tempfile.mkstemp(prefix="screen-", suffix=".png")
        os.close(fd)
        png_path = Path(tmp_name)
        cleanup = True
    else:
        png_path = dest
        cleanup = False
    ppm_path = Path("/tmp") / (png_path.name + ".ppm")
    try:
        qemu_monitor(sock_path, f"screendump {ppm_path}")
        png_path.write_bytes(ppm_to_png(ppm_path.read_bytes()))
        if cleanup:
            dest.write_bytes(png_path.read_bytes())
    finally:
        ppm_path.unlink(missing_ok=True)
        if cleanup:
            png_path.unlink(missing_ok=True)


def adb_screencap(dest: Path) -> bool:
    adb = os.environ.get("ANDROID_AGENT_ADB", "adb")
    serial = os.environ.get("ANDROID_AGENT_ADB_SERIAL", "")
    if not serial:
        return False
    subprocess.run([adb, "connect", serial], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    proc = subprocess.run(
        [adb, "-s", serial, "exec-out", "screencap", "-p"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.startswith(b"\x89PNG"):
        return False
    dest.write_bytes(proc.stdout)
    return True


def capture(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if adb_screencap(dest):
        return
    sock = os.environ.get("ANDROID_AGENT_MONITOR_SOCK", "")
    if not sock or not os.path.exists(sock):
        raise SystemExit("adb screencap failed and the QEMU monitor socket is not available")
    screendump_png(sock, dest)


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) != 1:
        print("usage: screenshot.py FILE", file=sys.stderr)
        return 2
    try:
        capture(Path(argv[0]))
    except SystemExit:
        raise
    except Exception as exc:
        print(f"error: could not capture the screen ({exc})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
