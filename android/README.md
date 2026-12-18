# YTDub Studio — Android client

A thin WebView shell that renders the full YTDub Studio web app on Android.
The Python pipeline (download → transcribe → translate → dub → captions) runs
on your computer; the phone connects to the running backend over HTTP and gets
the complete UI — custom player, offline library, model manager, settings.

## How to use

1. Start the backend on your computer (`./start.sh`).
2. Install `build/ytdub-studio.apk` on the phone (`adb install` or copy over).
3. On the **Android emulator** the default address `http://10.0.2.2:8765/`
   already reaches the host machine.
   On a **physical phone**, tap **Server** in the top bar and enter your
   computer's LAN address, e.g. `http://192.168.1.20:8765/` (same Wi-Fi).
4. If the backend is unreachable, the app opens the address dialog
   automatically — no dead ends.

Features of the shell: back-button walks page history, horizontal/vertical
scroll + pinch zoom, load-progress bar, `FLAG_KEEP_SCREEN_ON` for video,
no-gesture media playback (dubbed audio can start with the video), downloads
(exported SRT/VTT/media) saved into `Downloads` (MediaStore on Android 10+,
storage permission requested only on Android 7–9), cleartext HTTP allowed so
it can talk to the local backend, and the server address persists across
restarts.

## Build

```bash
cd android
./build.sh          # -> build/ytdub-studio.apk
```

Requirements: `python3`, `openssl`. The Java/Android toolchain is fetched once
into `/tmp/android-toolchain` (override with `YTDUB_ANDROID_TOOLS`) — see below.

### Toolchain provenance (all from allowlisted mirrors)

| Tool | Source | Why |
|---|---|---|
| `java` runtime | PyPI `jdk4py` | Temurin 25 runtime inside a Python wheel |
| `ecj-4.8.jar` (Java compiler) | github `Shiniga-OP/Compilador-de-Java-para-DEX` (committed jar) | `javac` is not in the jdk4py runtime; ECJ is a drop-in compiler |
| `d8-master.jar` (class → dex) | github `LineageOS/android_prebuilts_r8` `buildtools/d8-master.jar` | official Android dexer, JVM jar |
| `aapt2` | PyPI `aapt2` wheel (bundles a Linux binary) | compiles/links `AndroidManifest.xml` |
| `android-29.jar` | github `Sable/android-platforms` `android-29/android.jar` | framework classes + `android:` resource IDs |
| signing | system `openssl cms -sign` | PKCS#7/CMS for the v1 JAR signature |

Fetch recipe (once):

```bash
mkdir -p /tmp/android-toolchain && cd /tmp/android-toolchain
python3 -m venv venv && venv/bin/pip install jdk4py aapt2 androguard apksigtool
# aapt2 binary out of the wheel:
venv/bin/python - <<'PY'
import zipfile, urllib.request, pathlib
url = "https://files.pythonhosted.org/packages/8d/18/9af0fde83ea6b2d05ed23ec2005d799df6d2e363e887279c5308fc3c7473/aapt2-0.2.1-py3-none-any.whl"
urllib.request.urlretrieve(url, "aapt2.whl")
z = zipfile.ZipFile("aapt2.whl")
pathlib.Path("aapt2-bin").write_bytes(z.read("aapt2/bin/Linux/aapt2"))
pathlib.Path("aapt2-bin").chmod(0o755)
PY
# ecj / d8 / android.jar: fetch the blobs via the GitHub API (see table), e.g.
#   GET https://api.github.com/repos/LineageOS/android_prebuilts_r8/git/blobs/<sha>
#   GET https://api.github.com/repos/Sable/android-platforms/git/blobs/345dd115e9a1d94a55754751f899fb436476674a
```

### Output

* `build/ytdub-studio.apk` — signed (v1 JAR scheme), minSdk 24, targetSdk 29,
  versionName `1.0.0` / versionCode `1`.
* `.keys/key.pem`, `.keys/cert.pem` — self-signed signing key, **git-ignored;
  never commit it**. Losing it means later builds won't be upgrade-compatible
  with installs of this one.
* Verification runs on every build: digest re-check of every zip entry,
  `CERT.SF` cross-check, `openssl cms -verify` of the signature, `aapt2 dump
  badging`, and an `androguard` parse of the final APK.

## Honest scope

This is a **client**, not a self-contained phone app: Python + FFmpeg +
Whisper/Piper/Argos cannot run on Android, so the pipeline stays on the host.
Everything else — UI, player, library, settings, downloads — is the real app,
running against the real backend over your local network. Same Wi-Fi required;
the backend still needs `YTDUB_HOST=0.0.0.0`-reachable networking (default
host binds `0.0.0.0`).
