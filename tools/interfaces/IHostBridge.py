# SPDX-License-Identifier: GPL-3.0-or-later
#
# Host side of the bridge used by the Android companion app (id.waydro.bridge).
# The host registers this service on Android's service manager; the companion
# app looks it up and hands over a callback binder for the reverse direction.
#
# The wire format is hand-written on both sides (see HostBridge.java):
# keep the transaction codes and field order in sync.
import gbinder
import logging
from tools import helpers
from gi.repository import GLib

INTERFACE = "id.waydro.bridge.IHostBridge"
SERVICE_NAME = "waydroidbridge"

TRANSACTION_ping = 1
TRANSACTION_updatePlayer = 2
TRANSACTION_removePlayer = 3
TRANSACTION_openUri = 4
TRANSACTION_getLinkSchemes = 5
TRANSACTION_getContacts = 6
TRANSACTION_getContactPhoto = 7
TRANSACTION_updateHandlers = 8
TRANSACTION_getSetting = 9
TRANSACTION_setLocationRequest = 10

# openUri results (OpenOnHostActivity.java)
OPEN_OK = 0
OPEN_REFUSED = 1    # scheme not allowed, or links kept in Android
OPEN_FAILED = 2     # no host application for it

CALLBACK_INTERFACE = "id.waydro.bridge.IBridgeCallback"
TRANSACTION_onPong = 1
TRANSACTION_mediaCommand = 2
TRANSACTION_contactsChanged = 3
TRANSACTION_openInApp = 4
TRANSACTION_settingsChanged = 5
TRANSACTION_locationUpdate = 6

# Media commands sent to the app (MediaBridge.java)
MEDIA_PLAY = 1
MEDIA_PAUSE = 2
MEDIA_PLAY_PAUSE = 3
MEDIA_STOP = 4
MEDIA_NEXT = 5
MEDIA_PREVIOUS = 6
MEDIA_SEEK_TO = 7  # argument: position in milliseconds

GBINDER_TX_FLAG_ONEWAY = 1


class PlayerState:
    """One Android media session, as sent by the app."""
    def __init__(self, reader):
        self.id = reader.read_string16() or ""
        self.package = reader.read_string16() or ""
        self.app_name = reader.read_string16() or self.package
        self.title = reader.read_string16() or ""
        self.artist = reader.read_string16() or ""
        self.album = reader.read_string16() or ""
        self.duration_ms = reader.read_int64()[1]
        self.state = reader.read_int32()[1]
        self.position_ms = reader.read_int64()[1]
        # SystemClock.elapsedRealtime() of the update: the container shares the
        # host kernel, so this is the host's CLOCK_BOOTTIME in milliseconds.
        self.update_time_ms = reader.read_int64()[1]
        self.speed = reader.read_float()[1]
        self.actions = reader.read_int64()[1]
        self.art_changed = reader.read_int32()[1] != 0
        # Encoded image (JPEG), or None when the session has no artwork
        self.art = reader.read_byte_array() if self.art_changed else None


class IBridgeCallback:
    def __init__(self, remote):
        self.remote = remote
        self.client = gbinder.Client(remote, CALLBACK_INTERFACE)

    def addDeathHandler(self, handler):
        def local_handler(*args):
            handler(self)
        self.remote.add_death_handler(local_handler)

    def _send_oneway(self, code, request, what):
        def on_sent(reply, status):
            # One-way call: status only says whether the app's process took it.
            if status:
                logging.warning("%s: %s not delivered: %s", SERVICE_NAME, what, status)

        self.client.transact(code, GBINDER_TX_FLAG_ONEWAY, request,
                             on_sent, lambda *args: None)

    def onPong(self, message):
        request = self.client.new_request()
        request.append_string16(message)
        self._send_oneway(TRANSACTION_onPong, request, "onPong")

    def contactsChanged(self):
        request = self.client.new_request()
        self._send_oneway(TRANSACTION_contactsChanged, request, "contactsChanged")

    def settingsChanged(self):
        """A host value of getSetting() changed (HostSettings.java)."""
        request = self.client.new_request()
        self._send_oneway(TRANSACTION_settingsChanged, request, "settingsChanged")

    def locationUpdate(self, latitude, longitude, accuracy, altitude, speed, heading):
        """One host fix (LocationBridge.java). flags: 1 altitude, 2 speed, 4 heading."""
        request = self.client.new_request()
        request.append_double(latitude)
        request.append_double(longitude)
        request.append_double(accuracy)
        flags = 0
        for bit, value in ((1, altitude), (2, speed), (4, heading)):
            if value is not None:
                flags |= bit
        request.append_int32(flags)
        request.append_double(altitude or 0.0)
        request.append_double(speed or 0.0)
        request.append_double(heading or 0.0)
        self._send_oneway(TRANSACTION_locationUpdate, request, "locationUpdate")

    def openInApp(self, package, uri, mime_type):
        """uri: an Android URI, or a path under /storage/emulated/0."""
        request = self.client.new_request()
        request.append_string16(package)
        request.append_string16(uri)
        request.append_string16(mime_type)
        self._send_oneway(TRANSACTION_openInApp, request, "openInApp")

    def mediaCommand(self, player_id, command, argument=0):
        request = self.client.new_request()
        request.append_string16(player_id)
        request.append_int32(command)
        request.append_int64(argument)
        self._send_oneway(TRANSACTION_mediaCommand, request, "mediaCommand")


