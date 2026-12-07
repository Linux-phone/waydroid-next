// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.Manifest;
import android.app.Application;
import android.content.Context;
import android.content.pm.PackageManager;
import android.media.session.MediaSessionManager;
import android.os.IBinder;
import android.os.Process;
import android.os.RemoteException;
import android.util.Log;

public class BridgeApp extends Application {
    private static final int CONNECT_TRIES = 60;

    // Must stay referenced for as long as the host may call us back.
    private final HostBridge.Callback callback = new HostBridge.Callback();
    private MediaBridge media;
    private ContactsSync contacts;
    private AppHandlers handlers;
    private LocationBridge location;
    private boolean pinging;
    private HostBridge connectedHost;

    @Override
    public void onCreate() {
        super.onCreate();
        media = new MediaBridge(this);
        callback.setMediaCommandListener(media);
        contacts = new ContactsSync(this);
        callback.setContactsListener(contacts::requestSync);
        handlers = new AppHandlers(this);
        callback.setAppHandlers(handlers);
        location = new LocationBridge(this);
        callback.setLocation(location);
        callback.setSettingsListener(this::applyHostSettings);
        pingHost();
    }

    /** The host says one of its settings changed (dark theme). */
    private void applyHostSettings() {
        HostBridge host;
        synchronized (this) {
            host = connectedHost;
        }
        if (host != null) {
            // Not on the binder thread: it calls the host back
            new Thread(() -> HostSettings.apply(this, host), "bridge-settings").start();
        }
    }

    void requestContactsSync() {
        contacts.requestSync();
    }

    synchronized void pingHost() {
        if (pinging) {
            return;
        }
        pinging = true;
        new Thread(this::pingLoop, "bridge-ping").start();
    }

    private void pingLoop() {
        try {
            for (int i = 0; i < CONNECT_TRIES; i++) {
                HostBridge host = HostBridge.connect();
                if (host != null) {
                    try {
                        String answer = host.ping(describe(), callback);
                        Log.i(HostBridge.TAG, "ping answered by host: " + answer);
                        onConnected(host);
                        return;
                    } catch (Exception e) {
                        Log.w(HostBridge.TAG, "ping failed", e);
                    }
                }
                try {
                    Thread.sleep(1000);
                } catch (InterruptedException e) {
                    return;
                }
            }
            Log.e(HostBridge.TAG, "host service '" + HostBridge.SERVICE_NAME + "' never appeared");
        } finally {
            synchronized (this) {
                pinging = false;
            }
        }
    }

    private synchronized void onConnected(HostBridge host) {
        if (connectedHost != null && connectedHost.asBinder() == host.asBinder()) {
            // Already attached to this host (repeated boot broadcasts, or a
            // manual PING after editing appsupport.cfg): only refresh settings
            LinkHandlers.update(this, host);
            HostSettings.apply(this, host);
            location.refresh();
            contacts.requestSync();
            handlers.report();
            return;
        }
        connectedHost = host;
        try {
            // The host goes away when the Waydroid session stops; wait for the next one
            host.asBinder().linkToDeath(() -> onHostDied(host), 0);
        } catch (RemoteException e) {
            onHostDied(host);
            return;
        }
        media.attach(host);
        LinkHandlers.update(this, host);
        HostSettings.apply(this, host);
        contacts.attach(host);
        handlers.attach(host);
        location.attach(host);
    }

    private void onHostDied(HostBridge host) {
        synchronized (this) {
            if (connectedHost != host) {
                return;
            }
            connectedHost = null;
        }
        Log.i(HostBridge.TAG, "host service died, waiting for it to come back");
        media.detach();
        contacts.detach();
        handlers.detach();
        location.detach();
        pingHost();
    }

    /** What the host logs: enough to tell whether the privileged setup works. */
    private String describe() {
        boolean granted = checkSelfPermission(Manifest.permission.MEDIA_CONTENT_CONTROL)
                == PackageManager.PERMISSION_GRANTED;
        String sessions;
        try {
            MediaSessionManager msm =
                    (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            sessions = String.valueOf(msm.getActiveSessions(null).size());
        } catch (Exception e) {
            sessions = e.getClass().getSimpleName();
        }
        return "uid=" + Process.myUid()
                + " MEDIA_CONTENT_CONTROL=" + (granted ? "granted" : "denied")
                + " activeMediaSessions=" + sessions;
    }
}
