# SPDX-License-Identifier: GPL-3.0-or-later
#
# Entry point for the Android companion app (id.waydro.bridge).
# The app pings the host once it runs and hands over a callback binder; it then
# reports Android media sessions, which are published as MPRIS players.
import logging
import threading
import tools.config
import tools.helpers.appsupport
from tools.interfaces import IHostBridge
from tools.services.mpris_manager import MprisManager
from tools.services import link_manager
from tools.services.contacts_manager import ContactsManager
from tools.services import app_handlers
from tools.services import host_settings
from tools.services.location_manager import LocationManager

stopping = False
_current_callback = lambda: None


def open_in_app(package, uri, mime_type):
    """Opens a URI or a file (Android path) in one Android app; False when the
    companion app is not connected."""
    callback = _current_callback()
    if not callback:
        return False
    callback.openInApp(package, uri, mime_type)
    return True

def start(args, session):

    # gbinder does not keep a callback proxy alive while an asynchronous
    # transaction is pending, so every proxy must stay referenced here.
    callbacks = []

    def current_callback():
        return callbacks[-1] if callbacks else None

    global _current_callback
    _current_callback = current_callback
    app_handlers.setup(session)
    mpris = MprisManager(session, current_callback)

    def contactsChanged():
        callback = current_callback()
        if callback:
            callback.contactsChanged()

    contacts = ContactsManager(contactsChanged)

    def onCallbackDeath(callback):
        if callback in callbacks:
            callbacks.remove(callback)
        if not callbacks:
            # The app's process is gone, and its media sessions with it
            mpris.remove_all()
            location.request(False)

    def ping(message, callback):
        logging.info("Bridge: ping from companion app: %s", message)
        if callback:
            callback.addDeathHandler(onCallbackDeath)
            callbacks.append(callback)
            callback.onPong("pong from waydroid " + tools.config.version)
        return "host " + session["user_name"]

    def updatePlayer(state):
        mpris.update(state)

    def removePlayer(player_id):
        mpris.remove(player_id)

    def openUri(uri, package):
        return link_manager.open_uri(uri, package)

    def getLinkSchemes():
        return tools.helpers.appsupport.link_schemes()

    def getContacts():
        return contacts.list()

    def getContactPhoto(uid):
        return contacts.photo_base64(uid)

    def updateHandlers(handlers):
        # Desktop files and the MIME cache: not on the binder thread
        threading.Thread(target=app_handlers.update, args=(handlers,), daemon=True).start()

    def getSetting(key):
        return host_settings.get(key)

    def settingsChanged():
        callback = current_callback()
        if callback:
            callback.settingsChanged()

    settings_watch = host_settings.watch(settingsChanged)

    def locationUpdate(*fix):
        callback = current_callback()
        if callback:
            callback.locationUpdate(*fix)

    location = LocationManager(locationUpdate)

    def setLocationRequest(active):
        location.request(active)

    def service_thread():
        while not stopping:
            IHostBridge.add_service(args, ping, updatePlayer, removePlayer, openUri, getLinkSchemes,
                                    getContacts, getContactPhoto, updateHandlers, getSetting,
                                    setLocationRequest)
        mpris.remove_all()
        contacts.close()
        location.close()
        if settings_watch:
            settings_watch.remove()

    global stopping
    stopping = False
    args.bridge_manager = threading.Thread(target=service_thread)
    args.bridge_manager.start()

def stop(args):
    global stopping
    stopping = True
    try:
        if args.bridgeLoop:
            args.bridgeLoop.quit()
    except AttributeError:
        logging.debug("Bridge service is not even started")
