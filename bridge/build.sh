#!/bin/sh
# Builds WaydroidBridge.apk with the plain SDK tools (no Gradle).
# Needs: a JDK (javac, keytool), Android SDK build-tools and one platform >= 33.
set -eu

cd "$(dirname "$0")"

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/opt/android-sdk}}"
BUILD_TOOLS="${BUILD_TOOLS:-$(ls -d "$SDK"/build-tools/* 2>/dev/null | sort -V | tail -n1)}"
ANDROID_JAR="${ANDROID_JAR:-$(ls "$SDK"/platforms/android-*/android.jar 2>/dev/null | sort -V | tail -n1)}"

if [ ! -x "$BUILD_TOOLS/aapt2" ] || [ ! -f "$ANDROID_JAR" ]; then
    echo "Android SDK not found in $SDK (set ANDROID_HOME, BUILD_TOOLS or ANDROID_JAR)" >&2
    exit 1
fi
echo "build-tools: $BUILD_TOOLS"
echo "platform:    $ANDROID_JAR"

OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/dex"

"$BUILD_TOOLS/aapt2" compile --dir res -o "$OUT/res.zip"
"$BUILD_TOOLS/aapt2" link -o "$OUT/unaligned.apk" \
    --manifest AndroidManifest.xml -I "$ANDROID_JAR" -R "$OUT/res.zip" --auto-add-overlay \
    --min-sdk-version 30 --target-sdk-version 33 \
    --version-code 14 --version-name 0.14

find src -name '*.java' > "$OUT/sources.txt"
javac --release 11 -Xlint:-options -cp "$ANDROID_JAR" -d "$OUT/classes" @"$OUT/sources.txt"

find "$OUT/classes" -name '*.class' > "$OUT/classes.txt"
"$BUILD_TOOLS/d8" --lib "$ANDROID_JAR" --min-api 30 --output "$OUT/dex" @"$OUT/classes.txt"

(cd "$OUT/dex" && zip -q -j ../unaligned.apk classes.dex)
"$BUILD_TOOLS/zipalign" -f 4 "$OUT/unaligned.apk" "$OUT/aligned.apk"

# Any key works for an app scanned from /system; this one is a throwaway.
KEYSTORE="${KEYSTORE:-$HOME/.android/waydroid-bridge-debug.keystore}"
if [ ! -f "$KEYSTORE" ]; then
    mkdir -p "$(dirname "$KEYSTORE")"
    keytool -genkeypair -keystore "$KEYSTORE" -storepass android -keypass android \
        -alias bridge -keyalg RSA -keysize 2048 -validity 10000 \
        -dname "CN=Waydroid Bridge Debug"
fi
"$BUILD_TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
    --ks-key-alias bridge --out "$OUT/WaydroidBridge.apk" "$OUT/aligned.apk"

echo "Built $PWD/$OUT/WaydroidBridge.apk"
