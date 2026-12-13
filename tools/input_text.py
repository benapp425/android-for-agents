#!/usr/bin/env python3
"""Encode text for `adb shell input text` and send it without a local shell.

Android's `input text` treats the two characters "%s" as a space, and a "%"
also consumes the following character as an escape. A literal "%" therefore
has to end its own `input text` call. Everything else is passed through and
single-quoted for the guest shell.

This module never prints the text it sends.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys


def encode_chunks(text: str, limit: int = 180) -> list[str]:
    """Return guest-side `input text` payloads that round-trip to `text`."""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("control characters are not allowed")
    chunks: list[str] = []
    buf: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal size
        if buf:
            chunks.append("".join(buf))
            buf.clear()
            size = 0

    for ch in text:
        if ch == " ":
            piece = "%s"
        elif ch == "%":
            if size + 1 > limit:
                flush()
            buf.append("%")
            size += 1
            flush()
            continue
        else:
            piece = ch
        if size + len(piece) > limit and buf:
            flush()
        buf.append(piece)
        size += len(piece)
    flush()
    return chunks


def shell_quote(value: str) -> str:
    """Quote a string for the guest shell. The result contains no raw newlines."""
    return "'" + value.replace("'", "'\\''") + "'"


def run_adb_shell_script(
    script: str,
    *,
    adb: str | None = None,
    serial: str | None = None,
    reveal_errors: bool = False,
) -> None:
    """Send a script to `adb shell` on stdin so it is not in our argv.

    stdout and stderr are discarded unless reveal_errors is set, and even
    then any line that appears in the script is stripped first.
    """
    adb_bin = adb or os.environ.get("ANDROID_AGENT_ADB", "adb")
    serial_id = serial or os.environ.get("ANDROID_AGENT_ADB_SERIAL", "")
    if not serial_id:
        raise RuntimeError("ANDROID_AGENT_ADB_SERIAL is not set")
    proc = subprocess.run(
        [adb_bin, "-s", serial_id, "shell"],
        input=script.encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        if not reveal_errors:
            raise RuntimeError("adb shell failed")
        err = proc.stderr.decode("utf-8", "replace")
        for line in script.splitlines():
            if line and line in err:
                err = ""
                break
        detail = err.strip()
        if detail:
            raise RuntimeError(f"adb shell failed: {detail}")
        raise RuntimeError("adb shell failed")


def send_text(text: str, *, reveal_errors: bool = False) -> None:
    chunks = encode_chunks(text)
    if not chunks:
        return
    lines = ["set -e"]
    for chunk in chunks:
        lines.append(f"input text {shell_quote(chunk)}")
    lines.append("exit 0")
    run_adb_shell_script("\n".join(lines) + "\n", reveal_errors=reveal_errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Type non-secret text into the guest.")
    parser.add_argument("--send", action="store_true", help="deliver the text over adb")
    parser.add_argument("text", nargs="+")
    args = parser.parse_args(argv)
    text = " ".join(args.text)
    if args.send:
        try:
            send_text(text, reveal_errors=True)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0
    for chunk in encode_chunks(text):
        print(chunk)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
