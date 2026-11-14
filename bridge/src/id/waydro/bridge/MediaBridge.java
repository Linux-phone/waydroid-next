// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSession;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.RemoteException;
import android.os.SystemClock;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Reports every active MediaSession to the host, which publishes it as an
 * MPRIS player, and applies the commands the host sends back.
 * Everything runs on one handler thread.
 */
final class MediaBridge implements MediaSessionManager.OnActiveSessionsChangedListener,
        HostBridge.MediaCommandListener {
    private static final String TAG = HostBridge.TAG;

    // Keep in sync with tools/interfaces/IHostBridge.py
    static final int MEDIA_PLAY = 1;
    static final int MEDIA_PAUSE = 2;
    static final int MEDIA_PLAY_PAUSE = 3;
    static final int MEDIA_STOP = 4;
    static final int MEDIA_NEXT = 5;
    static final int MEDIA_PREVIOUS = 6;
    static final int MEDIA_SEEK_TO = 7;

    private static final int ART_MAX_SIZE = 512;
    /** A position this far from the extrapolated one is reported as a seek. */
    private static final long SEEK_TOLERANCE_MS = 1000;

    private final Context context;
    private final MediaSessionManager sessionManager;
    private final Handler handler;
    private final Map<MediaSession.Token, Player> players = new HashMap<>();
    private HostBridge host;
    private boolean listening;

    MediaBridge(Context context) {
        this.context = context;
        this.sessionManager = context.getSystemService(MediaSessionManager.class);
        HandlerThread thread = new HandlerThread("media-bridge");
        thread.start();
        this.handler = new Handler(thread.getLooper());
    }

    /** Starts (or resumes, after a host restart) reporting to this host. */
    void attach(HostBridge newHost) {
        handler.post(() -> {
            host = newHost;
            if (!listening) {
                sessionManager.addOnActiveSessionsChangedListener(this, null, handler);
                listening = true;
            }
            // A new host knows nothing: report every session again
            for (Player player : players.values()) {
                player.lastSent = null;
                player.push(true);
            }
            onActiveSessionsChanged(sessionManager.getActiveSessions(null));
        });
    }

    void detach() {
        handler.post(() -> host = null);
    }

    @Override
    public void onActiveSessionsChanged(List<MediaController> controllers) {
        Set<MediaSession.Token> active = new HashSet<>();
        if (controllers != null) {
            for (MediaController controller : controllers) {
                MediaSession.Token token = controller.getSessionToken();
                active.add(token);
                if (!players.containsKey(token)) {
                    Player player = new Player(controller);
                    players.put(token, player);
                    controller.registerCallback(player, handler);
                    player.push(true);
                }
            }
        }
        for (MediaSession.Token token : new ArrayList<>(players.keySet())) {
            if (!active.contains(token)) {
                remove(players.get(token));
            }
        }
    }

    @Override
    public void onMediaCommand(String playerId, int command, long argument) {
        handler.post(() -> {
            for (Player player : players.values()) {
                if (player.id.equals(playerId)) {
                    player.apply(command, argument);
                    return;
                }
            }
            Log.w(TAG, "media command for unknown player " + playerId);
        });
    }

    private void remove(Player player) {
        players.remove(player.controller.getSessionToken());
        player.controller.unregisterCallback(player);
        HostBridge h = host;
        if (h != null) {
            try {
                h.removePlayer(player.id);
            } catch (RemoteException e) {
                Log.w(TAG, "removePlayer failed", e);
            }
        }
    }

    private final class Player extends MediaController.Callback {
        final MediaController controller;
        final String id;
        final String appName;
        HostBridge.PlayerState lastSent;
        int lastArtHash;

        Player(MediaController controller) {
            this.controller = controller;
            this.id = controller.getPackageName() + "/"
                    + Integer.toHexString(controller.getSessionToken().hashCode());
            this.appName = appLabel(controller.getPackageName());
        }

        @Override
        public void onMetadataChanged(MediaMetadata metadata) {
            push(false);
        }

        @Override
        public void onPlaybackStateChanged(PlaybackState state) {
            push(false);
        }

        @Override
        public void onSessionDestroyed() {
            remove(this);
        }

        void push(boolean force) {
            HostBridge h = host;
            if (h == null) {
                return;
            }
            HostBridge.PlayerState s = snapshot();
            byte[] art = encodeArt(controller.getMetadata());
            int artHash = art == null ? 0 : Arrays.hashCode(art);
            s.artChanged = force || lastSent == null || artHash != lastArtHash;
            s.art = art;
            if (!s.artChanged && !worthSending(s)) {
                return;
            }
            try {
                h.updatePlayer(s);
                lastSent = s;
                lastArtHash = artHash;
            } catch (RemoteException e) {
                Log.w(TAG, "updatePlayer failed", e);
            }
        }

        /** Skips updates that only move the position as the host already expects. */
        private boolean worthSending(HostBridge.PlayerState s) {
            HostBridge.PlayerState o = lastSent;
            if (o == null) {
                return true;
            }
            if (o.state != s.state || o.actions != s.actions || o.speed != s.speed
                    || o.durationMs != s.durationMs || !Objects.equals(o.title, s.title)
                    || !Objects.equals(o.artist, s.artist) || !Objects.equals(o.album, s.album)) {
                return true;
            }
            long expected = o.positionMs;
            if (o.state == PlaybackState.STATE_PLAYING) {
                expected += (long) ((s.updateTimeMs - o.updateTimeMs) * o.speed);
            }
            return Math.abs(expected - s.positionMs) > SEEK_TOLERANCE_MS;
        }

        private HostBridge.PlayerState snapshot() {
            HostBridge.PlayerState s = new HostBridge.PlayerState();
            s.id = id;
            s.packageName = controller.getPackageName();
            s.appName = appName;
            MediaMetadata md = controller.getMetadata();
            if (md != null) {
                s.title = text(md, MediaMetadata.METADATA_KEY_TITLE, MediaMetadata.METADATA_KEY_DISPLAY_TITLE);
                s.artist = text(md, MediaMetadata.METADATA_KEY_ARTIST, MediaMetadata.METADATA_KEY_ALBUM_ARTIST,
                        MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE);
                s.album = text(md, MediaMetadata.METADATA_KEY_ALBUM);
                s.durationMs = Math.max(0, md.getLong(MediaMetadata.METADATA_KEY_DURATION));
            }
            PlaybackState ps = controller.getPlaybackState();
            if (ps != null) {
                s.state = ps.getState();
                s.positionMs = Math.max(0, ps.getPosition());
                s.updateTimeMs = ps.getLastPositionUpdateTime();
                s.speed = ps.getPlaybackSpeed();
                s.actions = ps.getActions();
            } else {
                s.state = PlaybackState.STATE_NONE;
                s.updateTimeMs = SystemClock.elapsedRealtime();
                s.speed = 1f;
            }
            return s;
        }

        void apply(int command, long argument) {
            MediaController.TransportControls tc = controller.getTransportControls();
            switch (command) {
                case MEDIA_PLAY:
                    tc.play();
                    break;
                case MEDIA_PAUSE:
                    tc.pause();
                    break;
                case MEDIA_PLAY_PAUSE: {
                    PlaybackState ps = controller.getPlaybackState();
                    if (ps != null && ps.getState() == PlaybackState.STATE_PLAYING) {
                        tc.pause();
                    } else {
                        tc.play();
                    }
                    break;
                }
                case MEDIA_STOP:
                    tc.stop();
                    break;
                case MEDIA_NEXT:
                    tc.skipToNext();
                    break;
                case MEDIA_PREVIOUS:
                    tc.skipToPrevious();
                    break;
                case MEDIA_SEEK_TO:
                    tc.seekTo(argument);
                    break;
                default:
                    Log.w(TAG, "unknown media command " + command);
            }
        }
    }

    private String appLabel(String packageName) {
        PackageManager pm = context.getPackageManager();
        try {
            ApplicationInfo info = pm.getApplicationInfo(packageName, 0);
            return pm.getApplicationLabel(info).toString();
        } catch (PackageManager.NameNotFoundException e) {
            return packageName;
        }
    }

    private static String text(MediaMetadata md, String... keys) {
        for (String key : keys) {
            CharSequence value = md.getText(key);
            if (value != null && value.length() > 0) {
                return value.toString();
            }
        }
        return null;
    }

    private static byte[] encodeArt(MediaMetadata md) {
        if (md == null) {
            return null;
        }
        Bitmap art = md.getBitmap(MediaMetadata.METADATA_KEY_ART);
        if (art == null) {
            art = md.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART);
        }
        if (art == null) {
            art = md.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON);
        }
        if (art == null) {
            return null;
        }
        int w = art.getWidth();
        int h = art.getHeight();
        if (w <= 0 || h <= 0) {
            return null;
        }
        float scale = Math.min(1f, (float) ART_MAX_SIZE / Math.max(w, h));
        Bitmap scaled = scale < 1f
                ? Bitmap.createScaledBitmap(art, Math.round(w * scale), Math.round(h * scale), true)
                : art;
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        scaled.compress(Bitmap.CompressFormat.JPEG, 90, out);
        return out.toByteArray();
    }
}
