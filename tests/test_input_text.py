#!/usr/bin/env python3
"""Round-trip checks for adb `input text` escaping."""

from __future__ import annotations

import os
import random
import string
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from input_text import encode_chunks, shell_quote  # noqa: E402


def android_parse(text: str) -> str:
    """Faithful copy of Android's Input.java '%' escape loop."""
    buff = list(text)
    escape = False
    i = 0
    while i < len(buff):
        if escape:
            escape = False
            if buff[i] == "s":
                buff[i] = " "
                i -= 1
                del buff[i]
        if i < len(buff) and buff[i] == "%":
            escape = True
        i += 1
    return "".join(buff)


def recover(text: str) -> str:
    return "".join(android_parse(chunk) for chunk in encode_chunks(text))


class EncodeTests(unittest.TestCase):
    def test_examples(self) -> None:
        samples = [
            "",
            "hello",
            "hello world",
            "100%",
            "100% off",
            "%s",
            "%%",
            "a%sb",
            "it's",
            "a b'c$(id)",
            "café",
            "line",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(recover(sample), sample)

    def test_random_printable(self) -> None:
        alphabet = string.ascii_letters + string.digits + " %$&<>|;()'`\"\\!#*?[]{}~@^+="
        rng = random.Random(1592)
        for length in (1, 2, 8, 40, 200):
            for _ in range(30):
                sample = "".join(rng.choice(alphabet) for _ in range(length))
                self.assertEqual(recover(sample), sample)

    def test_long_string_is_chunked(self) -> None:
        sample = "a" * 500
        chunks = encode_chunks(sample, limit=180)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 180 for chunk in chunks))
        self.assertEqual(recover(sample), sample)

    def test_percent_s_is_split(self) -> None:
        chunks = encode_chunks("%s")
        self.assertEqual(chunks, ["%", "s"])

    def test_rejects_controls(self) -> None:
        with self.assertRaises(ValueError):
            encode_chunks("a\nb")

    def test_shell_quote_roundtrip(self) -> None:
        canary = Path("/tmp/android-agent-quote-canary")
        canary.unlink(missing_ok=True)
        samples = [
            "plain",
            "a b",
            "a'b",
            "a'b'c",
            "$(touch /tmp/android-agent-quote-canary)",
            "`touch /tmp/android-agent-quote-canary`",
            "100%",
            "hello%sworld",
        ]
        for sample in samples:
            quoted = shell_quote(sample)
            out = subprocess.check_output(["bash", "-c", f"printf %s {quoted}"])
            self.assertEqual(out.decode(), sample)
        self.assertFalse(canary.exists())

    def test_script_does_not_execute_metacharacters(self) -> None:
        from type_secret import Field, build_shell_script

        canary = Path(os.environ.get("TMPDIR", "/tmp")) / "android-agent-script-canary"
        canary.unlink(missing_ok=True)
        secret = f"p@ss w'ord;$(touch {canary})%s"
        script = build_shell_script(
            [Field(label="Password", secret=True, value=secret, x=10, y=20)],
            tap_delay=0,
            then_tap=(30, 40),
            press_enter=True,
        )
        wrapper = (
            "input() { printf '%s\\0' \"$@\"; printf '\\n'; }\n"
            "sleep() { :; }\n"
            + script
        )
        out = subprocess.check_output(["bash", "-c", wrapper])
        self.assertFalse(canary.exists(), "guest shell executed a command from the secret")
        # Reconstruct input text payloads and run them through Android's parser.
        payloads: list[str] = []
        for record in out.split(b"\n"):
            if not record:
                continue
            parts = record.split(b"\0")
            parts = [part.decode() for part in parts if part]
            if parts[:2] == ["text"]:
                self.fail(f"input text was split: {parts}")
            if len(parts) >= 2 and parts[0] == "text":
                payloads.append(parts[1])
            if parts[:1] == ["tap"]:
                self.assertEqual(parts, ["tap", "10", "20"] if not payloads else ["tap", "30", "40"])
        self.assertEqual("".join(android_parse(item) for item in payloads), secret)
        self.assertIn("input keyevent KEYCODE_ENTER", script)


if __name__ == "__main__":
    unittest.main()
