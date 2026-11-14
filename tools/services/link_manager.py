# SPDX-License-Identifier: GPL-3.0-or-later
#
# Links tapped in Android apps (http, mailto, tel...), opened with the host's
# default application. The companion app's OpenOnHostActivity receives them
# and calls IHostBridge.openUri; when the host refuses or cannot open one, the
# app hands it to an Android application instead.
import logging
from urllib.parse import urlsplit

import tools.helpers.appsupport
from tools.interfaces import IHostBridge
from gi.repository import Gio, GLib


def open_uri(uri, package):
    try:
        scheme = urlsplit(uri).scheme.lower()
    except ValueError:
        scheme = ""
    # Android apps choose these URIs: only let through what the user allowed,
    # never file: or the host's own internal schemes.
    if not scheme or scheme not in tools.helpers.appsupport.link_schemes():
        logging.info("Links: keeping %s link from %s in Android", scheme or "invalid", package)
        return IHostBridge.OPEN_REFUSED
    if Gio.AppInfo.get_default_for_uri_scheme(scheme) is None:
        logging.info("Links: no host application for %s: links", scheme)
        return IHostBridge.OPEN_FAILED
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
    except GLib.Error as e:
        logging.warning("Links: cannot open %s link from %s: %s", scheme, package, e.message)
        return IHostBridge.OPEN_FAILED
    logging.info("Links: opened %s link from %s on the host", scheme, package)
    return IHostBridge.OPEN_OK
