# SPDX-License-Identifier: GPL-3.0-or-later
"""microG (free implementation of Google Play services) as system apps,
through the overlay, before the container starts.

The files are fetched by microg/fetch.sh (official builds, signature checked)
and laid out like /system. Nothing is installed when they are absent, on a
GAPPS image, or with "microg = False" in the [waydroid] section of
waydroid.cfg; what an earlier start installed is then removed.
"""
import json
import logging
import os
import platform
import re
import shutil
import threading
import xml.etree.ElementTree as ElementTree
import zipfile

import tools.config
import tools.helpers.lxc
from tools.helpers.bridge_app import _copy_if_changed

VERSION_FILE = "microg-version"
# Machine -> (ABI directory in an APK, lib directory next to a system app)
ABIS = {
    "aarch64": ("arm64-v8a", "arm64"),
    "x86_64": ("x86_64", "x86_64"),
    "armv7l": ("armeabi-v7a", "arm"),
    "armv8l": ("armeabi-v7a", "arm"),
    "i686": ("x86", "x86"),
}


def _source_dir():
    candidates = [
        os.path.join(tools.config.tools_src, "microg", "build", "system"),   # microg/fetch.sh
        "/usr/share/waydroid-extra/microg/system",                           # make install
    ]
    for path in candidates:
        if os.path.isfile(os.path.join(path, VERSION_FILE)):
            return path
    return None


def _manifest_path(args):
    return os.path.join(args.work, "microg-installed.json")


