# android-for-agents

Run phone-only Android apps on a Linux machine, and drive them over `adb`, whether the operator is a person or any AI agent (Claude Code, Codex, Cursor, Gemini CLI, Grok, or anything else that can run a shell). The guest is a normal Android system. Nothing in this repo is tied to one agent or one app.

The default guest is **BlissOS 15.9.2 Go + GApps** (Android 12L, API 32, x86_64). That build is new enough for apps that set `minSdk` 29 or higher, and it includes BlissOS's ARM native bridge, so an app that ships only `arm64-v8a` code can still run. Android-x86 9 (API 28) is too old for a lot of current apps.

## Requirements

- Linux on x86_64
- `qemu-system-x86_64`, `adb`, `apksigner`, `aapt`, `bsdtar` (from `libarchive-tools`), `curl`, `openssl`, `e2fsprogs`, `python3`, `unzip`
- About 8 GB of RAM free for the guest, and about 8 GB of disk for the ISO plus the sparse disk
- Optional: `python3-tk` for the desktop password window. Without it, use the localhost web form

Install the packages on Debian or Ubuntu with:

```bash
sudo apt-get install qemu-system-x86 adb apksigner aapt libarchive-tools curl openssl e2fsprogs python3 python3-tk unzip
```

Or let setup do it: `./androidctl setup --install-deps`.

KVM (`/dev/kvm`) is used when it works. Binder (`/dev/binder`) is **not** required. Many cloud and nested VMs have neither: VT-x is masked, and the kernel is built without `CONFIG_ANDROID_BINDER_IPC`. On those machines the Android SDK emulator, redroid, and Waydroid cannot run. QEMU with software emulation still can, and that is the path this toolkit always keeps working.

## Quickstart

```bash
git clone https://github.com/benapp425/android-for-agents.git
cd android-for-agents
./androidctl setup          # download the ISO, check its SHA-256, build a disk
./androidctl start
./androidctl wait           # first boot is the slow one
./androidctl install org.fdroid.fdroid
./androidctl launch org.fdroid.fdroid
./androidctl screenshot
./androidctl ui
```

`screenshot` prints the PNG path. `ui` prints the controls on screen as JSON. `./androidctl doctor` reports whether KVM and binder exist.

Passwords are typed by the human, not the agent:

```bash
./androidctl type-secret --web --secret-field 'Password@540,800' --then-tap 540 960
```

