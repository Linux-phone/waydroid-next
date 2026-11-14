# SPDX-License-Identifier: GPL-3.0-or-later
#
# Android forgets its notifications when the container stops, and apps post
# them again once Android has booted (unread mail, pending messages). Without
# this, every session start pops up notifications the user has already seen.
# The history remembers what was shown in earlier sessions; during the first
# minutes of a session an identical notification is not shown again.
import hashlib
import json
import logging
import os
import threading
import time

BOOT_WINDOW_S = 180         # reposts happen while Android boots
KEEP_S = 14 * 24 * 3600     # forget entries after two weeks
MAX_ENTRIES = 500


class NotificationHistory:
    def __init__(self, path):
        self.path = path
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.seen = {}
        try:
            with open(path) as f:
                self.seen = {k: float(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            pass

    @staticmethod
    def _key(package, summary, body):
        return hashlib.sha256("\0".join((package, summary, body)).encode()).hexdigest()[:32]

    def is_repost(self, package, summary, body):
        """True for a notification already shown in an earlier session,
        reposted while Android boots."""
        if time.monotonic() - self.started > BOOT_WINDOW_S:
            return False
        with self.lock:
            return self._key(package, summary, body) in self.seen

    def remember(self, package, summary, body):
        now = time.time()
        with self.lock:
            self.seen[self._key(package, summary, body)] = now
            recent = sorted(((t, k) for k, t in self.seen.items() if now - t < KEEP_S), reverse=True)
            self.seen = {k: t for t, k in recent[:MAX_ENTRIES]}
            data = dict(self.seen)
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except OSError as e:
            logging.debug("Cannot save notification history: %s", e)
