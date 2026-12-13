---
name: android-for-agents
description: >
  Drive phone-only Android apps on a Linux machine over adb. Use when setting
  up or operating a local BlissOS guest under QEMU (KVM if /dev/kvm exists,
  otherwise software emulation), installing an app, reading the screen,
  tapping or typing, or handing a password to the human without seeing it.
---

# android-for-agents

A local Android guest any agent can drive with `./androidctl`. The default guest is BlissOS 15.9.2 Go+GApps (Android 12L, API 32, x86_64) under QEMU. It does not depend on KVM or binder. Details and the host setup are in [README.md](README.md). The same rules are in [AGENTS.md](AGENTS.md).

## Safety

- Do not place an order, pay, purchase, check out, or send a message unless the human has approved that exact action (what, and the amount if money moves).
- `androidctl tap-text` blocks those labels until `--approved`. Do not route around it with `androidctl tap X Y`.
- Never take the human's password. Do not ask them to paste it. Do not pass it to `androidctl text` or to adb yourself. Use `androidctl type-secret`.
- While that command is waiting, do not scrape `ps`, logcat, or screenshots for the secret.
- Do not commit ISOs, disk images, APKs, or screenshots of a logged-in session.

## Loop

The screen is 1080x1920, origin top-left.

1. `./androidctl screenshot` — PNG path on stdout. Read the image.
2. `./androidctl ui` — JSON nodes with `text`, `center`, `bounds`, `password`.
3. `./androidctl tap-text "Sign in"` or `./androidctl tap X Y` from `center`.
4. Ordinary text: `./androidctl text 'query'`. A secret: `./androidctl type-secret --secret-field 'Password@X,Y'`.
5. Screenshot again before the next action.

`./androidctl launch PACKAGE`, `./androidctl key BACK`, `./androidctl swipe X1 Y1 X2 Y2 MS`, `./androidctl wait-text "Sign in"`.

Password fields are `"password": true`. For a headless machine, `type-secret --web` prints a `http://127.0.0.1` URL. Tell the human to open it. Do not POST to it.

## Guest

```bash
./androidctl doctor
./androidctl setup
./androidctl start
./androidctl wait
./androidctl install org.fdroid.fdroid
```

Without KVM, first boot is about 15 minutes and each tap takes a few seconds. Wait for the screenshot to change instead of tapping twice. If System UI says it isn't responding, tap Wait. The Play Services updater crash is harmless. Set the timezone with `./androidctl timezone Area/City` and reboot, or the guest stays on UTC.

Apps that are not on F-Droid need a file or https URL from the human and `--expect-cert` once they have confirmed the signer. `--verify-only` prints the fingerprint and does not install.

The guest is not Play-certified. Play Integrity or an emulator check can refuse the app later. Respect each app's terms of service.