There is no flag that accepts the secret on the command line. See [Credential handoff](#credential-handoff).

Images, disks, and APKs go to `~/.local/share/android-for-agents` (override with `ANDROID_AGENT_HOME`). They are not stored in the git checkout.

## What setup actually does

`androidctl setup` downloads one pinned ISO and refuses to continue if the SHA-256 is not:

`6729831a7b6351be3b17e65bdb0d434a1fbda0a28df2d70d243ad7ca2324bc8a`

That digest is the copy published by the BlissOS project next to `Bliss-Go-v15.9.2-x86_64-OFFICIAL-gapps-20241012.iso`. The pin lives in `share/blissos.env`. A mirror that swaps the ISO and the `.sha256` file together still fails.

The disk is a sparse ext4 image (24 GB by default, almost empty until data is written) with this layout:

```
/bliss/kernel
/bliss/initrd.img
/bliss/system.sfs
/bliss/data/          empty directory, bind-mounted as Android /data
```

QEMU direct-boots `kernel` and `initrd.img` from the host. The guest initramfs scans block devices for `$SRC/system.sfs` with `SRC=/bliss`, then uses `/bliss/data` for persistent app data. That is the manual install BlissOS documents for ext4, read off this ISO's initramfs. The graphical installer is not used, so the whole thing is scriptable and does not need a display during setup.

Some kernels, including many cloud kernels, are built without `CONFIG_ISO9660_FS`, so the ISO cannot be mounted. Setup extracts it with `bsdtar` instead.

The known-good boot line, plus `SETUPWIZARD=0` so a GApps first-boot wizard does not block an agent, is:

```
root=/dev/ram0 SRC=/bliss androidboot.selinux=permissive HWACCEL=0 console=ttyS0 video=1080x1920 SETUPWIZARD=0
```

`androidboot.selinux=permissive` is required for this kind of direct boot. `HWACCEL=0` skips GPU acceleration, because this setup has no virgl and a headless virtio display. The screen is a 1080x1920 portrait phone. VNC and adb listen on `127.0.0.1` only (display `:5` is port 5905, adb is port 5555).

## Performance

| | KVM (`/dev/kvm` works) | No KVM (TCG software emulation) |
| --- | --- | --- |
| CPU | Hardware virtualization, `-cpu host` | QEMU TCG, multi-threaded, `-cpu max` |
| First boot | Much faster than TCG. Not timed here: the machine this repo was built on had no `/dev/kvm`. | About 15 minutes on the reference host, until the home screen. |
| Taps | Should feel like a slow phone. The display is still software-rendered. | A few seconds per tap. |
| Host cost | A few cores and about 6 GB for the guest. | The reference host sat at about 4–6 cores and about 7 GB RSS. |

The 24 GB disk is sparse. After a first boot it occupies a few gigabytes of real disk (about 3 GB on the reference host), not 24.

`androidctl wait` allows 40 minutes without KVM and 10 minutes with KVM. Override with `--timeout`.

## Installing an app

By package name, from F-Droid:

```bash
./androidctl install org.fdroid.fdroid
./androidctl install org.fdroid.fdroid --verify-only   # download and print the signer, do not install
```

The F-Droid index JAR is checked against the pinned certificate in `share/fdroid.env` (the historical F-Droid signing key; the JAR signature is SHA1withRSA, which current `jarsigner` refuses, so OpenSSL checks it). The APK's SHA-256 must match the index. `apksigner` then checks the APK signature and the tool prints the signer SHA-256 and certificate subject.

For an app that is not on F-Droid, pass a file or an https URL. Split APKs, XAPK, APKM, and `.apks` bundles are unpacked and installed with `adb install-multiple`. Every split must share one signer. Pin that signer once you have confirmed it:

```bash
./androidctl install com.example.app --file ./app.xapk --expect-cert a2e16adb8a74ed8a334f027e0f70b2378446afefa7e371b61c6e528233f98e56
```

`--expect-cert` is compared before anything is installed. A mismatch stops the install. `--url` accepts only `https`, including redirects.

## Credential handoff

The agent must not see the password. `androidctl type-secret` is the only way to type one.

- The human types into a small always-on-top window, or into a page bound to `127.0.0.1` with an unguessable path. There is no terminal prompt, because the agent shares that terminal.
- The secret is not a command-line argument, not an environment variable, and not read from stdin.
- The program does not print it, log it, or write it to disk. The web server does not log requests.
- It is sent to `adb shell` on stdin, then to `adb shell input text`, with spaces and `%` encoded the way Android's `input` command requires, and with the guest shell quoting in place so quotes and `$()` stay text.
- For a short moment the guest `input` process has the text in its arguments. The agent must not scrape `ps` or logcat while the human is submitting the form.

On a machine without a desktop, use `--web` and open the printed `http://127.0.0.1:...` URL. Over SSH, forward that port. The field is masked. Focus the password box first, or pass coordinates from `androidctl ui` (`--secret-field 'Password@X,Y'`). On software emulation, leave the default tap delay (3 seconds) so the tap lands before the text.

`androidctl text` is for words the agent already knows, such as a search query. Do not use it for a password.

## Driving the screen

```bash
./androidctl screenshot                 # PNG path on stdout
./androidctl ui                         # JSON nodes: text, bounds, center, password
./androidctl ui --xml                   # raw uiautomator dump
./androidctl tap 540 960
./androidctl tap-text "Sign in"
./androidctl swipe 540 1400 540 600 400
./androidctl key BACK                   # also HOME, ENTER, ...
./androidctl launch org.fdroid.fdroid
./androidctl wait-text "Sign in" --timeout 60
```

`tap-text` refuses labels that place an order, pay, check out, purchase, or send a message, unless you pass `--approved`. Pass `--approved` only after the human has agreed to that exact action. Coordinate taps are not labeled, so the agent has to apply the same rule itself. The full rules are in [AGENTS.md](AGENTS.md).

`screenshot` uses `adb exec-out screencap` when adb is up, and the QEMU monitor otherwise.

## Other backends

`androidctl doctor` says if binder exists.

- **QEMU + BlissOS** is the default, with KVM when `/dev/kvm` opens and TCG otherwise. This is the universal path, and it is the one with ARM translation.
- **redroid** (`--backend redroid`) needs Docker and binder. It is faster than TCG. The stock image does not include BlissOS's ARM bridge, so an arm64-only app may not run. The container is privileged because redroid needs the binder devices. This path was not run here.
- **Waydroid** (`--backend waydroid`) needs the `waydroid` package and binder. Same ARM caveat. This path was not run here.

Setup does not switch to redroid or Waydroid on its own.

## Caveats

- **Play Integrity and emulator checks.** The guest is not a Play-certified device. An app can refuse to run, refuse to sign in, or refuse to check out, with or without an error that mentions an emulator. Getting as far as a login screen does not mean a later screen will work.
- **Terms of service.** Using an app's Android client, on an emulator or not, can be outside that app's terms. That is the operator's responsibility. This repo does not grant permission to ignore a publisher's rules.
- **GApps are best-effort.** Google Play Services may be unhappy. The Play Services updater crash described below is one example. Do not treat the guest as a phone Google will attest.
- **Safety.** Do not place orders, make payments or purchases, or send messages unless the human has approved that exact action. Do not handle their password. Agents: [AGENTS.md](AGENTS.md) and [SKILL.md](SKILL.md).

## Why the images and APKs are not in the repo

The pinned BlissOS build includes Google apps and services. Google's terms do not allow this project to redistribute those components. Third-party APKs and split archives are copyrighted by their publishers. A disk image also ends up holding private app data and logins. The git repo keeps scripts, the pinned checksums, and docs. `setup` and `install` download what they need at runtime and check it before use. `.gitignore` rejects ISOs, disk images, and APKs so a local experiment is hard to commit by mistake.

## Troubleshooting

**"System UI isn't responding."** On software emulation the system server falls behind. Tap **Wait**. Do not tap Close App. That kills System UI. On a first boot this dialog often sits on the lock screen next to "Finishing system update...". adb usually works before that banner finishes. Tap Wait and keep going.

**Google Play Services updater crashes.** The crash comes from a missing UpdateEngine. It is a background failure and does not stop the rest of the system. Ignore it.

**Clock and timezone.** The guest clock tracks the host (`-rtc clock=host`) but the timezone stays UTC until you set it. "Open now" and certificates can look wrong until you do:

```bash
./androidctl timezone America/Chicago
./androidctl stop && ./androidctl start
```

**RAM and CPU.** Plan on the guest using the 6 GB it is given, and QEMU's RSS sitting a bit above that. Without KVM it will also take several cores. `doctor` prints `MemAvailable`. On a memory-ballooned VM that number can look lower than the memory the guest will actually get. If the host starts killing processes, lower `ANDROID_AGENT_MEMORY_MB` in the data directory's `config.env`. GApps below about 4 GB gets tight.

**adb never connects.** `androidctl wait` retries `adb connect`. If the guest is up and port 5555 stays closed, `androidctl enable-adb` sends `setprop service.adb.tcp.port 5555` and restarts `adbd` on the serial socket. That only works when the guest is sitting at a shell there. `androidctl log` shows QEMU's own log.

**Boot sits on "Detecting Android-x86..."** The initramfs did not find `/bliss/system.sfs`. Rebuild with `./androidctl setup --force`. The initramfs also warns if the guest CPU has no SSE4.2. This toolkit boots with `-cpu max` (TCG) or `-cpu host` (KVM) so the host's SSE4.2 is visible.

**Disk will not mount after a hard stop.** `androidctl stop --force` is like pulling power. `androidctl stop` tries `reboot -p` first. If the next boot fails, run `./androidctl fsck` while the guest is stopped.

**An arm64-only app crashes in a native library.** This BlissOS build's ARM bridge is what made that class of app run. A redroid or Waydroid image will not do the same job. If it still crashes on BlissOS, the app may be detecting the environment (see caveats) or shipping code the bridge does not cover.

**ISO mount fails with `unknown filesystem type 'iso9660'`.** Expected on kernels without that filesystem. Setup does not mount the ISO.

## Layout

| Path | Role |
| --- | --- |
| `androidctl` | The command |
| `lib/` | Setup, QEMU, adb, optional backends |
| `tools/` | Text escaping, the secret handoff, install, screenshots, UI |
| `share/blissos.env` | Pinned ISO URL and SHA-256 |
| `share/fdroid.env` | Pinned F-Droid index certificate |
| [AGENTS.md](AGENTS.md) | Rules and the driving loop for any agent |
| [SKILL.md](SKILL.md) | Same material as a skill (`name`, `description`) |
| [CLAUDE.md](CLAUDE.md), [GEMINI.md](GEMINI.md) | Pointers at `AGENTS.md` |

## License

MIT. See [LICENSE](LICENSE). The BlissOS ISO and any APKs you install stay under their own licenses and are not part of this tree.
