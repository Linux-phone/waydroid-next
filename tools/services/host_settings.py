# SPDX-License-Identifier: GPL-3.0-or-later
#
# Host values Android follows, asked for by the companion app
# (HostSettings.java): language, time zone, dark theme. An empty value means
# "leave Android alone".
import logging
import os

import dbus

import tools.helpers.appsupport

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS = "org.freedesktop.portal.Settings"
APPEARANCE = "org.freedesktop.appearance"
ZONEINFO = "/usr/share/zoneinfo/"


def timezone():
    """IANA name of the host time zone (Europe/Paris), or ""."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name or name.startswith("/"):
        try:
            target = os.path.realpath("/etc/localtime")
            name = target[len(ZONEINFO):] if target.startswith(ZONEINFO) else ""
        except OSError:
            name = ""
    if not name:
        try:
            with open("/etc/timezone") as f:
                name = f.read().strip()
        except OSError:
            name = ""
    for prefix in ("posix/", "right/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    # Must be a zone the system knows, not an arbitrary string
    if name and "/" in name and ".." not in name and os.path.isfile(ZONEINFO + name):
        return name
    return ""


def _unwrap(value):
    while isinstance(value, (dbus.Struct, tuple)) and len(value) == 1:
        value = value[0]
    return value


def theme():
    """"dark", "light", or "" when the desktop states no preference."""
    try:
        settings = dbus.Interface(dbus.SessionBus().get_object(PORTAL, PORTAL_PATH), PORTAL_SETTINGS)
        scheme = int(_unwrap(settings.Read(APPEARANCE, "color-scheme")))
    except (dbus.DBusException, TypeError, ValueError) as e:
        logging.debug("Host settings: no color scheme from the desktop portal: %s", e)
        return ""
    return {1: "dark", 2: "light"}.get(scheme, "")


def get(key):
    cfg = tools.helpers.appsupport.load()
    if key == "locale":
        return ",".join(tools.helpers.appsupport.host_locales(cfg))
    if key == "timezone":
        return timezone() if cfg.getboolean("android", "sync_timezone", fallback=True) else ""
    if key == "theme":
        return theme() if cfg.getboolean("android", "sync_theme", fallback=True) else ""
    if key == "location":
        return "true" if cfg.getboolean("location", "enabled", fallback=True) else ""
    return ""


def watch(on_changed):
    """Calls on_changed() when the desktop switches between light and dark.
    Returns the signal match (remove() to stop), or None."""
    def setting_changed(namespace, key, value):
        if namespace == APPEARANCE and key == "color-scheme":
            on_changed()

    try:
        return dbus.SessionBus().add_signal_receiver(
            setting_changed, signal_name="SettingChanged", dbus_interface=PORTAL_SETTINGS,
            bus_name=PORTAL, path=PORTAL_PATH)
    except dbus.DBusException as e:
        logging.debug("Host settings: cannot follow the desktop portal: %s", e)
        return None
