# SPDX-License-Identifier: GPL-3.0-or-later
#
# Exposes Android media sessions as MPRIS players on the session bus.
# The companion app (MediaBridge.java) reports each MediaSession through the
# bridge service; commands from the desktop go back through the app's callback.
import logging
import os
import re
import subprocess
import sys
import time
import dbus
import dbus.service
import tools.config
import tools.helpers.ipc
from tools.interfaces import IHostBridge

MPRIS_PATH = "/org/mpris/MediaPlayer2"
ROOT_IFACE = "org.mpris.MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
PROPS_IFACE = "org.freedesktop.DBus.Properties"

# android.media.session.PlaybackState
STATE_STOPPED = 1
STATE_PAUSED = 2
STATE_PLAYING = 3
PLAYING_LIKE_STATES = {STATE_PLAYING, 4, 5, 6, 8, 9, 10}  # ff, rew, buffering, connecting, skipping

ACTION_STOP = 1 << 0
ACTION_PAUSE = 1 << 1
ACTION_PLAY = 1 << 2
ACTION_SKIP_TO_PREVIOUS = 1 << 4
ACTION_SKIP_TO_NEXT = 1 << 5
ACTION_SEEK_TO = 1 << 8
ACTION_PLAY_PAUSE = 1 << 9

# A reported position this far from the extrapolated one is a seek
SEEK_TOLERANCE_MS = 1500


def boottime_ms():
    return int(time.clock_gettime(time.CLOCK_BOOTTIME) * 1000)


def bus_name_element(text):
    element = re.sub(r"[^A-Za-z0-9_]", "_", text)
    return element if element and not element[0].isdigit() else "_" + element


