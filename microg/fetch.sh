#!/bin/sh
# Downloads microG (official builds) and its permission files into
# microg/build, laid out like /system. Waydroid copies that tree into its
# overlay when the container starts (tools/helpers/microg.py).
#
# The version is the one LineageOS for microG currently ships: its permission
# files list the privileged permissions of that exact version, and Android
# refuses to boot when a privileged app asks for one that is not listed.
#
# Needs: curl, and apksigner from the Android SDK build-tools.
set -eu

cd "$(dirname "$0")"

L4M="https://raw.githubusercontent.com/lineageos4microg/android_vendor_partner_gms/${L4M_REF:-master}"
RELEASES="https://github.com/microg/GmsCore/releases/download"
# SHA-256 of microG's signing certificate (O=NOGAPPS Project, C=DE), the one
# LineageOS lets fake Google's signature
MICROG_CERT="9bd06727e62796c0130eb6dab39b73157451582cbd138e86c468acc395d14165"

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/opt/android-sdk}}"
BUILD_TOOLS="${BUILD_TOOLS:-$(ls -d "$SDK"/build-tools/* 2>/dev/null | sort -V | tail -n1)}"
APKSIGNER="${APKSIGNER:-$BUILD_TOOLS/apksigner}"
[ -x "$APKSIGNER" ] || APKSIGNER="$(command -v apksigner || true)"
if [ -z "$APKSIGNER" ]; then
    echo "apksigner not found (set ANDROID_HOME, BUILD_TOOLS or APKSIGNER): it checks who signed the APKs" >&2
    exit 1
fi

get() { curl -fsSL --retry 3 -A curl -o "$2" "$1"; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
S="$TMP/system"
mkdir -p "$S/priv-app/GmsCore" "$S/priv-app/FakeStore" "$S/app/GsfProxy" "$S/etc/permissions" \
    "$S/etc/default-permissions" "$S/etc/sysconfig"

get "$L4M/.microg_release" "$TMP/release"
get "$L4M/GmsCore/.version_code" "$TMP/gms_code"
get "$L4M/FakeStore/.version_code" "$TMP/vending_code"
get "$L4M/GsfProxy/.version_code" "$TMP/gsf_tag"
TAG="$(tr -d '[:space:]' < "$TMP/release")"
GMS_CODE="$(tr -d '[:space:]' < "$TMP/gms_code")"
VENDING_CODE="$(tr -d '[:space:]' < "$TMP/vending_code")"
GSF_TAG="$(tr -d '[:space:]' < "$TMP/gsf_tag")"
for value in "$TAG" "$GMS_CODE" "$VENDING_CODE" "$GSF_TAG"; do
    case "$value" in ''|*[!A-Za-z0-9.]*) echo "unexpected version '$value'" >&2; exit 1;; esac
done
echo "microG $TAG (services $GMS_CODE, store $VENDING_CODE, framework proxy $GSF_TAG)"

get "$RELEASES/$TAG/com.google.android.gms-$GMS_CODE.apk" "$S/priv-app/GmsCore/GmsCore.apk"
get "$RELEASES/$TAG/com.android.vending-$VENDING_CODE.apk" "$S/priv-app/FakeStore/FakeStore.apk"
# Services Framework proxy (com.google.android.gsf): a small relay to GmsCore
# for apps that still look for the old framework package; a plain system app
get "https://github.com/microg/GsfProxy/releases/download/$GSF_TAG/GsfProxy.apk" "$S/app/GsfProxy/GsfProxy.apk"
for apk in "$S/priv-app/GmsCore/GmsCore.apk" "$S/priv-app/FakeStore/FakeStore.apk" \
        "$S/app/GsfProxy/GsfProxy.apk"; do
    if ! "$APKSIGNER" verify --print-certs "$apk" 2>/dev/null |
            grep -qi "certificate SHA-256 digest: $MICROG_CERT"; then
        echo "$(basename "$apk") is not signed by microG, not keeping it" >&2
        exit 1
    fi
done

get "$L4M/GmsCore/privapp-permissions-com.google.android.gms.xml" \
    "$S/etc/permissions/privapp-permissions-com.google.android.gms.xml"
get "$L4M/GmsCore/default-permissions-com.google.android.gms.xml" \
    "$S/etc/default-permissions/default-permissions-com.google.android.gms.xml"
get "$L4M/GmsCore/sysconfig-com.google.android.gms.xml" \
    "$S/etc/sysconfig/sysconfig-com.google.android.gms.xml"
get "$L4M/FakeStore/privapp-permissions-com.android.vending.xml" \
    "$S/etc/permissions/privapp-permissions-com.android.vending.xml"
get "$L4M/FakeStore/default-permissions-com.android.vending.xml" \
    "$S/etc/default-permissions/default-permissions-com.android.vending.xml"
for xml in "$S"/etc/*/*.xml; do
    grep -q "<permission\|<allow-" "$xml" || { echo "$(basename "$xml") looks wrong" >&2; exit 1; }
done
cp microg.xml "$S/etc/microg.xml"
echo "$TAG" > "$S/microg-version"

rm -rf build
mkdir build
mv "$S" build/system
echo "Fetched into $(pwd)/build/system"
