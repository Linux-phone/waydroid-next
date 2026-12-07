# SPDX-License-Identifier: GPL-3.0-or-later
#
# Host position for Android. The companion app (LocationBridge.java) tells
# when an Android app wants the position; only then is GeoClue asked, and its
# fixes are sent to the app, which feeds Android's "gps" provider.
#
# The request is a lease the app renews: when it stops doing so (Android
# frozen, app gone), positioning stops, so the host GPS never stays on for a
# container that cannot use it.
import logging

import dbus
from gi.repository import GLib

GEOCLUE = "org.freedesktop.GeoClue2"
MANAGER_PATH = "/org/freedesktop/GeoClue2/Manager"
MANAGER_IFACE = "org.freedesktop.GeoClue2.Manager"
CLIENT_IFACE = "org.freedesktop.GeoClue2.Client"
LOCATION_IFACE = "org.freedesktop.GeoClue2.Location"
PROPERTIES = "org.freedesktop.DBus.Properties"

# GeoClue authorises applications by desktop file name: Waydroid.desktop
DESKTOP_ID = "Waydroid"
ACCURACY_EXACT = 8
LEASE_S = 90        # LocationBridge.java renews every 30 s


class LocationManager:
    def __init__(self, send):
        """send(latitude, longitude, accuracy, altitude, speed, heading):
        accuracy in metres; altitude, speed (m/s) and heading (degrees) are
        None when unknown."""
        self.send = send
        self.client = None
        self.match = None
        self.lease = 0
        self.failed = False

    # Called from the binder thread
    def request(self, active):
        GLib.idle_add(self._request, bool(active))

    def close(self):
        GLib.idle_add(self._stop)

    def _request(self, active):
        if self.lease:
            GLib.source_remove(self.lease)
            self.lease = 0
        if not active:
            self._stop()
            return False
        self.lease = GLib.timeout_add_seconds(LEASE_S, self._expired)
        if self.client is None:
            self._start()
        return False

    def _expired(self):
        self.lease = 0
        logging.info("Location: Android stopped asking, positioning stopped")
        self._stop()
        return False

    def _start(self):
        try:
            bus = dbus.SystemBus()
            manager = dbus.Interface(bus.get_object(GEOCLUE, MANAGER_PATH), MANAGER_IFACE)
            path = manager.GetClient()
            client = bus.get_object(GEOCLUE, path)
            properties = dbus.Interface(client, PROPERTIES)
            properties.Set(CLIENT_IFACE, "DesktopId", DESKTOP_ID)
            properties.Set(CLIENT_IFACE, "RequestedAccuracyLevel", dbus.UInt32(ACCURACY_EXACT))
            self.match = bus.add_signal_receiver(
                self._updated, signal_name="LocationUpdated", dbus_interface=CLIENT_IFACE,
                bus_name=GEOCLUE, path=path)
            dbus.Interface(client, CLIENT_IFACE).Start()
            self.client = client
            self.failed = False
            logging.info("Location: positioning started for Android (GeoClue)")
        except dbus.DBusException as e:
            if self.match:
                self.match.remove()
                self.match = None
            if not self.failed:     # once, not at every renewal
                logging.warning("Location: GeoClue refused or is missing: %s", e.get_dbus_message())
            self.failed = True

    def _stop(self):
        if self.match:
            self.match.remove()
            self.match = None
        client, self.client = self.client, None
        if client is not None:
            try:
                dbus.Interface(client, CLIENT_IFACE).Stop()
                bus = dbus.SystemBus()
                dbus.Interface(bus.get_object(GEOCLUE, MANAGER_PATH), MANAGER_IFACE).DeleteClient(
                    client.object_path)
            except dbus.DBusException as e:
                logging.debug("Location: %s", e.get_dbus_message())
        return False

    def _updated(self, old, new):
        if self.client is None:
            return
        try:
            location = dbus.Interface(dbus.SystemBus().get_object(GEOCLUE, new), PROPERTIES).GetAll(
                LOCATION_IFACE)
            latitude = float(location["Latitude"])
            longitude = float(location["Longitude"])
            accuracy = float(location.get("Accuracy", 0))
        except (dbus.DBusException, KeyError, ValueError) as e:
            logging.debug("Location: unreadable fix: %s", e)
            return
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return

        def known(key, lowest):
            value = float(location.get(key, lowest - 1))
            return value if value >= lowest else None

        # GeoClue: altitude is -DBL_MAX, speed and heading are -1 when unknown
        self.send(latitude, longitude, accuracy, known("Altitude", -1000.0),
                  known("Speed", 0.0), known("Heading", 0.0))