class MprisPlayer(dbus.service.Object):
    def __init__(self, manager, state, bus_name):
        self.manager = manager
        self.id = state.id
        self.package = state.package
        self.app_name = state.app_name
        self.state = None
        self.track_number = 0
        self.art_path = None
        self.art_generation = 0
        # One private connection per player: MPRIS fixes the object path, so two
        # players cannot share a connection.
        self.bus = dbus.SessionBus(private=True)
        dbus.service.Object.__init__(self, self.bus, MPRIS_PATH)
        self.bus_name = bus_name
        self.name = dbus.service.BusName(bus_name, self.bus, do_not_queue=True)
        self.update(state)

    def close(self):
        self.remove_from_connection()
        # Release the name while the connection is still open
        self.name = None
        self.bus.close()
        self._remove_art()

    # --- state coming from Android -------------------------------------

    def update(self, state):
        old = self.state
        if old is not None and not state.art_changed:
            state.art = old.art
        self.state = state

        if state.art_changed:
            self._store_art(state.art)

        if old is None:
            return

        changed = {}
        if self._status(old) != self._status(state):
            changed["PlaybackStatus"] = self._status(state)
        if old.speed != state.speed:
            changed["Rate"] = self._rate()
        if (old.title, old.artist, old.album, old.duration_ms) != \
                (state.title, state.artist, state.album, state.duration_ms):
            self.track_number += 1
            changed["Metadata"] = self._metadata()
        elif state.art_changed:
            changed["Metadata"] = self._metadata()
        if old.actions != state.actions:
            changed.update({key: self._get(PLAYER_IFACE, key) for key in
                            ("CanPlay", "CanPause", "CanGoNext", "CanGoPrevious", "CanSeek")})
        if changed:
            self.PropertiesChanged(PLAYER_IFACE, changed, [])

        if "Metadata" not in changed and \
                abs(self._position_ms(old, state.update_time_ms) - state.position_ms) > SEEK_TOLERANCE_MS:
            self.Seeked(dbus.Int64(state.position_ms * 1000))

    def _store_art(self, art):
        self._remove_art()
        if not art:
            return
        self.art_generation += 1
        directory = os.path.join(self.manager.runtime_dir, "waydroid-mpris")
        os.makedirs(directory, mode=0o700, exist_ok=True)
        # A new file name for each image, so clients do not show a cached one
        path = os.path.join(directory, "{}-{}.jpg".format(bus_name_element(self.id), self.art_generation))
        try:
            with open(path, "wb") as handle:
                handle.write(bytes(art))
            self.art_path = path
        except OSError as e:
            logging.warning("MPRIS: could not store artwork: %s", e)

    def _remove_art(self):
        if self.art_path:
            try:
                os.unlink(self.art_path)
            except OSError:
                pass
            self.art_path = None

    # --- derived values ------------------------------------------------

    @staticmethod
    def _status(state):
        if state.state == STATE_PAUSED:
            return "Paused"
        if state.state in PLAYING_LIKE_STATES:
            return "Playing"
        return "Stopped"

    @staticmethod
    def _position_ms(state, now_ms):
        position = state.position_ms
        if state.state in PLAYING_LIKE_STATES and state.update_time_ms > 0:
            position += int((now_ms - state.update_time_ms) * state.speed)
        if state.duration_ms > 0:
            position = min(position, state.duration_ms)
        return max(position, 0)

    def _rate(self):
        return dbus.Double(self.state.speed if self.state.speed > 0 else 1.0)

    def _can(self, *actions):
        return dbus.Boolean(any(self.state.actions & action for action in actions))

    def _metadata(self):
        state = self.state
        metadata = {
            "mpris:trackid": dbus.ObjectPath("/id/waydro/track/{}/{}".format(
                bus_name_element(self.id), self.track_number)),
        }
        if state.duration_ms > 0:
            metadata["mpris:length"] = dbus.Int64(state.duration_ms * 1000)
        if state.title:
            metadata["xesam:title"] = dbus.String(state.title)
        if state.artist:
            metadata["xesam:artist"] = dbus.Array([state.artist], signature="s")
        if state.album:
            metadata["xesam:album"] = dbus.String(state.album)
        if self.art_path:
            metadata["mpris:artUrl"] = dbus.String("file://" + self.art_path)
        return dbus.Dictionary(metadata, signature="sv")

    def _get(self, interface, prop):
        if interface == ROOT_IFACE:
            return {
                "CanQuit": dbus.Boolean(False),
                "CanRaise": dbus.Boolean(True),
                "HasTrackList": dbus.Boolean(False),
                "Identity": dbus.String(self.app_name),
                "DesktopEntry": dbus.String("waydroid." + self.package),
                "SupportedUriSchemes": dbus.Array([], signature="s"),
                "SupportedMimeTypes": dbus.Array([], signature="s"),
            }[prop]
        if interface == PLAYER_IFACE:
            if prop == "Position":
                return dbus.Int64(self._position_ms(self.state, boottime_ms()) * 1000)
            return {
                "PlaybackStatus": lambda: dbus.String(self._status(self.state)),
                "LoopStatus": lambda: dbus.String("None"),
                "Shuffle": lambda: dbus.Boolean(False),
                "Rate": self._rate,
                "MinimumRate": lambda: dbus.Double(1.0),
                "MaximumRate": lambda: dbus.Double(1.0),
                "Metadata": self._metadata,
                "Volume": lambda: dbus.Double(1.0),
                "CanGoNext": lambda: self._can(ACTION_SKIP_TO_NEXT),
                "CanGoPrevious": lambda: self._can(ACTION_SKIP_TO_PREVIOUS),
                "CanPlay": lambda: self._can(ACTION_PLAY, ACTION_PLAY_PAUSE),
                "CanPause": lambda: self._can(ACTION_PAUSE, ACTION_PLAY_PAUSE),
                "CanSeek": lambda: self._can(ACTION_SEEK_TO),
                "CanControl": lambda: dbus.Boolean(True),
            }[prop]()
        raise dbus.exceptions.DBusException(
            "Unknown interface " + interface, name="org.freedesktop.DBus.Error.UnknownInterface")

    # --- org.freedesktop.DBus.Properties --------------------------------

    @dbus.service.method(PROPS_IFACE, in_signature="ss", out_signature="v")
    def Get(self, interface, prop):
        try:
            return self._get(interface, prop)
        except KeyError:
            raise dbus.exceptions.DBusException(
                "Unknown property " + prop, name="org.freedesktop.DBus.Error.UnknownProperty")

    @dbus.service.method(PROPS_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        names = {
            ROOT_IFACE: ("CanQuit", "CanRaise", "HasTrackList", "Identity", "DesktopEntry",
                         "SupportedUriSchemes", "SupportedMimeTypes"),
            PLAYER_IFACE: ("PlaybackStatus", "LoopStatus", "Shuffle", "Rate", "MinimumRate",
                           "MaximumRate", "Metadata", "Volume", "Position", "CanGoNext",
                           "CanGoPrevious", "CanPlay", "CanPause", "CanSeek", "CanControl"),
        }.get(interface, ())
        return dbus.Dictionary({name: self._get(interface, name) for name in names}, signature="sv")

    @dbus.service.method(PROPS_IFACE, in_signature="ssv")
    def Set(self, interface, prop, value):
        # Volume, LoopStatus, Shuffle and Rate are not forwarded to Android yet.
        raise dbus.exceptions.DBusException(
            "Property " + prop + " is read-only", name="org.freedesktop.DBus.Error.PropertyReadOnly")

    @dbus.service.signal(PROPS_IFACE, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass

    # --- org.mpris.MediaPlayer2 ----------------------------------------

    @dbus.service.method(ROOT_IFACE)
    def Raise(self):
        self.manager.raise_app(self.package)

    @dbus.service.method(ROOT_IFACE)
    def Quit(self):
        pass

    # --- org.mpris.MediaPlayer2.Player ---------------------------------

    @dbus.service.method(PLAYER_IFACE)
    def Play(self):
        self.manager.command(self.id, IHostBridge.MEDIA_PLAY)

    @dbus.service.method(PLAYER_IFACE)
    def Pause(self):
        self.manager.command(self.id, IHostBridge.MEDIA_PAUSE)

    @dbus.service.method(PLAYER_IFACE)
    def PlayPause(self):
        self.manager.command(self.id, IHostBridge.MEDIA_PLAY_PAUSE)

    @dbus.service.method(PLAYER_IFACE)
    def Stop(self):
        self.manager.command(self.id, IHostBridge.MEDIA_STOP)

    @dbus.service.method(PLAYER_IFACE)
    def Next(self):
        self.manager.command(self.id, IHostBridge.MEDIA_NEXT)

    @dbus.service.method(PLAYER_IFACE)
    def Previous(self):
        self.manager.command(self.id, IHostBridge.MEDIA_PREVIOUS)

    @dbus.service.method(PLAYER_IFACE, in_signature="x")
    def Seek(self, offset_us):
        target = self._position_ms(self.state, boottime_ms()) + int(offset_us) // 1000
        if self.state.duration_ms > 0 and target > self.state.duration_ms:
            # The MPRIS spec says seeking past the end behaves like Next
            self.Next()
            return
        self.manager.command(self.id, IHostBridge.MEDIA_SEEK_TO, max(target, 0))

    @dbus.service.method(PLAYER_IFACE, in_signature="ox")
    def SetPosition(self, track_id, position_us):
        if str(track_id) != str(self._metadata()["mpris:trackid"]):
            return  # stale request, ignored as the spec requires
        position_ms = int(position_us) // 1000
        if position_ms < 0 or (self.state.duration_ms > 0 and position_ms > self.state.duration_ms):
            return
        self.manager.command(self.id, IHostBridge.MEDIA_SEEK_TO, position_ms)

    @dbus.service.method(PLAYER_IFACE, in_signature="s")
    def OpenUri(self, uri):
        raise dbus.exceptions.DBusException(
            "OpenUri is not supported", name="org.freedesktop.DBus.Error.NotSupported")

    @dbus.service.signal(PLAYER_IFACE, signature="x")
    def Seeked(self, position_us):
        pass


# The manager of the running session, for has_player()
_current = None


def has_player(package):
    """Whether an Android app currently has a media session shown as MPRIS."""
    manager = _current
    if manager is None:
        return False
    return any(player.package == package for player in list(manager.players.values()))


class MprisManager:
    def __init__(self, session, get_callback):
        global _current
        self.runtime_dir = session["xdg_runtime_dir"]
        self.get_callback = get_callback
        self.players = {}
        _current = self

    def update(self, state):
        player = self.players.get(state.id)
        if player:
            player.update(state)
            return
        try:
            player = MprisPlayer(self, state, self._free_bus_name(state.package))
        except dbus.DBusException as e:
            logging.warning("MPRIS: cannot publish player for %s: %s", state.package, e)
            return
        self.players[state.id] = player
        logging.info("MPRIS: published %s for %s", player.bus_name, state.package)

    def remove(self, player_id):
        player = self.players.pop(player_id, None)
        if player:
            logging.info("MPRIS: removed player for %s", player.package)
            player.close()

    def remove_all(self):
        for player_id in list(self.players):
            self.remove(player_id)

    def _free_bus_name(self, package):
        base = "org.mpris.MediaPlayer2.waydroid_" + bus_name_element(package)
        used = {player.bus_name for player in self.players.values()}
        if base not in used:
            return base
        number = 2
        while "{}.instance{}".format(base, number) in used:
            number += 1
        return "{}.instance{}".format(base, number)

    def command(self, player_id, command, argument=0):
        callback = self.get_callback()
        if callback is None:
            logging.warning("MPRIS: companion app is not connected")
            return
        # A frozen container would only process the command once thawed
        try:
            tools.helpers.ipc.DBusContainerService().Unfreeze()
        except dbus.DBusException as e:
            logging.debug("MPRIS: unfreeze failed: %s", e)
        callback.mediaCommand(player_id, command, argument)

    def raise_app(self, package):
        waydroid = os.path.join(tools.config.tools_src, "waydroid.py")
        subprocess.Popen([sys.executable, waydroid, "app", "launch", package],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
