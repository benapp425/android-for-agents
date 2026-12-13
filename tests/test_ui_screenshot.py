#!/usr/bin/env python3
"""UI parsing, the approval gate, and PPM to PNG."""

from __future__ import annotations

import socket
import sys
import threading
import unittest
import zlib
import struct
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from screenshot import ppm_to_png, qemu_monitor  # noqa: E402
from ui import approval_required, find_nodes, nodes_from_xml  # noqa: E402

SAMPLE = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node text="Search nearby" bounds="[100,200][900,280]" clickable="true" password="false" class="android.widget.TextView" />
  <node text="" content-desc="Password" bounds="[100,400][900,480]" clickable="true" password="true" class="android.widget.EditText" />
  <node text="Sign in" bounds="[400,600][680,680]" clickable="true" class="android.widget.Button" />
  <node text="Place order" bounds="[300,900][780,980]" clickable="true" class="android.widget.Button" />
</hierarchy>
"""


class UITests(unittest.TestCase):
    def test_nodes_and_centers(self) -> None:
        nodes = nodes_from_xml(SAMPLE)
        sign_in = find_nodes(nodes, "Sign in")
        self.assertEqual(len(sign_in), 1)
        self.assertEqual(sign_in[0]["center"], [540, 640])
        self.assertTrue(find_nodes(nodes, "Password")[0]["password"])

    def test_ambiguous_substring(self) -> None:
        nodes = nodes_from_xml(SAMPLE)
        self.assertEqual(len(find_nodes(nodes, "Sign")), 1)

    def test_approval_gate(self) -> None:
        self.assertFalse(approval_required("Sign in"))
        self.assertFalse(approval_required("Search nearby"))
        self.assertFalse(approval_required("Add to cart"))
        self.assertTrue(approval_required("Place order"))
        self.assertTrue(approval_required("Pay now"))
        self.assertTrue(approval_required("Checkout"))
        self.assertTrue(approval_required("Send"))
        self.assertTrue(approval_required("Buy now"))


class ScreenshotTests(unittest.TestCase):
    def test_ppm_png_roundtrip_pixels(self) -> None:
        width, height = 2, 2
        pixels = bytes(
            [
                255, 0, 0,
                0, 255, 0,
                0, 0, 255,
                255, 255, 255,
            ]
        )
        ppm = f"P6\n{width} {height}\n255\n".encode() + pixels
        png = ppm_to_png(ppm)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        # Pull the IDAT and undo the filter byte on each row.
        offset = 8
        raw = b""
        while offset < len(png):
            length = struct.unpack(">I", png[offset : offset + 4])[0]
            tag = png[offset + 4 : offset + 8]
            data = png[offset + 8 : offset + 8 + length]
            if tag == b"IDAT":
                raw += data
            offset += 12 + length
        decoded = zlib.decompress(raw)
        rows = []
        stride = 1 + width * 3
        for row in range(height):
            self.assertEqual(decoded[row * stride], 0)
            rows.append(decoded[row * stride + 1 : (row + 1) * stride])
        self.assertEqual(b"".join(rows), pixels)

    def test_qemu_monitor_client(self) -> None:
        ready = threading.Event()
        path_holder: dict[str, str] = {}

        def serve() -> None:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock_path = "/tmp/android-agent-monitor-test.sock"
            Path(sock_path).unlink(missing_ok=True)
            server.bind(sock_path)
            path_holder["path"] = sock_path
            server.listen(1)
            ready.set()
            conn, _ = server.accept()
            conn.sendall(b"QEMU monitor\n(qemu) ")
            data = b""
            while b"\n" not in data:
                data += conn.recv(1024)
            command = data.decode().strip()
            ppm = Path(command.split(" ", 1)[1])
            ppm.write_bytes(b"P6\n1 1\n255\n\xff\x00\x00")
            conn.sendall(b"(qemu) ")
            conn.close()
            server.close()

        thread = threading.Thread(target=serve)
        thread.start()
        ready.wait(2)
        qemu_monitor(path_holder["path"], "screendump /tmp/android-agent-monitor-test.ppm")
        thread.join(2)
        self.assertEqual(Path("/tmp/android-agent-monitor-test.ppm").read_bytes()[:2], b"P6")
        Path("/tmp/android-agent-monitor-test.ppm").unlink(missing_ok=True)
        Path(path_holder["path"]).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
