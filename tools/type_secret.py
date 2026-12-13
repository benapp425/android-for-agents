#!/usr/bin/env python3
"""Hand a secret from the human to the Android guest.

The secret is typed into a local window or a localhost-only web form. It is
not accepted on the command line, from the environment, or from stdin, and
this program does not print it, log it, or write it to disk.

There is intentionally no terminal prompt. The agent that launched this
command shares that terminal, so a prompt there would show the secret to the
agent.
"""

from __future__ import annotations

import argparse
import html
import os
import secrets
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from input_text import encode_chunks, run_adb_shell_script, shell_quote


@dataclass
class Field:
    label: str
    secret: bool
    x: int | None = None
    y: int | None = None
    value: str = ""


def parse_field(spec: str, secret: bool) -> Field:
    label = spec
    x = y = None
    if "@" in spec:
        label, coords = spec.rsplit("@", 1)
        parts = coords.split(",")
        if len(parts) != 2:
            raise SystemExit(f"bad coordinates in field: {spec}")
        try:
            x = int(parts[0])
            y = int(parts[1])
        except ValueError as exc:
            raise SystemExit(f"bad coordinates in field: {spec}") from exc
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            raise SystemExit("coordinates out of range")
    label = label.strip()
    if not label or any(ord(ch) < 32 for ch in label) or len(label) > 80:
        raise SystemExit("field label must be 1-80 characters without control characters")
    return Field(label=label, secret=secret, x=x, y=y)


def guest_sleep_seconds(delay: float) -> int:
    if delay <= 0:
        return 0
    return max(1, int(round(delay)))


def build_shell_script(
    fields: list[Field],
    *,
    tap_delay: float,
    then_tap: tuple[int, int] | None,
    press_enter: bool,
) -> str:
    """Build a guest shell script. Caller must not log the result."""
    pause = guest_sleep_seconds(tap_delay)
    lines = ["set -e"]
    for index, field in enumerate(fields):
        if field.x is not None and field.y is not None:
            lines.append(f"input tap {field.x} {field.y}")
            if pause:
                lines.append(f"sleep {pause}")
        for chunk in encode_chunks(field.value):
            lines.append(f"input text {shell_quote(chunk)}")
        if press_enter and index == len(fields) - 1:
            lines.append("input keyevent KEYCODE_ENTER")
    if then_tap is not None:
        lines.append(f"input tap {then_tap[0]} {then_tap[1]}")
    lines.append("exit 0")
    return "\n".join(lines) + "\n"


def deliver(fields: list[Field], *, tap_delay: float, then_tap: tuple[int, int] | None, press_enter: bool) -> None:
    for field in fields:
        if not field.value:
            raise RuntimeError("empty")
        if len(field.value) > 1024:
            raise RuntimeError("too long")
    script = build_shell_script(fields, tap_delay=tap_delay, then_tap=then_tap, press_enter=press_enter)
    try:
        run_adb_shell_script(script, reveal_errors=False)
    finally:
        # Drop the only copy we built before returning to the caller.
        script = ""
        for field in fields:
            field.value = ""


def _form_html(fields: list[Field], token: str, message: str) -> bytes:
    rows = []
    for index, field in enumerate(fields):
        kind = "password" if field.secret else "text"
        label = html.escape(field.label, quote=True)
        autofocus = " autofocus" if index == 0 else ""
        rows.append(
            f'<label for="f{index}">{label}</label>'
            f'<input id="f{index}" name="f{index}" type="{kind}" maxlength="1024" '
            f'autocomplete="off" spellcheck="false" required{autofocus}>'
        )
    notice = html.escape(message, quote=True)
    body = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<title>Type a secret</title>
