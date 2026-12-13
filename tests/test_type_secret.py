#!/usr/bin/env python3
"""The secret handoff must not echo the secret, and must deliver it escaped."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


class WebHandoffTests(unittest.TestCase):
    def test_web_form_hides_secret_and_escapes_it(self) -> None:
        canary = Path("/tmp/android-agent-web-canary")
        canary.unlink(missing_ok=True)
        secret = f"s3cret w'ord;$(touch {canary})%s"
        log = Path("/tmp/android-agent-mock-adb.log")
        log.unlink(missing_ok=True)
        mock = Path("/tmp/android-agent-mock-adb.py")
        mock.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import os, sys
                data = sys.stdin.buffer.read()
                with open(os.environ["MOCK_ADB_LOG"], "ab") as handle:
                    handle.write(b"ARGV\\n")
                    for arg in sys.argv[1:]:
                        handle.write(arg.encode() + b"\\n")
                    handle.write(b"STDIN\\n")
                    handle.write(data)
                """
            )
        )
        mock.chmod(0o755)
        env = os.environ.copy()
        env["ANDROID_AGENT_ADB"] = str(mock)
        env["ANDROID_AGENT_ADB_SERIAL"] = "127.0.0.1:5555"
        env["MOCK_ADB_LOG"] = str(log)
        env["ANDROID_AGENT_ACCEL"] = "kvm"
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "tools" / "type_secret.py"),
                "--web",
                "--timeout",
                "20",
                "--tap-delay",
                "0",
                "--secret-field",
                "Password@540,350",
                "--then-tap",
                "540",
                "455",
                "--enter",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert proc.stderr is not None
        url_line = proc.stderr.readline()
        self.assertIn("http://127.0.0.1:", url_line)
        url = url_line.strip().split()[1]
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        # The form is loopback-only. A request to the URL works; the host is 127.0.0.1.
        host = urllib.parse.urlparse(url).hostname
        self.assertEqual(host, "127.0.0.1")
        page = urllib.request.urlopen(url, timeout=5)
        html = page.read().decode()
        self.assertNotIn(secret, html)
        self.assertIn('type="password"', html)
        body = urllib.parse.urlencode({"f0": secret}).encode()
        request = urllib.request.Request(url, data=body, method="POST")
        response = urllib.request.urlopen(request, timeout=5)
        reply = response.read().decode()
        self.assertNotIn(secret, reply)
        self.assertIn("Sent to the device", reply)
        stdout, stderr = proc.communicate(timeout=10)
        combined = url_line + stderr + stdout + reply
        self.assertNotIn(secret, combined)
        self.assertIn("Typed into the device.", stdout)
        self.assertFalse(canary.exists())
        recorded = log.read_text()
        self.assertNotIn("\n" + secret + "\n", recorded)
        self.assertIn("input text ", recorded)
        self.assertIn("%s", recorded)

    def test_refuses_a_command_line_secret_flag(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "type_secret.py"), "--password", "hunter2"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("hunter2", proc.stdout)


if __name__ == "__main__":
    unittest.main()
