#!/usr/bin/env python3
"""Install an Android app by package name, or from a local APK / XAPK.

F-Droid is the default source: the package index JAR is signature-checked
against a pinned certificate, the APK's SHA-256 is checked against that
index, then apksigner checks the APK signature and prints its fingerprint.

Anything that is not on F-Droid is installed only from --file or --url.
Pass --expect-cert to refuse a file whose signer is not the one you pinned.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path


ROOT = Path(os.environ.get("ANDROID_AGENT_ROOT") or Path(__file__).resolve().parents[1])
MAX_APK_BYTES = 500 * 1024 * 1024
MAX_INDEX_BYTES = 80 * 1024 * 1024
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
CERT_RE = re.compile(r"Signer #\d+ certificate SHA-256 digest:\s*([0-9A-Fa-f:]+)")
DN_RE = re.compile(r"Signer #(\d+) certificate DN:\s*(.+)")
BADGING_RE = re.compile(r"package: name='([^']+)'")


class InstallError(Exception):
    pass


def load_share_env(name: str) -> dict[str, str]:
    path = ROOT / "share" / name
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, val = line.partition("=")
        if not sep:
            continue
        values[key.strip()] = val.strip().strip("'").strip('"')
    return values


def normalize_cert(value: str) -> str:
    return re.sub(r"[^0-9a-fA-F]", "", value).lower()


class _HTTPSOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        if urllib.parse.urlparse(newurl).scheme != "https":
            raise InstallError("refusing a redirect off https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, dest: Path, max_bytes: int) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise InstallError("only https URLs are allowed")
    opener = urllib.request.build_opener(_HTTPSOnly)
    request = urllib.request.Request(url, headers={"User-Agent": "android-for-agents"})
    digest = hashlib.sha256()
    total = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    try:
        with opener.open(request, timeout=120) as response:
            final = urllib.parse.urlparse(response.geturl())
            if final.scheme != "https":
                raise InstallError("download did not stay on https")
            with tmp.open("wb") as handle:
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise InstallError("download exceeds the size limit")
                    digest.update(chunk)
                    handle.write(chunk)
        tmp.replace(dest)
    except InstallError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        raise InstallError(f"download failed: {exc}") from exc
    return digest.hexdigest()


def _openssl_cert_sha256(rsa_bytes: bytes, sf_bytes: bytes) -> str:
    with tempfile.TemporaryDirectory(prefix="fdroid-index-") as tmp:
        tmp_path = Path(tmp)
        rsa = tmp_path / "sig.rsa"
        sf = tmp_path / "sig.sf"
        pem = tmp_path / "cert.pem"
        rsa.write_bytes(rsa_bytes)
        sf.write_bytes(sf_bytes)
        proc = subprocess.run(
            [
                "openssl",
                "cms",
                "-verify",
                "-inform",
                "DER",
                "-in",
                str(rsa),
                "-content",
                str(sf),
                "-noverify",
                "-certsout",
                str(pem),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
        )
        if proc.returncode != 0 or not pem.exists():
            raise InstallError("F-Droid index signature did not verify")
        der = subprocess.run(
            ["openssl", "x509", "-in", str(pem), "-outform", "DER"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if der.returncode != 0:
            raise InstallError("could not read the F-Droid index certificate")
        return hashlib.sha256(der.stdout).hexdigest()


def _manifest_digest(manifest: bytes, filename: str) -> bytes:
    text = manifest.replace(b"\r\n", b"\n").decode("utf-8", "replace")
    sections = text.split("\n\n")
    for section in sections:
        lines = [line for line in section.split("\n") if line]
        if not lines:
            continue
        if lines[0].strip() != f"Name: {filename}":
            continue
        for line in lines[1:]:
            if line.startswith("SHA1-Digest:"):
                return base64.b64decode(line.split(":", 1)[1].strip())
    raise InstallError(f"index manifest has no digest for {filename}")


def verify_index_jar(jar_path: Path, pinned_cert_sha256: str) -> bytes:
    """Return index-v1.json bytes after the signed digest chain checks out."""
    pinned = normalize_cert(pinned_cert_sha256)
    with zipfile.ZipFile(jar_path) as archive:
        names = archive.namelist()
        manifest = archive.read("META-INF/MANIFEST.MF")
        index = archive.read("index-v1.json")
        sf_name = next(name for name in names if name.startswith("META-INF/") and name.endswith(".SF"))
        rsa_name = next(
            name for name in names if name.startswith("META-INF/") and name.endswith((".RSA", ".EC", ".DSA"))
        )
        sf = archive.read(sf_name)
        rsa = archive.read(rsa_name)
    fingerprint = _openssl_cert_sha256(rsa, sf)
    if fingerprint != pinned:
        raise InstallError(
            "F-Droid index certificate does not match the pin "
            f"(got {fingerprint}, expected {pinned})"
        )
    sf_text = sf.replace(b"\r\n", b"\n").decode("utf-8", "replace")
    match = re.search(r"^SHA1-Digest-Manifest:\s*(\S+)", sf_text, re.MULTILINE)
    if match is None:
        raise InstallError("F-Droid index signature file has no manifest digest")
    if hashlib.sha1(manifest).digest() != base64.b64decode(match.group(1)):
        raise InstallError("F-Droid index manifest does not match its signature")
    if hashlib.sha1(index).digest() != _manifest_digest(manifest, "index-v1.json"):
        raise InstallError("F-Droid index-v1.json does not match the signed manifest")
    return index


def select_release(entries: list[dict], suggested: int | None) -> dict:
    if not entries:
        raise InstallError("package has no downloadable versions")
    if suggested is not None:
        pool = [entry for entry in entries if int(entry.get("versionCode", -1)) == int(suggested)]
    else:
        pool = []
    if not pool:
        newest = max(int(entry.get("versionCode", 0)) for entry in entries)
        pool = [entry for entry in entries if int(entry.get("versionCode", -1)) == newest]

    def score(entry: dict) -> tuple[int, int]:
        native = entry.get("nativecode") or []
        if "x86_64" in native:
            abi = 3
        elif not native:
            abi = 2
        elif "x86" in native:
            abi = 1
        else:
            abi = 0
        return (abi, int(entry.get("size") or 0))

    return max(pool, key=score)


def fetch_suggested_version(package: str) -> int | None:
    url = f"https://f-droid.org/api/v1/packages/{package}"
    try:
        raw = urllib.request.urlopen(url, timeout=30).read()
    except Exception:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    code = data.get("suggestedVersionCode")
    return int(code) if code is not None else None


def cached_index(env: dict[str, str]) -> dict:
    home = Path(os.environ.get("ANDROID_AGENT_HOME", str(Path.home() / ".local/share/android-for-agents")))
    cache = home / "cache" / "index-v1.jar"
    cache.parent.mkdir(parents=True, exist_ok=True)
    fresh = cache.exists() and (cache.stat().st_size < MAX_INDEX_BYTES)
    # Refresh a cache older than a day so suggested versions can move.
    if fresh:
        age = cache.stat().st_mtime
        import time

        fresh = (time.time() - age) < 24 * 60 * 60
    if not fresh:
        print("Downloading the F-Droid index.", file=sys.stderr)
        download(env["FDROID_INDEX_URL"], cache, MAX_INDEX_BYTES)
    print("Checking the F-Droid index signature.", file=sys.stderr)
    try:
        payload = verify_index_jar(cache, env["FDROID_INDEX_CERT_SHA256"])
    except InstallError:
        cache.unlink(missing_ok=True)
        raise
    return json.loads(payload)


def resolve_fdroid(package: str) -> tuple[str, str, str, bool]:
    """Return (url, sha256, version_name, arm_only)."""
    env = load_share_env("fdroid.env")
    index = cached_index(env)
    entries = (index.get("packages") or {}).get(package)
    if not entries:
        raise InstallError(
            f"{package} is not in the F-Droid index. "
            "For any other app, pass --file or --url, and pin the signer with --expect-cert."
        )
    chosen = select_release(entries, fetch_suggested_version(package))
    apk_name = str(chosen.get("apkName") or "").lstrip("/")
    file_hash = str(chosen.get("hash") or "").lower()
    hash_type = str(chosen.get("hashType") or "sha256").lower()
    if not apk_name or "/" in apk_name or hash_type != "sha256" or len(file_hash) != 64:
        raise InstallError("F-Droid index entry is missing a usable APK name or SHA-256")
    native = chosen.get("nativecode") or []
    arm_only = bool(native) and "x86_64" not in native and "x86" not in native
    base = env.get("FDROID_APK_BASE", "https://f-droid.org/repo/")
    return base + apk_name, file_hash, str(chosen.get("versionName") or chosen.get("versionCode")), arm_only


def apk_signer_certs(apk: Path) -> list[tuple[str, str]]:
    proc = subprocess.run(
        ["apksigner", "verify", "--print-certs", str(apk)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        text=True,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        tail = detail[-1] if detail else "apksigner failed"
        raise InstallError(f"apksigner rejected {apk.name}: {tail}")
    text = proc.stdout
    fingerprints = [normalize_cert(item) for item in CERT_RE.findall(text)]
    dns = {int(num): dn.strip() for num, dn in DN_RE.findall(text)}
    if not fingerprints:
        raise InstallError(f"apksigner printed no SHA-256 certificate for {apk.name}")
    return [(fingerprints[i], dns.get(i + 1, "")) for i in range(len(fingerprints))]


def package_name_of(apk: Path) -> str:
    proc = subprocess.run(
        ["aapt", "dump", "badging", str(apk)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        text=True,
    )
    if proc.returncode != 0:
        raise InstallError(f"aapt could not read {apk.name}")
    match = BADGING_RE.search(proc.stdout)
    if match is None:
        raise InstallError(f"aapt did not report a package name for {apk.name}")
    return match.group(1)


def safe_apk_paths(root: Path) -> list[Path]:
    manifest = root / "manifest.json"
    paths: list[Path] = []
    if manifest.is_file():
        data = json.loads(manifest.read_text())
        for split in data.get("split_apks") or []:
            name = split.get("file")
            if not isinstance(name, str) or not name:
                continue
            path = (root / name).resolve()
            if not path.is_file() or not path.is_relative_to(root.resolve()):
                raise InstallError("archive contains an unsafe split path")
            paths.append(path)
    if paths:
        return paths
    found = [path.resolve() for path in root.rglob("*.apk") if path.is_file()]
    for path in found:
        if not path.is_relative_to(root.resolve()):
            raise InstallError("archive contains an unsafe path")
    base = [path for path in found if not path.name.startswith(("config.", "split_config."))]
    rest = [path for path in found if path not in base]
    return base + rest


def extract_bundle(archive: Path, dest: Path) -> list[Path]:
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = info.filename
            if name.startswith("/") or "\\" in name or "\x00" in name:
                raise InstallError(f"refusing unsafe path in archive: {name}")
            parts = Path(name).parts
            if ".." in parts:
                raise InstallError(f"refusing unsafe path in archive: {name}")
        bundle.extractall(dest)
    apks = safe_apk_paths(dest)
    if not apks:
        raise InstallError("archive does not contain an APK")
    return apks


def collect_apks(path: Path, work: Path) -> list[Path]:
    suffix = path.suffix.lower()
    if suffix == ".apk":
        return [path]
    if suffix in {".xapk", ".apks", ".apkm", ".zip"}:
        return extract_bundle(path, work)
    raise InstallError("expected an .apk, .xapk, .apkm, or .apks file")


def report_and_check(apks: list[Path], package: str, expect_cert: str | None) -> list[str]:
    fingerprints: list[str] | None = None
    for apk in apks:
        certs = apk_signer_certs(apk)
        got = [item[0] for item in certs]
        if fingerprints is None:
            fingerprints = got
            for digest, dn in certs:
                print(f"signer-sha256: {digest}")
                if dn:
                    print(f"signer-dn: {dn}")
        elif got != fingerprints:
            raise InstallError("splits are not signed by the same certificate")
    assert fingerprints is not None
    name = package_name_of(apks[0])
    if name != package:
        raise InstallError(f"package name is {name}, not {package}")
    print(f"package: {name}")
    if expect_cert:
        wanted = normalize_cert(expect_cert)
        if wanted not in fingerprints:
            raise InstallError(f"signer {fingerprints[0]} does not match --expect-cert")
        print("expect-cert: match")
    return fingerprints


def adb_install(apks: list[Path]) -> None:
    serial = os.environ.get("ANDROID_AGENT_ADB_SERIAL", "")
    adb = os.environ.get("ANDROID_AGENT_ADB", "adb")
    if not serial:
        raise InstallError("ANDROID_AGENT_ADB_SERIAL is not set")
    subprocess.run([adb, "connect", serial], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if len(apks) == 1:
        cmd = [adb, "-s", serial, "install", "-r", str(apks[0])]
    else:
        cmd = [adb, "-s", serial, "install-multiple", "-r", *[str(apk) for apk in apks]]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    output = proc.stdout or ""
    if proc.returncode != 0 or "Success" not in output:
        tail = output.strip().splitlines()
        detail = tail[-1] if tail else "adb install failed"
        raise InstallError(detail)
    print("installed")


def push_obbs(root: Path, package: str) -> None:
    obb = root / "Android" / "obb" / package
    if not obb.is_dir():
        return
    serial = os.environ.get("ANDROID_AGENT_ADB_SERIAL", "")
    adb = os.environ.get("ANDROID_AGENT_ADB", "adb")
    remote = f"/sdcard/Android/obb/{package}"
    subprocess.run([adb, "-s", serial, "shell", "mkdir", "-p", remote], check=False)
    for item in obb.iterdir():
        if item.is_file():
            subprocess.run([adb, "-s", serial, "push", str(item), f"{remote}/"], check=True)


def acquire(args: argparse.Namespace, work: Path) -> tuple[Path, str]:
    if args.file and args.url:
        raise InstallError("pass only one of --file and --url")
    if args.file:
        path = Path(args.file).resolve()
        if not path.is_file():
            raise InstallError(f"file not found: {path}")
        return path, "file"
    if args.url:
        name = Path(urllib.parse.urlparse(args.url).path).name or "app.apk"
        if not re.fullmatch(r"[A-Za-z0-9._+-]+", name):
            name = "app.apk"
        dest = work / name
        print(f"Downloading {args.url}", file=sys.stderr)
        download(args.url, dest, MAX_APK_BYTES)
        return dest, "url"
    url, file_hash, version, arm_only = resolve_fdroid(args.package)
    home = Path(os.environ.get("ANDROID_AGENT_HOME", str(Path.home() / ".local/share/android-for-agents")))
    dest = home / "cache" / "apk" / args.package / Path(urllib.parse.urlparse(url).path).name
    if not (dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == file_hash):
        print(f"Downloading {url}", file=sys.stderr)
        got = download(url, dest, MAX_APK_BYTES)
        if got != file_hash:
            dest.unlink(missing_ok=True)
            raise InstallError("APK SHA-256 does not match the F-Droid index")
    else:
        print("Using the cached APK; its SHA-256 matches the F-Droid index.", file=sys.stderr)
    print(f"source: f-droid {version}")
    print(f"sha256: {file_hash}")
    if arm_only:
        print(
            "note: this APK has no x86_64 code. BlissOS can still run it through its ARM translation layer.",
            file=sys.stderr,
        )
    return dest, "fdroid"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install an Android app onto the guest.")
    parser.add_argument("package")
    parser.add_argument("--file")
    parser.add_argument("--url")
    parser.add_argument("--expect-cert", help="required signer SHA-256; refuse the install on mismatch")
    parser.add_argument("--verify-only", action="store_true", help="download and print the signer, do not install")
    args = parser.parse_args(argv)
    if not PACKAGE_RE.fullmatch(args.package):
        print("error: bad package name", file=sys.stderr)
        return 2
    work_parent = Path(os.environ.get("ANDROID_AGENT_HOME", tempfile.gettempdir()))
    try:
        with tempfile.TemporaryDirectory(prefix="apk-", dir=str(work_parent)) as tmp:
            work = Path(tmp)
            path, source = acquire(args, work)
            apks = collect_apks(path, work / "unpack")
            if source != "fdroid" and not args.expect_cert and not args.verify_only:
                print(
                    "warning: no --expect-cert pin. Confirm the signer printed below is the publisher's, "
                    "then re-run with --expect-cert to lock it in.",
                    file=sys.stderr,
                )
            report_and_check(apks, args.package, args.expect_cert)
            if args.verify_only:
                print("verified")
                return 0
            adb_install(apks)
            if source != "fdroid":
                push_obbs(work / "unpack", args.package)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError:
        print("error: a required tool failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
