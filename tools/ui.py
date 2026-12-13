#!/usr/bin/env python3
"""Read the guest UI and tap a control by its label.

`androidctl ui` prints a compact JSON list of nodes. `tap-text` taps one.
Controls that place an order, pay, purchase, or send a message are refused
unless --approved is passed, which the agent may do only after the human
has approved that exact action.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

APPROVAL = re.compile(
    r"("
    r"\bplace\s+order\b|"
    r"\bcomplete\s+order\b|"
    r"\bsubmit\s+order\b|"
    r"\bconfirm\s+order\b|"
    r"\bconfirm\s+purchase\b|"
    r"\bplace\s+pickup\b|"
    r"\bpay\s+now\b|"
    r"\bconfirm\s+payment\b|"
    r"\bbuy\s+now\b|"
    r"\bpurchase\b|"
    r"\bcheckout\b|"
    r"\bsend\s+message\b|"
    r"\bsend\s+now\b|"
    r"^send$|^pay$|^purchase$|^order$"
    r")",
    re.IGNORECASE,
)
BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def approval_required(label: str) -> bool:
    return bool(APPROVAL.search(label.strip()))


def nodes_from_xml(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    nodes: list[dict] = []
    for element in root.iter("node"):
        text = element.attrib.get("text") or ""
        desc = element.attrib.get("content-desc") or ""
        clickable = element.attrib.get("clickable") == "true"
        password = element.attrib.get("password") == "true"
        if not (text or desc or clickable or password):
            continue
        match = BOUNDS.search(element.attrib.get("bounds") or "")
        if match is None:
            continue
        x1, y1, x2, y2 = (int(match.group(i)) for i in range(1, 5))
        nodes.append(
            {
                "text": text,
                "desc": desc,
                "bounds": [x1, y1, x2, y2],
                "center": [(x1 + x2) // 2, (y1 + y2) // 2],
                "clickable": clickable,
                "password": password,
                "class": element.attrib.get("class") or "",
            }
        )
    return nodes


def find_nodes(nodes: list[dict], query: str) -> list[dict]:
    want = query.casefold()

    def label(node: dict) -> str:
        return node["text"] or node["desc"]

    exact = [node for node in nodes if label(node).casefold() == want]
    if exact:
        return exact
    return [node for node in nodes if want and want in label(node).casefold()]


def _adb(*args: str, check: bool = False) -> subprocess.CompletedProcess[bytes]:
    adb = os.environ.get("ANDROID_AGENT_ADB", "adb")
    serial = os.environ.get("ANDROID_AGENT_ADB_SERIAL", "")
    if not serial:
        raise SystemExit("ANDROID_AGENT_ADB_SERIAL is not set")
    return subprocess.run([adb, "-s", serial, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)


def dump_xml() -> str:
    serial = os.environ.get("ANDROID_AGENT_ADB_SERIAL", "")
    adb = os.environ.get("ANDROID_AGENT_ADB", "adb")
    subprocess.run([adb, "connect", serial], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    remote = "/data/local/tmp/uidump.xml"
    last = ""
    for _ in range(4):
        proc = _adb("shell", "uiautomator", "dump", remote)
        last = (proc.stdout + proc.stderr).decode("utf-8", "replace")
        cat = _adb("exec-out", "cat", remote)
        text = cat.stdout.decode("utf-8", "replace")
        _adb("shell", "rm", "-f", remote)
        if "<hierarchy" in text:
            return text
        time.sleep(1)
    raise SystemExit(f"uiautomator dump failed: {last.strip() or 'empty dump'}")


def dump_nodes() -> list[dict]:
    return nodes_from_xml(dump_xml())


def tap_center(node: dict) -> None:
    x, y = node["center"]
    _adb("shell", "input", "tap", str(x), str(y), check=True)


def cmd_dump(as_xml: bool) -> int:
    if as_xml:
        sys.stdout.write(dump_xml())
        return 0
    json.dump(dump_nodes(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def cmd_tap(query: str, approved: bool) -> int:
    if approval_required(query) and not approved:
        print(
            f'error: refusing to tap "{query}" without --approved. '
            "Orders, payments, purchases, and sending messages need the human's approval of this exact action.",
            file=sys.stderr,
        )
        return 3
    matches = find_nodes(dump_nodes(), query)
    if not matches:
        print(f"error: no control matches {query!r}", file=sys.stderr)
        return 1
    if len(matches) > 1:
        print(f"error: {len(matches)} controls match {query!r}:", file=sys.stderr)
        for node in matches:
            label = node["text"] or node["desc"]
            print(f"  {label} {node['bounds']}", file=sys.stderr)
        return 1
    node = matches[0]
    label = node["text"] or node["desc"]
    if approval_required(label) and not approved:
        print(
            f'error: refusing to tap "{label}" without --approved.',
            file=sys.stderr,
        )
        return 3
    tap_center(node)
    print(f"tapped {label} at {node['center'][0]},{node['center'][1]}")
    return 0


def cmd_wait(query: str, timeout: float) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if find_nodes(dump_nodes(), query):
                print(f"visible: {query}")
                return 0
        except SystemExit:
            pass
        time.sleep(2)
    print(f"error: {query!r} did not appear within {timeout:.0f}s", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read or tap the guest UI.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    dump = sub.add_parser("dump")
    dump.add_argument("--xml", action="store_true")
    tap = sub.add_parser("tap")
    tap.add_argument("text")
    tap.add_argument("--approved", action="store_true")
    wait = sub.add_parser("wait")
    wait.add_argument("text")
    wait.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args(argv)
    if args.cmd == "dump":
        return cmd_dump(args.xml)
    if args.cmd == "tap":
        return cmd_tap(args.text, args.approved)
    return cmd_wait(args.text, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
