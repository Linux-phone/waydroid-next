# SPDX-License-Identifier: GPL-3.0-or-later
"""Share host XDG folders with Android (container side, runs as root).

Each folder is exposed through bindfs in a root-only staging directory, then
bind-mounted by LXC over /data/media/0/<Name>. bindfs presents every file as
media_rw (the owner Android expects under /data/media) and stores the files
Android creates as the host user, so both sides can read and write.
"""
import json
import logging
import os
import stat
from shutil import which

import tools.config
import tools.helpers.mount
import tools.helpers.run
from tools.helpers.appsupport import ANDROID_FOLDER_NAMES

MEDIA_RW = 1023  # AID_MEDIA_RW


def staging_dir():
    return os.path.join(tools.config.defaults["work"], "shared")


def _validated(session, android_name, host_path):
    """Resolved host path if the user may share it, else None."""
    if android_name not in ANDROID_FOLDER_NAMES:
        logging.warning(f"Shared folders: unknown Android folder '{android_name}'")
        return None
    if any(c in host_path for c in "\n\r") or not os.path.isabs(host_path):
        logging.warning(f"Shared folders: invalid path {host_path!r}")
        return None
    path = os.path.realpath(host_path)
    try:
        st = os.stat(path)
    except OSError as e:
        logging.warning(f"Shared folders: {path}: {e}")
        return None
    if not stat.S_ISDIR(st.st_mode) or str(st.st_uid) != session["user_id"]:
        logging.warning(f"Shared folders: {path} is not a directory owned by the session user")
        return None
    return path


def umount(args):
    """Unmount every staging mount (also cleans up after a crash)."""
    if os.path.isdir(staging_dir()):
        tools.helpers.mount.umount_all(args, staging_dir())


def mount(args, session):
    """Mount the folders requested by the session.

    Returns a list of (staging path, path inside the container rootfs) to
    bind with LXC.
    """
    try:
        requested = json.loads(session.get("shared_folders") or "{}")
    except ValueError:
        logging.warning("Shared folders: invalid list from the session")
        return []
    if not requested:
        return []
    if not which("bindfs"):
        logging.warning("Shared folders: bindfs is not installed, not sharing " + ", ".join(requested))
        return []

    media = os.path.join(session["waydroid_data"], "media", "0")
    if not os.path.isdir(media):
        # Created by Android on first boot; do not create it ourselves.
        logging.info("Shared folders: Android storage not set up yet, sharing starts with the next session")
        return []

    umount(args)
    os.makedirs(staging_dir(), mode=0o700, exist_ok=True)
    os.chmod(staging_dir(), 0o700)

    entries = []
    for android_name, host_path in sorted(requested.items()):
        path = _validated(session, android_name, host_path)
        if path is None:
            continue

        target = os.path.join(media, android_name)
        if not os.path.isdir(target):
            os.mkdir(target, 0o770)
            os.chown(target, MEDIA_RW, MEDIA_RW)

        stage = os.path.join(staging_dir(), android_name)
        os.makedirs(stage, mode=0o700, exist_ok=True)
        command = ["bindfs",
                   f"--force-user={MEDIA_RW}", f"--force-group={MEDIA_RW}",
                   "--perms=u=rwD:g=rwD:o=",
                   f"--create-for-user={session['user_id']}",
                   f"--create-for-group={session['group_id']}",
                   "--create-with-perms=u=rwD:g=rD:o=rD",
                   "--chown-ignore", "--chgrp-ignore", "--chmod-ignore",
                   "-o", "allow_other",
                   path, stage]
        if tools.helpers.run.user(args, command, check=False) != 0:
            logging.warning(f"Shared folders: bindfs failed for {path}")
            continue
        logging.info(f"Sharing {path} as /sdcard/{android_name}")
        entries.append((stage, f"data/media/0/{android_name}"))
    return entries


def attach(args):
    """Make the shared folders visible to Android apps. Call once Android
    storage is mounted (user unlocked).

    vold exposes /data/media to MediaProvider through a non-recursive bind on
    /mnt/pass_through, so the mounts made at container start are hidden from
    it. Bind them again there; the mount propagates to MediaProvider.
    """
    if not os.path.isdir(staging_dir()):
        return
    names = sorted(n for n in os.listdir(staging_dir())
                   if n in ANDROID_FOLDER_NAMES and os.path.ismount(os.path.join(staging_dir(), n)))
    for name in names:
        source = f"/data/media/0/{name}"
        target = f"/mnt/pass_through/0/emulated/0/{name}"
        script = (f"grep -q ' {target} ' /proc/self/mountinfo || "
                  f"mount --bind {source} {target}")
        command = ["lxc-attach", "-P", tools.config.defaults["lxc"], "-n", "waydroid",
                   "--clear-env", "--", "/system/bin/sh", "-c", script]
        if tools.helpers.run.user(args, command, check=False) == 0:
            logging.info(f"Shared folder {name} visible to Android apps")
        else:
            logging.warning(f"Shared folders: could not expose {name} to Android apps")
