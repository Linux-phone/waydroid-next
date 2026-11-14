// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;

/**
 * Development aid: toggles a fake, silent media session so the MPRIS bridge can
 * be tested without a media app. From the host:
 *   waydroid app intent id.waydro.bridge.TEST_MEDIA waydroid-bridge://test-media
 */
public class TestMediaActivity extends Activity {
    private static final long DURATION_MS = 180_000;
    private static final long ACTIONS = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
            | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_STOP
            | PlaybackState.ACTION_SKIP_TO_NEXT | PlaybackState.ACTION_SKIP_TO_PREVIOUS
            | PlaybackState.ACTION_SEEK_TO;

    private static MediaSession session;
    private static int track;
    private static long position;
    private static long since;
    private static boolean playing;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        synchronized (TestMediaActivity.class) {
            if (session == null) {
                start();
            } else {
                Log.i(HostBridge.TAG, "test media session released");
                session.release();
                session = null;
            }
        }
        finish();
    }

    private void start() {
        session = new MediaSession(getApplicationContext(), "waydroid-bridge-test");
        session.setCallback(new MediaSession.Callback() {
            @Override public void onPlay() { setPlaying(true); }
            @Override public void onPause() { setPlaying(false); }
            @Override public void onStop() { position = 0; setPlaying(false); }
            @Override public void onSkipToNext() { changeTrack(1); }
            @Override public void onSkipToPrevious() { changeTrack(-1); }
            @Override public void onSeekTo(long pos) {
                Log.i(HostBridge.TAG, "test media seek to " + pos);
                position = pos;
                since = SystemClock.elapsedRealtime();
                publishState();
            }
        });
        track = 1;
        position = 0;
        publishMetadata();
        session.setActive(true);
        setPlaying(true);
        Log.i(HostBridge.TAG, "test media session started");
    }

    private static long currentPosition() {
        long pos = position;
        if (playing) {
            pos += SystemClock.elapsedRealtime() - since;
        }
        return Math.min(pos, DURATION_MS);
    }

    private static void setPlaying(boolean play) {
        Log.i(HostBridge.TAG, "test media " + (play ? "play" : "pause"));
        position = currentPosition();
        since = SystemClock.elapsedRealtime();
        playing = play;
        publishState();
    }

    private static void changeTrack(int delta) {
        track = Math.max(1, track + delta);
        position = 0;
        since = SystemClock.elapsedRealtime();
        Log.i(HostBridge.TAG, "test media track " + track);
        publishMetadata();
        publishState();
    }

    private static void publishState() {
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(ACTIONS)
                .setState(playing ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED,
                        position, playing ? 1f : 0f, since)
                .build());
    }

    private static void publishMetadata() {
        session.setMetadata(new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, "Test track " + track)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, "Waydroid bridge")
                .putString(MediaMetadata.METADATA_KEY_ALBUM, "MPRIS test")
                .putLong(MediaMetadata.METADATA_KEY_DURATION, DURATION_MS)
                .putBitmap(MediaMetadata.METADATA_KEY_ART, cover(track))
                .build());
    }

    private static Bitmap cover(int number) {
        Bitmap bitmap = Bitmap.createBitmap(256, 256, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bitmap);
        canvas.drawColor(Color.HSVToColor(new float[] {(number * 67) % 360, 0.6f, 0.8f}));
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        paint.setColor(Color.WHITE);
        paint.setTextSize(120);
        paint.setTextAlign(Paint.Align.CENTER);
        canvas.drawText(String.valueOf(number), 128, 170, paint);
        return bitmap;
    }
}
