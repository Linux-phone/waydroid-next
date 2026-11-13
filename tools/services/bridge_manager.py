# SPDX-License-Identifier: GPL-3.0-or-later
#
# Entry point for the Android companion app (id.waydro.bridge).
# The app pings the host once it runs and hands over a callback binder; it then
# reports Android media sessions, which are published as MPRIS players.
import logging
import threading
import tools.config
from tools.interfaces import IHostBridge
from tools.services.mpris_manager import MprisManager

stopping = False

def start(args, session):

    # gbinder does not keep a callback proxy alive while an asynchronous
    # transaction is pending, so every proxy must stay referenced here.
    callbacks = []

    def current_callback():
        return callbacks[-1] if callbacks else None

    mpris = MprisManager(session, current_callback)

    def onCallbackDeath(callback):
        if callback in callbacks:
            callbacks.remove(callback)
        if not callbacks:
            # The app's process is gone, and its media sessions with it
            mpris.remove_all()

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

    def service_thread():
        while not stopping:
            IHostBridge.add_service(args, ping, updatePlayer, removePlayer)
        mpris.remove_all()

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
