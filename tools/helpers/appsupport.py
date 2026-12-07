# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user settings of the AppSupport-like features.

The file lives in $XDG_CONFIG_HOME/waydroid/appsupport.cfg and is read by the
session (user side). It is re-read on every use, so changes to the app and
notification lists apply without restarting the session.
"""
import configparser
import logging
import os
import re

from gi.repository import Gio, GLib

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
    "notifications": {"blocked": "", "media": "false"},
    "folders": {"shared": ""},
    "android": {
        "disable_auto_rotate": "true",
        "sync_battery": "true",
        "sync_locale": "true",
        "sync_timezone": "true",
        "sync_theme": "true",
    },
    "location": {"enabled": "true"},
    "links": {
        "open_on_host": "true",
        "schemes": "http https mailto tel sms smsto geo",
        "default_browser": "true",
    },
    "contacts": {
        "enabled": "true",
        # Plasma Mobile Phonebook / KDE Connect (KPeople vCard backend)
        "sources": "~/.local/share/kpeoplevcard",
    },
}


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "waydroid", "appsupport.cfg")


def load():
    # strict=False: a section or key written twice (e.g. after pasting the
    # example into an existing file) keeps the last value instead of making
    # the whole file unreadable
    cfg = configparser.ConfigParser(strict=False)
    cfg.read_dict(DEFAULTS)
    try:
        cfg.read(config_path())
    except configparser.Error as e:
        logging.warning(f"Ignoring invalid {config_path()}, using defaults: {e}")
    # A key under the wrong section is silently ignored otherwise
    for section in cfg.sections():
        for key in cfg[section]:
            if key not in DEFAULTS.get(section, {}):
                logging.warning(f"{config_path()}: unknown setting '{key}' in [{section}]")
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


def link_schemes(cfg=None):
    """URI schemes Android may hand over to the host, or an empty set when
    links stay in Android."""
    cfg = cfg or load()
    if not cfg.getboolean("links", "open_on_host", fallback=True):
        return set()
    return {scheme.lower() for scheme in get_list(cfg, "links", "schemes")}


def _language_tag(locale):
    """fr_FR.UTF-8@euro -> fr-FR; None for C, POSIX or anything unusual."""
    tag = locale.split(".")[0].split("@")[0].strip().replace("_", "-")
    if tag.upper() in ("", "C", "POSIX") or not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", tag):
        return None
    return tag


def _plasma_locale():
    """Plasma keeps the user's choice in plasma-localerc and exports it at
    login; read it for a session started outside of Plasma's environment."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    rc = configparser.ConfigParser(strict=False, interpolation=None)
    rc.optionxform = str
    try:
        rc.read(os.path.join(base, "plasma-localerc"))
    except configparser.Error:
        return "", ""
    return (rc.get("Translations", "LANGUAGE", fallback=""),
            rc.get("Formats", "LANG", fallback=""))


def host_locales(cfg=None):
    """Languages of the host session as BCP 47 tags, preferred first; empty
    when Android keeps its own language."""
    cfg = cfg or load()
    if not cfg.getboolean("android", "sync_locale", fallback=True):
        return []
    languages = os.environ.get("LANGUAGE", "")
    main = next((os.environ[v] for v in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(v)), "")
    if not _language_tag(main) and not languages:
        languages, main = _plasma_locale()
    main = _language_tag(main)
    tags = []
    for entry in languages.split(":"):
        tag = _language_tag(entry)
        # LANGUAGE=fr with LANG=fr_FR.UTF-8: keep the region
        if tag and main and "-" not in tag and main.lower().startswith(tag.lower() + "-"):
            tag = main
        if tag and tag not in tags:
            tags.append(tag)
    if main and main not in tags:
        tags.append(main)
    return tags


ANDROID_STORAGE = "/storage/emulated/0"


def android_target(target):
    """What to hand to an Android app for a host file or URI.

    Returns (uri, mime type): a host file inside a shared folder becomes its
    path in Android storage; other URIs (magnet:, mailto:...) pass unchanged.
    Raises ValueError for a file Android cannot see.
    """
    from urllib.parse import unquote, urlsplit
    split = urlsplit(target)
    if split.scheme and split.scheme != "file" and not os.path.exists(target):
        return target, ""
    path = unquote(split.path) if split.scheme == "file" else target
    path = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    for android_name, host_dir in shared_folders().items():
        host_dir = os.path.realpath(host_dir)
        if path == host_dir or path.startswith(host_dir + os.sep):
            mime, _ = Gio.content_type_guess(path, None)
            mime = Gio.content_type_get_mime_type(mime) if mime else ""
            return ANDROID_STORAGE + "/" + android_name + path[len(host_dir):], mime or ""
    raise ValueError(f"{path} is not in a folder shared with Android ([folders] shared)")
