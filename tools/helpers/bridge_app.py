# SPDX-License-Identifier: GPL-3.0-or-later
"""Companion app (bridge/, package id.waydro.bridge) installed as a privileged
system app through the overlay, before the container starts.

The APK and its permission files come with Waydroid itself, so that the app
always speaks the same protocol as this host code (IHostBridge.py and
HostBridge.java are written by hand on both sides).
"""
import filecmp
import logging
import os
import shutil

import tools.config

APK_NAME = "WaydroidBridge.apk"
PERMISSION_FILES = [
    "etc/permissions/privapp-permissions-id.waydro.bridge.xml",
    "etc/sysconfig/id.waydro.bridge.xml",
]


def _source_dir():
    """Where the built app is: a source checkout, or the installed package."""
    candidates = [
        os.path.join(tools.config.tools_src, "bridge", "build"),     # make bridge
        "/usr/share/waydroid-extra/bridge",                          # make install
    ]
    for path in candidates:
        if os.path.isfile(os.path.join(path, APK_NAME)):
            return path
    return None


def _permission_source(source, name):
    for base in (source, os.path.join(tools.config.tools_src, "bridge", "overlay", "system")):
        path = os.path.join(base, name)
        if os.path.isfile(path):
            return path
        path = os.path.join(base, os.path.basename(name))
        if os.path.isfile(path):
            return path
    return None


def _copy_if_changed(src, dst):
    if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
        return False
    os.makedirs(os.path.dirname(dst), mode=0o755, exist_ok=True)
    shutil.copyfile(src, dst + ".tmp")
    os.chmod(dst + ".tmp", 0o644)
    os.replace(dst + ".tmp", dst)
    return True


def install(args, cfg):
    """Copy the app into the system overlay when missing or changed."""
    if cfg["waydroid"].get("mount_overlays", "True") != "True":
        logging.info("Companion app not installed: overlays are disabled (mount_overlays)")
        return
    source = _source_dir()
    if source is None:
        logging.debug("Companion app not found, not installing it")
        return
    overlay = os.path.join(tools.config.defaults["overlay"], "system")
    changed = _copy_if_changed(os.path.join(source, APK_NAME),
                               os.path.join(overlay, "priv-app", "WaydroidBridge", APK_NAME))
    for name in PERMISSION_FILES:
        src = _permission_source(source, name)
        if src:
            changed |= _copy_if_changed(src, os.path.join(overlay, name))
        else:
            logging.warning(f"Companion app: {name} is missing, the app will lack privileges")
    if changed:
        logging.info(f"Companion app installed from {source}")
