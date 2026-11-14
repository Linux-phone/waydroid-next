# SPDX-License-Identifier: GPL-3.0-or-later
#
# Host contacts shown in Android, read-only.
#
# Plasma Mobile's Phonebook (and KDE Connect) store contacts through KPeople's
# vCard backend: one .vcf file per contact under ~/.local/share/kpeoplevcard,
# possibly in sub-directories. This module parses them and watches the folders;
# the companion app pulls the list (IHostBridge.getContacts) and mirrors it in
# Android's contacts provider under its own "Linux" account.
import base64
import hashlib
import logging
import os
import quopri

import tools.helpers.appsupport
from gi.repository import Gio, GLib

# Android ContactsContract.CommonDataKinds constants
PHONE_HOME, PHONE_MOBILE, PHONE_WORK, PHONE_FAX_WORK, PHONE_FAX_HOME = 1, 2, 3, 4, 5
PHONE_PAGER, PHONE_OTHER, PHONE_CUSTOM = 6, 7, 0
EMAIL_HOME, EMAIL_WORK, EMAIL_OTHER = 1, 2, 3

MAX_PHOTO_BYTES = 2 * 1024 * 1024
PHOTO_SIZE = 512


class Contact:
    def __init__(self, uid, version):
        self.uid = uid
        self.version = version
        self.display_name = ""
        self.given_name = ""
        self.family_name = ""
        self.organization = ""
        self.phones = []    # (number, android type, label)
        self.emails = []    # (address, android type, label)
        self.photo = None   # raw image bytes


def _unescape(value):
    out, i = [], 0
    while i < len(value):
        c = value[i]
        if c == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _split_unescaped(value, sep):
    parts, cur, i = [], [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            cur.append(value[i:i + 2])
            i += 2
            continue
        if value[i] == sep:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(value[i])
        i += 1
    parts.append("".join(cur))
    return parts


def _properties(text):
    """(NAME, {PARAM: [values]}, value) for each line of a vCard."""
    lines = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if lines and lines[-1].endswith("=") and "QUOTED-PRINTABLE" in lines[-1].split(":", 1)[0].upper():
            lines[-1] = lines[-1][:-1] + raw  # quoted-printable soft line break
        elif raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]          # folded line
        elif raw:
            lines.append(raw)
    for line in lines:
        head, sep, value = line.partition(":")
        if not sep:
            continue
        parts = _split_unescaped(head, ";")
        name = parts[0].split(".")[-1].upper()   # drop "item1." groups
        params = {}
        for part in parts[1:]:
            key, eq, val = part.partition("=")
            if not eq:                   # vCard 2.1: TEL;CELL:...
                key, val = "TYPE", key
            for v in val.strip('"').split(","):
                params.setdefault(key.upper(), []).append(v.strip('"').lower())
        yield name, params, value


def _decoded(params, value):
    """Value with vCard 2.1 quoted-printable encoding undone."""
    if "quoted-printable" not in params.get("ENCODING", []):
        return value
    charset = (params.get("CHARSET") or ["utf-8"])[0]
    try:
        return quopri.decodestring(value.encode("ascii", "replace")).decode(charset, "replace")
    except LookupError:
        return quopri.decodestring(value.encode("ascii", "replace")).decode("utf-8", "replace")


def _types(params):
    return set(params.get("TYPE", []))


def _phone_type(types):
    if "fax" in types:
        return PHONE_FAX_HOME if "home" in types else PHONE_FAX_WORK
    if "cell" in types or "mobile" in types:
        return PHONE_MOBILE
    if "pager" in types:
        return PHONE_PAGER
    if "work" in types:
        return PHONE_WORK
    if "home" in types:
        return PHONE_HOME
    return PHONE_OTHER


def _email_type(types):
    if "work" in types:
        return EMAIL_WORK
    if "home" in types:
        return EMAIL_HOME
    return EMAIL_OTHER


def _photo(params, value):
    try:
        if value.startswith("data:"):                       # vCard 4
            header, _, data = value.partition(",")
            if ";base64" not in header:
                return None
            return base64.b64decode(data, validate=False)
        encoding = params.get("ENCODING", [])
        if "b" in encoding or "base64" in encoding:         # vCard 3 / 2.1
            return base64.b64decode(value, validate=False)
    except (ValueError, TypeError):
        pass
    return None                                             # URL: not fetched


