# SPDX-License-Identifier: GPL-3.0-or-later
#
# Android apps as handlers on the host: which MIME types and URI schemes each
# app opens (reported by the companion app, AppHandlers.java), written as
# MimeType= in the app's .desktop launcher so that "Open with" and the
# default-application settings of the host offer it.
import json
import logging
import os
import shutil
import subprocess
import threading

from gi.repository import GLib

_lock = threading.Lock()
_handlers = {}          # package -> sorted list of MIME types / x-scheme-handler/*
_state_path = None
_apps_dir = None


def setup(session):
    """Load what earlier sessions learnt, so launchers stay complete before
    the companion app reports again."""
    global _state_path, _apps_dir, _handlers
    _state_path = os.path.join(session["waydroid_user_state"], "app-handlers.json")
    _apps_dir = os.path.join(session["xdg_data_home"], "applications")
    try:
        with open(_state_path) as f:
            data = json.load(f)
        _handlers = {k: list(v) for k, v in data.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        _handlers = {}


def get(package):
    with _lock:
        return list(_handlers.get(package, []))


def update(handlers):
    """Replace the whole map (sent by the companion app) and refresh launchers."""
    global _handlers
    with _lock:
        changed = {p for p in set(_handlers) | set(handlers)
                   if sorted(_handlers.get(p, [])) != sorted(handlers.get(p, []))}
        _handlers = {p: sorted(set(t)) for p, t in handlers.items() if t}
        data = dict(_handlers)
    if _state_path:
        try:
            with open(_state_path + ".tmp", "w") as f:
                json.dump(data, f)
            os.replace(_state_path + ".tmp", _state_path)
        except OSError as e:
            logging.debug("Cannot save app handlers: %s", e)
    if changed:
        for package in changed:
            apply_to_launcher(package)
        refresh_database()
        logging.info("Handlers: launchers of %d Android apps updated", len(changed))


def apply_to_desktop_file(desktop_file, package):
    """Sets MimeType= and an Exec= that passes the file or URI (GLib.KeyFile)."""
    types = get(package)
    if types:
        desktop_file.set_string_list("Desktop Entry", "MimeType", types)
        desktop_file.set_string("Desktop Entry", "Exec", f"waydroid app open {package} %u")
    else:
        try:
            desktop_file.remove_key("Desktop Entry", "MimeType")
        except GLib.GError:
            pass
        desktop_file.set_string("Desktop Entry", "Exec", f"waydroid app launch {package}")


def apply_to_launcher(package):
    if not _apps_dir:
        return
    path = os.path.join(_apps_dir, f"waydroid.{package}.desktop")
    if not os.path.exists(path):
        return      # no launcher: not a launchable app, or hidden
    desktop_file = GLib.KeyFile()
    flags = GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS
    try:
        desktop_file.load_from_file(path, flags)
        apply_to_desktop_file(desktop_file, package)
        desktop_file.save_to_file(path)
    except GLib.GError as e:
        logging.debug("Handlers: cannot update %s: %s", path, e.message)


def refresh_database():
    """mimeinfo.cache for GIO; KDE rebuilds its own cache when files change."""
    if _apps_dir and shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", _apps_dir],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
