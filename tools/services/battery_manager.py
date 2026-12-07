# SPDX-License-Identifier: GPL-3.0-or-later
#
# Host battery shown in Android. The Waydroid image has no battery HAL bound to
# the host and reports made-up values (85 %, charging); this follows UPower
# and imposes its level and state through "cmd battery set".
#
# Runs in the container manager (root): it can enter the container, and it
# knows when the container is frozen, where entering it would block.
import logging

import dbus

from tools import helpers

UPOWER = "org.freedesktop.UPower"
UPOWER_PATH = "/org/freedesktop/UPower"
DISPLAY_DEVICE = "/org/freedesktop/UPower/devices/DisplayDevice"
DEVICE_IFACE = "org.freedesktop.UPower.Device"
PROPERTIES = "org.freedesktop.DBus.Properties"

# UPower Device.State -> android.os.BatteryManager.BATTERY_STATUS_*
STATUS_UNKNOWN = 1
STATUS = {
    1: 2,   # charging
    2: 3,   # discharging
    3: 3,   # empty
    4: 5,   # fully charged
    5: 4,   # pending charge -> not charging
    6: 3,   # pending discharge
}

_matches = []
_applied = None     # (level, status, plugged) last given to Android
_pending = False    # a change arrived while the container was frozen


def _read():
    """(level, status, plugged), or None without a battery or without UPower."""
    bus = dbus.SystemBus()
    device = dbus.Interface(bus.get_object(UPOWER, DISPLAY_DEVICE), PROPERTIES).GetAll(DEVICE_IFACE)
    if not device.get("IsPresent", False):
        return None
    on_battery = dbus.Interface(bus.get_object(UPOWER, UPOWER_PATH), PROPERTIES).Get(UPOWER, "OnBattery")
    level = max(0, min(100, int(round(float(device.get("Percentage", 0))))))
    status = STATUS.get(int(device.get("State", 0)), STATUS_UNKNOWN)
    return level, status, 0 if on_battery else 1


def apply(args, force=False):
    """Give the host values to Android when they changed."""
    global _applied, _pending
    try:
        values = _read()
    except dbus.DBusException as e:
        logging.debug("Battery: UPower is not reachable: %s", e.get_dbus_message())
        return
    if values is None or (values == _applied and not force):
        return
    if helpers.lxc.status(args) != "RUNNING":
        _pending = True     # frozen: unfreeze() calls us back
        return
    level, status, plugged = values
    script = (f"cmd battery set ac {plugged}; cmd battery set usb 0; "
              f"cmd battery set status {status}; cmd battery set level {level}")
    if helpers.lxc.android_command(args, "/system/bin/sh", "-c", script) == 0:
        if _applied is None:
            logging.info("Battery: Android follows the host (%d %%)", level)
        _applied = values
        _pending = False
    else:
        logging.debug("Battery: Android did not take the values")


def apply_pending(args):
    if _matches and _pending:
        apply(args)


def start(args):
    """Once Android is up (battery service running)."""
    global _applied
    if _matches:
        apply(args, force=True)
        return
    _applied = None

    def on_changed(*_):
        try:
            apply(args)
        except Exception as e:
            logging.debug("Battery: %s", e)

    bus = dbus.SystemBus()
    try:
        for path, iface in ((DISPLAY_DEVICE, DEVICE_IFACE), (UPOWER_PATH, UPOWER)):
            _matches.append(bus.add_signal_receiver(
                on_changed, signal_name="PropertiesChanged", dbus_interface=PROPERTIES,
                bus_name=UPOWER, path=path, arg0=iface))
    except dbus.DBusException as e:
        logging.debug("Battery: cannot follow UPower: %s", e.get_dbus_message())
    on_changed()


def stop(args):
    global _applied, _pending
    while _matches:
        _matches.pop().remove()
    _applied = None
    _pending = False