def parse_vcard(text, uid_fallback):
    version = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
    contact = Contact(uid_fallback, version)
    for name, params, value in _properties(text):
        if name != "PHOTO":
            value = _decoded(params, value)
        if name == "UID" and value:
            contact.uid = _unescape(value)
        elif name == "FN":
            contact.display_name = _unescape(value)
        elif name == "N":
            fields = [_unescape(f) for f in _split_unescaped(value, ";")] + [""] * 5
            contact.family_name, contact.given_name = fields[0], fields[1]
        elif name == "ORG":
            contact.organization = _unescape(_split_unescaped(value, ";")[0])
        elif name == "TEL" and value:
            number = _unescape(value)
            if number.lower().startswith("tel:"):
                number = number[4:]
            contact.phones.append((number, _phone_type(_types(params)), ""))
        elif name == "EMAIL" and value:
            contact.emails.append((_unescape(value), _email_type(_types(params)), ""))
        elif name == "PHOTO" and contact.photo is None:
            photo = _photo(params, value)
            if photo and len(photo) <= MAX_PHOTO_BYTES:
                contact.photo = photo
    if not contact.display_name:
        contact.display_name = " ".join(p for p in (contact.given_name, contact.family_name) if p) \
            or contact.organization or (contact.phones[0][0] if contact.phones else "") \
            or (contact.emails[0][0] if contact.emails else "")
    return contact


def _small_jpeg(data):
    """Photo scaled down for Android (which makes its own thumbnails)."""
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        pixbuf = loader.get_pixbuf()
        w, h = pixbuf.get_width(), pixbuf.get_height()
        scale = min(1.0, PHOTO_SIZE / max(w, h))
        if scale < 1.0:
            pixbuf = pixbuf.scale_simple(max(1, int(w * scale)), max(1, int(h * scale)),
                                         GdkPixbuf.InterpType.BILINEAR)
        ok, buf = pixbuf.save_to_bufferv("jpeg", ["quality"], ["85"])
        return bytes(buf) if ok else None
    except Exception as e:
        logging.debug("Contacts: cannot convert photo: %s", e)
        return data if len(data) <= 256 * 1024 else None


class ContactsManager:
    """Reads the vCard folders and tells the companion app when they change."""

    def __init__(self, on_changed):
        self.on_changed = on_changed
        self.monitors = {}
        self.pending = 0
        self.contacts = {}
        self.photos = {}
        self.dirs = []
        self.reload()

    def _source_dirs(self):
        cfg = tools.helpers.appsupport.load()
        if not cfg.getboolean("contacts", "enabled", fallback=True):
            return []
        sources = tools.helpers.appsupport.get_list(cfg, "contacts", "sources")
        return [os.path.expanduser(s) for s in sources]

    def reload(self):
        self.dirs = self._source_dirs()
        contacts = {}
        watched = set()
        for top in self.dirs:
            if not os.path.isdir(top):
                continue
            for root, _subdirs, files in os.walk(top):
                watched.add(root)
                for name in files:
                    # Phonebook writes .vcard, KDE Connect .vcf
                    if not name.lower().endswith((".vcf", ".vcard")):
                        continue
                    path = os.path.join(root, name)
                    try:
                        with open(path, encoding="utf-8", errors="replace") as f:
                            text = f.read()
                    except OSError:
                        continue
                    # One file may hold several cards
                    for n, card in enumerate(text.split("END:VCARD")):
                        if "BEGIN:VCARD" not in card.upper():
                            continue
                        c = parse_vcard(card + "END:VCARD", f"{path}#{n}")
                        if c.display_name:
                            contacts[c.uid] = c
        self.contacts = contacts
        self.photos = {}
        self._watch(watched)
        logging.info("Contacts: %d host contacts from %s", len(contacts), ", ".join(self.dirs) or "nowhere")

    def _watch(self, paths):
        for path in list(self.monitors):
            if path not in paths:
                self.monitors.pop(path).cancel()
        for path in paths:
            if path in self.monitors:
                continue
            try:
                monitor = Gio.File.new_for_path(path).monitor_directory(Gio.FileMonitorFlags.NONE, None)
            except GLib.Error as e:
                logging.debug("Contacts: cannot watch %s: %s", path, e.message)
                continue
            monitor.connect("changed", self._on_file_changed)
            self.monitors[path] = monitor
        # Also watch for the source folders being created later
        for top in self.dirs:
            parent = os.path.dirname(top.rstrip("/"))
            if not os.path.isdir(top) and os.path.isdir(parent) and parent not in self.monitors:
                monitor = Gio.File.new_for_path(parent).monitor_directory(Gio.FileMonitorFlags.NONE, None)
                monitor.connect("changed", self._on_file_changed)
                self.monitors[parent] = monitor

    def _on_file_changed(self, *args):
        # Editors write several events per save: settle first
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add_seconds(2, self._settled)

    def _settled(self):
        self.pending = 0
        before = {uid: c.version for uid, c in self.contacts.items()}
        self.reload()
        if before != {uid: c.version for uid, c in self.contacts.items()}:
            self.on_changed()
        return GLib.SOURCE_REMOVE

    def list(self):
        return sorted(self.contacts.values(), key=lambda c: c.display_name.lower())

    def photo_base64(self, uid):
        contact = self.contacts.get(uid)
        if not contact or not contact.photo:
            return ""
        if uid not in self.photos:
            small = _small_jpeg(contact.photo)
            self.photos[uid] = base64.b64encode(small).decode() if small else ""
        return self.photos[uid]

    def close(self):
        for monitor in self.monitors.values():
            monitor.cancel()
        self.monitors = {}
