#!/usr/bin/env python3
"""Send lines to the guest serial socket and print whatever comes back.

Kernel logs and a debug shell share this socket. Commands are only useful
when the guest is sitting at a shell. Nothing sent here should be a secret:
the bytes are written to our stdout so the agent can read them.
"""

from __future__ import annotations

import os
import socket
import sys


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    sock_path = os.environ.get("ANDROID_AGENT_SERIAL_SOCK", "")
    if not sock_path:
        print("error: ANDROID_AGENT_SERIAL_SOCK is not set", file=sys.stderr)
        return 2
    if not argv:
        print("usage: serial_cmd.py COMMAND...", file=sys.stderr)
        return 2
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(2)
    try:
        sock.connect(sock_path)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for command in argv:
        sock.sendall(command.encode() + b"\n")
    chunks: list[bytes] = []
    try:
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
    except TimeoutError:
        pass
    except socket.timeout:
        pass
    sock.close()
    sys.stdout.buffer.write(b"".join(chunks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
