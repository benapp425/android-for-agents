#!/usr/bin/env python3
"""Install-path checks that do not need a device: parsing, zip slip, index pin."""

from __future__ import annotations

import hashlib
import io
import json
import os
import unittest
import zipfile
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from install_app import (  # noqa: E402
    InstallError,
    extract_bundle,
    normalize_cert,
    select_release,
    verify_index_jar,
)


class InstallTests(unittest.TestCase):
    def test_normalize_cert(self) -> None:
        self.assertEqual(
            normalize_cert("43:23:8D:51"),
            "43238d51",
        )

    def test_selects_x86_64_build(self) -> None:
        entries = [
            {"versionCode": 2, "nativecode": ["arm64-v8a"], "size": 50, "apkName": "arm.apk", "hash": "a" * 64, "hashType": "sha256"},
            {"versionCode": 2, "nativecode": ["x86_64"], "size": 40, "apkName": "x64.apk", "hash": "b" * 64, "hashType": "sha256"},
            {"versionCode": 1, "nativecode": ["x86_64"], "size": 10, "apkName": "old.apk", "hash": "c" * 64, "hashType": "sha256"},
        ]
        chosen = select_release(entries, suggested=2)
        self.assertEqual(chosen["apkName"], "x64.apk")

    def test_zip_slip_is_refused(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../evil.apk", b"nope")
        path = Path("/tmp/android-agent-slip.zip")
        path.write_bytes(buffer.getvalue())
        dest = Path("/tmp/android-agent-slip-out")
        dest.mkdir(exist_ok=True)
        with self.assertRaises(InstallError):
            extract_bundle(path, dest)
        self.assertFalse((dest.parent / "evil.apk").exists())

    def test_real_fdroid_index_when_present(self) -> None:
        jar = Path(os.environ.get("FDROID_TEST_JAR", "/tmp/fdroid-index/index-v1.jar"))
        if not jar.is_file():
            self.skipTest("F-Droid index jar not downloaded")
        pinned = "43238d512c1e5eb2d6569f4a3afbf5523418b82e0a3ed1552770abb9a9c9ccab"
        payload = verify_index_jar(jar, pinned)
        data = json.loads(payload)
        self.assertIn("org.fdroid.fdroid", data["packages"])
        # A flipped payload must fail the digest check. Rebuild a jar with the
        # same signature bytes and a different index body.
        import zipfile
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            tampered = Path(tmp) / "bad.jar"
            with zipfile.ZipFile(jar) as src, zipfile.ZipFile(tampered, "w") as dst:
                for info in src.infolist():
                    blob = src.read(info.filename)
                    if info.filename == "index-v1.json":
                        blob = blob[:-1] + (b" " if blob[-1:] != b" " else b"x")
                    dst.writestr(info.filename, blob)
            with self.assertRaises(InstallError):
                verify_index_jar(tampered, pinned)


if __name__ == "__main__":
    unittest.main()
