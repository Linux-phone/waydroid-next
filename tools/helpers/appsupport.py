# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user settings of the AppSupport-like features.

The file lives in $XDG_CONFIG_HOME/waydroid/appsupport.cfg and is read by the
session (user side). It is re-read on every use, so changes to the app and
notification lists apply without restarting the session.
"""
import configparser
import logging
import os

from gi.repository import GLib

# Platform.SETTINGS_* in android_frameworks_waydroid (lineage-20)
SETTINGS_SECURE = 0
SETTINGS_SYSTEM = 1
SETTINGS_GLOBAL = 2

# Config name -> (XDG user directory, xdg-user-dirs default, folder under
# /data/media/0 in Android)
SHAREABLE_FOLDERS = {
    "documents": (GLib.UserDirectory.DIRECTORY_DOCUMENTS, "Documents", "Documents"),
    "download": (GLib.UserDirectory.DIRECTORY_DOWNLOAD, "Downloads", "Download"),
    "music": (GLib.UserDirectory.DIRECTORY_MUSIC, "Music", "Music"),
    "pictures": (GLib.UserDirectory.DIRECTORY_PICTURES, "Pictures", "Pictures"),
    "videos": (GLib.UserDirectory.DIRECTORY_VIDEOS, "Videos", "Movies"),
}
ANDROID_FOLDER_NAMES = {name for _, _, name in SHAREABLE_FOLDERS.values()}

DEFAULTS = {
    "apps": {"hidden": ""},
    "notifications": {"blocked": ""},
    "folders": {"shared": ""},
    "android": {"disable_auto_rotate": "true"},
}


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "waydroid", "appsupport.cfg")


def load():
    cfg = configparser.ConfigParser()
    cfg.read_dict(DEFAULTS)
    try:
        cfg.read(config_path())
    except configparser.Error as e:
        logging.warning(f"Ignoring invalid {config_path()}: {e}")
    return cfg


def get_list(cfg, section, key):
    """Comma or whitespace separated list, as a set."""
    return {item for item in cfg.get(section, key, fallback="").replace(",", " ").split() if item}


def hidden_apps(cfg=None):
    return get_list(cfg or load(), "apps", "hidden")


def blocked_notifications(cfg=None):
    return get_list(cfg or load(), "notifications", "blocked")


def shared_folders(cfg=None):
    """Android folder name -> host path, for the folders enabled by the user."""
    folders = {}
    for key in sorted(get_list(cfg or load(), "folders", "shared")):
        if key not in SHAREABLE_FOLDERS:
            logging.warning(f"Unknown shared folder '{key}', expected one of: {', '.join(SHAREABLE_FOLDERS)}")
            continue
        xdg_dir, default, android_name = SHAREABLE_FOLDERS[key]
        path = GLib.get_user_special_dir(xdg_dir) or os.path.expanduser("~/" + default)
        if os.path.isdir(path) and os.path.realpath(path) != os.path.realpath(os.path.expanduser("~")):
            folders[android_name] = path
        else:
            logging.warning(f"Not sharing '{key}': {path} does not exist or is the home directory")
    return folders
