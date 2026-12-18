#!/usr/bin/env bash
# YTDub Studio — Android client builder.
#
# Toolchain (all fetched from allowlisted sources; see README.md):
#   jdk4py      -> java runtime            (PyPI)
#   ecj-4.8.jar -> Java compiler           (GitHub: Shiniga-OP/Compilador-de-Java-para-DEX)
#   d8-master.jar -> class-to-dex          (GitHub: LineageOS/android_prebuilts_r8)
#   aapt2       -> manifest packaging      (PyPI: aapt2)
#   android-29.jar -> framework API        (GitHub: Sable/android-platforms)
#   openssl     -> key generation + PKCS#7 signature (system)
set -euo pipefail
cd "$(dirname "$0")"

TOOLS="${YTDUB_ANDROID_TOOLS:-/tmp/android-toolchain}"
JAVA_HOME_BIN="$TOOLS/venv/lib/python3.11/site-packages/jdk4py/java-runtime/bin"
JAVA="$JAVA_HOME_BIN/java"
AAPT2="$TOOLS/aapt2-bin"
ECJ="$TOOLS/ecj-4.8.jar"
D8="$TOOLS/d8-master.jar"
ANDROID_JAR="$TOOLS/android-29.jar"

for f in "$JAVA" "$AAPT2" "$ECJ" "$D8" "$ANDROID_JAR"; do
  if [[ ! -e "$f" ]]; then
    echo "missing toolchain file: $f" >&2
    echo "see android/README.md for the exact fetch steps" >&2
    exit 1
  fi
done

OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/dex"

echo "[1/6] aapt2 link — package AndroidManifest.xml"
"$AAPT2" link --manifest AndroidManifest.xml -I "$ANDROID_JAR" \
  -o "$OUT/base.apk" --min-sdk-version 24 --target-sdk-version 29

echo "[2/6] ecj — compile MainActivity.java against android.jar"
"$JAVA" -jar "$ECJ" -1.8 -nowarn -bootclasspath "$ANDROID_JAR" \
  -d "$OUT/classes" src/com/ytdub/studio/*.java

echo "[3/6] jar — collect class files"
python3 - <<'PY'
import pathlib
import zipfile

root = pathlib.Path("build/classes")
classes = sorted(root.rglob("*.class"))
if not classes:
    raise SystemExit("ecj produced no class files")
with zipfile.ZipFile("build/classes.jar", "w", zipfile.ZIP_DEFLATED) as zf:
    for p in classes:
        zf.write(p, p.relative_to(root).as_posix())
print(f"  {len(classes)} class file(s)")
PY

echo "[4/6] d8 — dex the classes"
"$JAVA" -Xmx512m -cp "$D8" com.android.tools.r8.D8 --release --min-api 24 \
  --lib "$ANDROID_JAR" --output "$OUT/dex" "$OUT/classes.jar"
if [[ ! -f "$OUT/dex/classes.dex" ]]; then
  echo "d8 did not produce classes.dex" >&2
  exit 1
fi

echo "[5/6] assemble + v1-sign"
python3 build_apk.py "$OUT/base.apk" "$OUT/dex/classes.dex" \
  "$OUT/ytdub-studio.apk" --keydir .keys

echo "[6/6] verify"
python3 build_apk.py --verify "$OUT/ytdub-studio.apk"
echo "--- aapt2 badging ---"
"$AAPT2" dump badging "$OUT/ytdub-studio.apk" | sed -n '1,7p'
if [[ -x "$TOOLS/venv/bin/python" ]]; then
  echo "--- androguard ---"
  "$TOOLS/venv/bin/python" - <<'PY'
from androguard.core.apk import APK

a = APK("build/ytdub-studio.apk")
print(
    "package=%s versionName=%s versionCode=%s signed=%s activities=%s minSdk=%s targetSdk=%s"
    % (
        a.get_package(),
        a.get_androidversion_name(),
        a.get_androidversion_code(),
        a.is_signed(),
        a.get_activities(),
        a.get_min_sdk_version(),
        a.get_target_sdk_version(),
    )
)
PY
fi

echo
echo "APK ready: $PWD/$OUT/ytdub-studio.apk"
ls -la "$OUT/ytdub-studio.apk"