def add_service(args, ping, updatePlayer, removePlayer, openUri, getLinkSchemes,
                getContacts, getContactPhoto, updateHandlers, getSetting, setLocationRequest):
    helpers.drivers.loadBinderNodes(args)
    try:
        serviceManager = gbinder.ServiceManager("/dev/" + args.BINDER_DRIVER, args.SERVICE_MANAGER_PROTOCOL, args.BINDER_PROTOCOL)
    except TypeError:
        serviceManager = gbinder.ServiceManager("/dev/" + args.BINDER_DRIVER)

    def response_handler(req, code, flags):
        logging.debug("{}: Received transaction: {}".format(SERVICE_NAME, code))
        reader = req.init_reader()
        local_response = response.new_reply()
        if code == TRANSACTION_ping:
            message = reader.read_string16()
            remote = reader.read_object()
            callback = IBridgeCallback(remote) if remote else None
            answer = ping(message, callback)
            local_response.append_int32(0)
            local_response.append_string16(answer)
        elif code == TRANSACTION_updatePlayer:
            updatePlayer(PlayerState(reader))
            local_response.append_int32(0)
        elif code == TRANSACTION_removePlayer:
            removePlayer(reader.read_string16() or "")
            local_response.append_int32(0)
        elif code == TRANSACTION_openUri:
            uri = reader.read_string16() or ""
            package = reader.read_string16() or ""
            result = openUri(uri, package)
            local_response.append_int32(0)
            local_response.append_int32(result)
        elif code == TRANSACTION_getLinkSchemes:
            local_response.append_int32(0)
            local_response.append_string16(" ".join(sorted(getLinkSchemes())))
        elif code == TRANSACTION_getContacts:
            # See ContactsSync.java for the reading side
            contacts = getContacts()
            local_response.append_int32(0)
            local_response.append_int32(len(contacts))
            for c in contacts:
                for value in (c.uid, c.version, c.display_name, c.given_name,
                              c.family_name, c.organization):
                    local_response.append_string16(value)
                local_response.append_int32(1 if c.photo else 0)
                for items in (c.phones, c.emails):
                    local_response.append_int32(len(items))
                    for value, kind, label in items:
                        local_response.append_string16(value)
                        local_response.append_int32(kind)
                        local_response.append_string16(label)
        elif code == TRANSACTION_updateHandlers:
            handlers = {}
            for _ in range(max(0, reader.read_int32()[1])):
                package = reader.read_string16() or ""
                handlers[package] = [reader.read_string16() or ""
                                     for _ in range(max(0, reader.read_int32()[1]))]
            updateHandlers(handlers)
            local_response.append_int32(0)
        elif code == TRANSACTION_getSetting:
            # Host values Android follows (HostSettings.java); unknown key: ""
            local_response.append_int32(0)
            local_response.append_string16(getSetting(reader.read_string16() or ""))
        elif code == TRANSACTION_setLocationRequest:
            # 1 while an Android app wants the position; renewed, see location_manager.py
            setLocationRequest(reader.read_int32()[1] != 0)
            local_response.append_int32(0)
        elif code == TRANSACTION_getContactPhoto:
            uid = reader.read_string16() or ""
            local_response.append_int32(0)
            # base64: this python-gbinder cannot write byte arrays
            local_response.append_string16(getContactPhoto(uid))
        else:
            return local_response, -99999 # Some error unknown to binder to force a RemoteException

        return local_response, 0

    def binder_presence():
        if serviceManager.is_present():
            status = serviceManager.add_service_sync(SERVICE_NAME, response)

            if status:
                logging.error("Failed to add service {}: {}".format(
                    SERVICE_NAME, status))
                args.bridgeLoop.quit()

    response = serviceManager.new_local_object(INTERFACE, response_handler)
    args.bridgeLoop = GLib.MainLoop()
    binder_presence()
    status = serviceManager.add_presence_handler(binder_presence)
    if status:
        args.bridgeLoop.run()
        serviceManager.remove_handler(status)
        del serviceManager
    else:
        logging.error("Failed to add presence handler: {}".format(status))