def _load_manifest(args):
    try:
        with open(_manifest_path(args)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _extract_libs(apk, app_dir):
    """A system app's native libraries are not unpacked by Android: they must
    sit in lib/<arch> next to the APK. Returns the files written (relative to
    app_dir)."""
    abi = ABIS.get(platform.machine())
    written = []
    if not abi:
        return written
    prefix = f"lib/{abi[0]}/"
    with zipfile.ZipFile(apk) as archive:
        for info in archive.infolist():
            name = os.path.basename(info.filename)
            # Flat directory only: nothing in an APK may choose its target path
            if not info.filename.startswith(prefix) or info.filename != prefix + name \
                    or not name.endswith(".so"):
                continue
            target = os.path.join(app_dir, "lib", abi[1], name)
            os.makedirs(os.path.dirname(target), mode=0o755, exist_ok=True)
            with archive.open(info) as src, open(target + ".tmp", "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(target + ".tmp", 0o644)
            os.replace(target + ".tmp", target)
            written.append(os.path.join("lib", abi[1], name))
    return written


def _remove(args, overlay, keep=()):
    """Delete what an earlier install put in the overlay, except `keep`."""
    manifest = _load_manifest(args)
    removed = False
    for rel in manifest.get("files", []):
        path = os.path.normpath(os.path.join(overlay, rel))
        if rel in keep or not path.startswith(overlay + os.sep):
            continue
        if os.path.isfile(path):
            os.remove(path)
            removed = True
        parent = os.path.dirname(path)
        while parent != overlay and os.path.isdir(parent) and not os.listdir(parent):
            os.rmdir(parent)
            parent = os.path.dirname(parent)
    return removed


def install(args, cfg):
    overlay = os.path.join(tools.config.defaults["overlay"], "system")
    wanted = cfg["waydroid"].get("microg", "True") == "True"
    source = _source_dir() if wanted else None
    reason = None
    if wanted and source is None:
        reason = "not fetched (microg/fetch.sh)"
    elif wanted and cfg["waydroid"].get("mount_overlays", "True") != "True":
        reason = "overlays are disabled (mount_overlays)"
    elif wanted and "GAPPS" in cfg["waydroid"].get("system_ota", "").upper():
        reason = "the image already has Google apps (GAPPS)"
    if not wanted or reason:
        if _remove(args, overlay):
            logging.info("microG removed from the overlay")
        if os.path.exists(_manifest_path(args)):
            os.remove(_manifest_path(args))
        if reason and source is not None:
            logging.info(f"microG not installed: {reason}")
        return

    files = []
    changed = False
    for root, _, names in os.walk(source):
        for name in sorted(names):
            src = os.path.join(root, name)
            rel = os.path.relpath(src, source)
            if rel == VERSION_FILE:
                continue
            files.append(rel)
            apk_changed = _copy_if_changed(src, os.path.join(overlay, rel))
            changed |= apk_changed
            if rel.endswith(".apk"):
                app_dir = os.path.dirname(os.path.join(overlay, rel))
                lib_dir = os.path.join(app_dir, "lib")
                if apk_changed and os.path.isdir(lib_dir):
                    shutil.rmtree(lib_dir)
                if apk_changed or not os.path.isdir(lib_dir):
                    libs = _extract_libs(src, app_dir)
                else:
                    libs = [os.path.relpath(os.path.join(r, n), app_dir)
                            for r, _, ns in os.walk(lib_dir) for n in ns]
                files += [os.path.join(os.path.dirname(rel), lib) for lib in libs]
    # Files of an earlier version that this one no longer has
    _remove(args, overlay, keep=set(files))
    with open(_manifest_path(args) + ".tmp", "w") as f:
        json.dump({"files": files}, f)
    os.replace(_manifest_path(args) + ".tmp", _manifest_path(args))
    if changed:
        with open(os.path.join(source, VERSION_FILE)) as f:
            logging.info(f"microG {f.read().strip()} installed from {source}")


# Not in the files of LineageOS for microG, asked for by microG's self-check
EXTRA_GRANTS = {
    "com.google.android.gms": ["android.permission.ACCESS_BACKGROUND_LOCATION",
                               "android.permission.POST_NOTIFICATIONS"],
}


def _default_grants(args, overlay):
    """package -> runtime permissions, from the default-permissions files."""
    grants = {}
    name_ok = re.compile(r"[A-Za-z0-9_.]+")     # they end up in a shell command
    for rel in _load_manifest(args).get("files", []):
        if os.path.basename(os.path.dirname(rel)) != "default-permissions":
            continue
        try:
            root = ElementTree.parse(os.path.join(overlay, rel)).getroot()
        except (OSError, ElementTree.ParseError):
            continue
        for exception in root.iter("exception"):
            package = exception.get("package", "")
            if not name_ok.fullmatch(package):
                continue
            for permission in exception.iter("permission"):
                name = permission.get("name", "")
                if name_ok.fullmatch(name):
                    grants.setdefault(package, []).append(name)
    for package, names in EXTRA_GRANTS.items():
        if package in grants:
            grants[package] += [n for n in names if n not in grants[package]]
    return grants


def grant_permissions(args):
    """Android only applies default-permissions files when it creates a user,
    not when a system app appears later: grant them once Android is up. Done
    once per microG version and per Android data (the marker lives in /data),
    so that what the user revokes afterwards stays revoked."""
    overlay = os.path.join(tools.config.defaults["overlay"], "system")
    grants = _default_grants(args, overlay)
    source = _source_dir()
    if not grants or source is None:
        return
    with open(os.path.join(source, VERSION_FILE)) as f:
        version = re.sub(r"[^A-Za-z0-9.]", "", f.read())
    marker = f"/data/local/waydroid-microg-granted-{version}"
    commands = [f"pm grant {package} {name} 2>/dev/null"
                for package, names in sorted(grants.items()) for name in names]
    script = (f"[ -e {marker} ] && exit 0; rm -f /data/local/waydroid-microg-granted-*; "
              + "; ".join(commands) + f"; touch {marker}")

    def run():
        if tools.helpers.lxc.android_command(args, "/system/bin/sh", "-c", script) != 0:
            logging.debug("microG: could not grant the default permissions")

    threading.Thread(target=run, daemon=True).start()