<style>
  body {{ font: 16px sans-serif; margin: 2rem auto; max-width: 28rem; color: #111; }}
  label {{ display: block; margin-top: 1rem; }}
  input {{ width: 100%; box-sizing: border-box; font-size: 1.1rem; padding: 0.4rem; }}
  button {{ margin-top: 1.2rem; font-size: 1rem; padding: 0.4rem 0.8rem; }}
  p {{ color: #333; }}
</style>
</head>
<body>
<p>{notice}</p>
<form method="post" action="/{token}" autocomplete="off">
{''.join(rows)}
<button type="submit">Send to device</button>
</form>
<p>This page is only on this computer. The text is typed into Android and is not saved here.</p>
</body>
</html>
"""
    return body.encode()


class _QuietHandler(BaseHTTPRequestHandler):
    fields: list[Field]
    token: str
    tap_delay: float
    then_tap: tuple[int, int] | None
    press_enter: bool
    done: threading.Event
    failed: str

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def _send(self, code: int, body: bytes, content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _path_ok(self) -> bool:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.query:
            return False
        return secrets.compare_digest(parsed.path, "/" + self.token)

    def do_GET(self) -> None:  # noqa: N802
        if not self._path_ok():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        self._send(200, _form_html(self.fields, self.token, "Type the secret, then send it to the device."))

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._post()
        except Exception:
            self.failed = "delivery failed"
            self._send(500, b"Could not deliver to the device.", "text/plain; charset=utf-8")
            self.done.set()

    def _post(self) -> None:
        if not self._path_ok():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 8192:
            self._send(400, b"bad request", "text/plain; charset=utf-8")
            return
        raw = self.rfile.read(length)
        ctype = self.headers.get("Content-Type", "")
        if "application/x-www-form-urlencoded" not in ctype and ctype != "":
            # Browsers send urlencoded by default. Reject anything else so a
            # file upload cannot land on disk.
            if "multipart/" in ctype:
                self._send(400, b"bad request", "text/plain; charset=utf-8")
                return
        data = urllib.parse.parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
        values: list[str] = []
        for index in range(len(self.fields)):
            got = data.get(f"f{index}", [""])[0]
            values.append(got)
        if any(not value for value in values):
            self._send(400, _form_html(self.fields, self.token, "Enter a value in every field."))
            return
        for field, value in zip(self.fields, values):
            field.value = value
        try:
            deliver(
                self.fields,
                tap_delay=self.tap_delay,
                then_tap=self.then_tap,
                press_enter=self.press_enter,
            )
        except Exception:
            for field in self.fields:
                field.value = ""
            self.failed = "delivery failed"
            self._send(500, b"Could not deliver to the device.", "text/plain; charset=utf-8")
            self.done.set()
            return
        for field in self.fields:
            field.value = ""
        self._send(200, b"Sent to the device. You can close this window.", "text/plain; charset=utf-8")
        self.done.set()


def run_web(
    fields: list[Field],
    *,
    tap_delay: float,
    then_tap: tuple[int, int] | None,
    press_enter: bool,
    timeout: float,
) -> None:
    token = secrets.token_urlsafe(24)
    done = threading.Event()
    handler = type(
        "Handler",
        (_QuietHandler,),
        {
            "fields": fields,
            "token": token,
            "tap_delay": tap_delay,
            "then_tap": then_tap,
            "press_enter": press_enter,
            "done": done,
            "failed": "",
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    if server.server_address[0] != "127.0.0.1":
        server.server_close()
        raise SystemExit("refusing to bind a non-loopback address")
    port = server.server_address[1]
    print(
        f"Open http://127.0.0.1:{port}/{token} in a browser on this machine.",
        file=sys.stderr,
        flush=True,
    )
    print(
        "If you are connected over SSH, forward that port. The secret is typed in the browser and is not printed here.",
        file=sys.stderr,
        flush=True,
    )
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and not done.is_set():
            server.timeout = 0.5
            server.handle_request()
    finally:
        server.server_close()
    if not done.is_set():
        raise SystemExit("timed out waiting for the form")
    if handler.failed:
        raise SystemExit("could not type into the device")


def run_gui(
    fields: list[Field],
    *,
    tap_delay: float,
    then_tap: tuple[int, int] | None,
    press_enter: bool,
) -> None:
    try:
        import tkinter as tk
    except ImportError as exc:
        raise SystemExit("python3-tk is not installed. Re-run with --web.") from exc

    root = tk.Tk()
    root.title("Type a secret")
    root.geometry("480x" + str(160 + 70 * len(fields)))
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    tk.Label(root, text="Type the secret, then send it to the device.", font=("Sans", 12)).pack(pady=8)
    entries: list[tk.Entry] = []
    for field in fields:
        tk.Label(root, text=field.label, font=("Sans", 11)).pack()
        entry = tk.Entry(root, show="•" if field.secret else "", font=("Sans", 14), width=32)
        entry.pack(pady=4)
        entries.append(entry)
    entries[0].focus_force()
    status = tk.Label(root, text="", font=("Sans", 11))
    status.pack(pady=6)

    def submit(_event: object = None) -> None:
        try:
            for field, entry in zip(fields, entries):
                field.value = entry.get()
                entry.delete(0, "end")
            deliver(fields, tap_delay=tap_delay, then_tap=then_tap, press_enter=press_enter)
        except Exception:
            for field in fields:
                field.value = ""
            status.config(text="Could not type into the device.")
            return
        status.config(text="Sent to the device. You can close this window.")
        root.after(600, root.destroy)

    for entry in entries:
        entry.bind("<Return>", submit)
    tk.Button(root, text="Send to device", command=submit, font=("Sans", 12)).pack(pady=8)
    root.mainloop()


def default_delay() -> float:
    accel = os.environ.get("ANDROID_AGENT_ACCEL", "tcg")
    if accel == "kvm":
        return 1.0
    return 3.0


def want_gui(mode: str) -> bool:
    if mode == "web":
        return False
    if mode == "gui":
        return True
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Have the human type a secret into the guest.")
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--web", action="store_true")
    parser.add_argument("--field", action="append", default=[], help="visible field LABEL[@X,Y]")
    parser.add_argument("--secret-field", action="append", default=[], help="masked field LABEL[@X,Y]")
    parser.add_argument("--then-tap", nargs=2, type=int, metavar=("X", "Y"))
    parser.add_argument("--enter", action="store_true", help="press Enter after the last field")
    parser.add_argument("--tap-delay", type=float, default=None, help="seconds to wait after a tap, on the guest")
    parser.add_argument("--timeout", type=float, default=900, help="seconds to wait for the web form")
    args = parser.parse_args(argv)
    if args.gui and args.web:
        print("error: pass only one of --gui and --web", file=sys.stderr)
        return 2
    fields: list[Field] = []
    for spec in args.field:
        fields.append(parse_field(spec, secret=False))
    for spec in args.secret_field:
        fields.append(parse_field(spec, secret=True))
    if not fields:
        fields.append(Field(label="Password", secret=True))
    then_tap = None
    if args.then_tap is not None:
        x, y = args.then_tap
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            print("error: coordinates out of range", file=sys.stderr)
            return 2
        then_tap = (x, y)
    delay = default_delay() if args.tap_delay is None else args.tap_delay
    if delay < 0 or delay > 30:
        print("error: tap delay must be between 0 and 30 seconds", file=sys.stderr)
        return 2
    mode = "web" if args.web else "gui" if args.gui else "auto"
    try:
        if want_gui(mode):
            run_gui(fields, tap_delay=delay, then_tap=then_tap, press_enter=args.enter)
        else:
            if mode == "gui":
                print("error: no display or python3-tk. Re-run with --web.", file=sys.stderr)
                return 2
            run_web(
                fields,
                tap_delay=delay,
                then_tap=then_tap,
                press_enter=args.enter,
                timeout=args.timeout,
            )
    except SystemExit as exc:
        if exc.code not in (0, None):
            print(f"error: {exc}", file=sys.stderr)
            return 1
        raise
    except Exception:
        print("error: could not type into the device", file=sys.stderr)
        return 1
    print("Typed into the device.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
