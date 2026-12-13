# Agents

This repository is a local Android guest (BlissOS under QEMU by default) that any agent can drive over `adb`. Read this file before touching the guest. [SKILL.md](SKILL.md) is the same operating guide in skill form. Humans start at [README.md](README.md).

The command is `./androidctl` from the repo root. State lives in `~/.local/share/android-for-agents`, not in the git tree.

## Safety

These are hard rules.

- Do not place an order, pay, purchase, check out, or send a message unless the human has approved **that exact action** in the conversation: what will be bought or sent, and the amount if money is involved. "Get me lunch" is not approval to tap Place order.
- `androidctl tap-text` refuses those labels unless you pass `--approved`. Pass `--approved` only after that explicit approval. `androidctl tap X Y` cannot see the label. Do not use a coordinate tap to get around the refusal.
- Do not handle the human's password, one-time code, or payment number. Do not ask them to paste it into chat. Do not pass it to `androidctl text`, `adb shell input text`, or any command line. Use `androidctl type-secret` and let them type it into the local window or the localhost page.
- While `type-secret` is waiting, do not run `ps`, `logcat`, or a screenshot in the hope of reading the secret. The field is masked and the tool does not print the text, but the guest `input` process briefly has it in its arguments.
- Do not commit an ISO, disk image, APK, XAPK, screenshot of a logged-in app, or anything under the data directory. Those files are someone else's copyright or the human's private data. `.gitignore` lists the usual extensions. Do not force-add them.

## The loop

1. `./androidctl screenshot` and read the PNG. The path is printed on stdout.
2. `./androidctl ui` and read the JSON. Each node has `text`, `desc`, `bounds`, `center`, `clickable`, `password`, and `class`. `--xml` is the raw `uiautomator` dump if you need it.
3. Tap with `./androidctl tap-text "Sign in"` when the label is unique, or `./androidctl tap X Y` using `center`.
4. Type ordinary text with `./androidctl text 'query'`. Type a secret with `./androidctl type-secret`.
5. Screenshot again and confirm the screen changed before the next tap.

`./androidctl wait-text "Sign in" --timeout 60` polls the UI dump. `./androidctl launch PACKAGE` starts an installed app. `./androidctl key BACK`, `HOME`, and `ENTER` are the navigation keys. `./androidctl swipe X1 Y1 X2 Y2 MS` scrolls. The screen is 1080x1920, portrait, origin top-left.

Password fields have `"password": true` in the JSON. Focus one by tapping its center, then:

```bash
./androidctl type-secret --secret-field 'Password@540,800' --then-tap 540 960
```

Add `--web` when there is no display. The tool prints a `http://127.0.0.1:...` URL for the human. You will see the URL. You will not see the secret. Tell the human to open it. Do not fetch that URL yourself and do not invent a value to POST.

## Bring the guest up

```bash
./androidctl doctor
./androidctl setup          # once
./androidctl start
./androidctl wait
./androidctl status
```

`wait` blocks until `sys.boot_completed` is 1. Without KVM that can take about 15 minutes the first time. Later boots are shorter but still slow. If `start` says it is already running, do not start a second one.

Install from F-Droid by package name. For any other app, only install a file or URL the human gave you, and pin the signer they confirmed:

```bash
./androidctl install org.fdroid.fdroid
./androidctl install com.example.app --file ./app.xapk --expect-cert <sha256 printed by a previous --verify-only>
```

`--verify-only` prints the signer and does not install. Show that fingerprint to the human before the first real install of an app that is not on F-Droid.

## Software emulation

When `doctor` says `accel: tcg`:

- Wait longer than your instinct. A tap can take a few seconds to show up. Screenshot after, instead of tapping again.
- `type-secret` waits 3 seconds after a coordinate tap on TCG. Do not set `--tap-delay 0` unless you have already focused the field and confirmed it with a screenshot.
- `uiautomator dump` sometimes fails with "could not get idle state". Run `ui` again.
- A dialog that says **System UI isn't responding** means the guest is overloaded. Tap **Wait**. Do not tap Close App.
- A Play Services updater crash in the background is a missing UpdateEngine. Leave it.
- The guest timezone is UTC until `./androidctl timezone Area/City` and a reboot. Hours and "open now" are wrong until then.
- QEMU will use several cores and about 7 GB. Do not start a second guest.

## Stop

`./androidctl stop` asks Android to power off. `--force` is a hard power cut. If the next boot cannot mount data, `./androidctl fsck` while it is stopped.

## What this guest is not

It is not Play-certified. Apps that call Play Integrity, or that simply refuse emulators, may stop working at sign-in or at checkout even if they opened. Respect each app's terms of service. Do not look for a way around a check.
