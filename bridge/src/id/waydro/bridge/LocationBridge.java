// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.content.Context;
import android.location.Location;
import android.location.LocationManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.concurrent.Executor;

/**
 * Host position as Android's "gps" provider. Android has no GPS of its own in
 * Waydroid: this app declares a test provider and feeds it with the fixes of
 * the host (tools/services/location_manager.py).
 *
 * The host is only asked while an Android app wants the position, and the
 * request is renewed every 30 s: when this process cannot run (container
 * frozen), the host stops positioning by itself.
 */
final class LocationBridge {
    private static final String PROVIDER = LocationManager.GPS_PROVIDER;
    private static final long RENEW_MS = 30_000;

    private final LocationManager manager;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable renew = this::renew;
    private HostBridge host;
    private boolean providerReady;
    private boolean listening;
    private boolean wanted;
    private Object requestListener;     // kept referenced: the system holds it weakly

    LocationBridge(Context context) {
        manager = (LocationManager) context.getSystemService(Context.LOCATION_SERVICE);
    }

    synchronized void attach(HostBridge host) {
        this.host = host;
        refresh();
    }

    /** Also after the host granted the mock-location right (BridgeApp, PING). */
    synchronized void refresh() {
        if (host == null) {
            return;
        }
        boolean enabled;
        try {
            enabled = "true".equals(host.getSetting("location"));
        } catch (Exception e) {
            return;     // older host
        }
        if (!enabled) {
            removeProvider();
            return;
        }
        if (!providerReady) {
            providerReady = addProvider();
        }
        if (providerReady && !listening) {
            listening = listenToRequests();
        }
    }

    synchronized void detach() {
        handler.removeCallbacks(renew);
        wanted = false;
        host = null;
    }

    private boolean addProvider() {
        try {
            if (manager.getAllProviders().contains(PROVIDER)) {
                try {
                    // Ours, from before this process restarted
                    manager.setTestProviderEnabled(PROVIDER, true);
                    return true;
                } catch (IllegalArgumentException e) {
                    Log.i(HostBridge.TAG, "Android has its own GPS, not replacing it");
                    return false;
                }
            }
            manager.addTestProvider(PROVIDER, false, false, false, false, true, true, true,
                    3 /* POWER_USAGE_HIGH */, 1 /* ACCURACY_FINE */);
            if (!manager.getAllProviders().contains(PROVIDER)) {
                // Android ignores the call, without an error, until
                // android:mock_location is given by the host
                Log.i(HostBridge.TAG, "not allowed to provide the position yet");
                return false;
            }
            manager.setTestProviderEnabled(PROVIDER, true);
            Log.i(HostBridge.TAG, "host position offered as the gps provider");
            return true;
        } catch (SecurityException e) {
            // android:mock_location is given by the host once Android is up
            Log.i(HostBridge.TAG, "not allowed to provide the position yet");
            return false;
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "cannot add the gps provider", e);
            return false;
        }
    }

    private void removeProvider() {
        if (!providerReady) {
            return;
        }
        providerReady = false;
        setWanted(false);
        try {
            manager.removeTestProvider(PROVIDER);
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "cannot remove the gps provider", e);
        }
    }

    /**
     * LocationManager.addProviderRequestChangedListener (system API, Android 12,
     * LOCATION_HARDWARE and INTERACT_ACROSS_USERS): tells when apps start and
     * stop wanting a provider.
     */
    private boolean listenToRequests() {
        try {
            Class<?> listenerClass =
                    Class.forName("android.location.provider.ProviderRequest$ChangedListener");
            InvocationHandler onCall = (proxy, method, args) -> {
                switch (method.getName()) {
                    case "onProviderRequestChanged":
                        if (PROVIDER.equals(args[0])) {
                            Method isActive = args[1].getClass().getMethod("isActive");
                            setWanted((Boolean) isActive.invoke(args[1]));
                        }
                        return null;
                    case "hashCode":
                        return System.identityHashCode(proxy);
                    case "equals":
                        return proxy == args[0];
                    default:
                        return "WaydroidBridge.LocationBridge";
                }
            };
            requestListener = Proxy.newProxyInstance(listenerClass.getClassLoader(),
                    new Class<?>[] {listenerClass}, onCall);
            Executor executor = handler::post;
            // addProviderRequestChangedListener in Android 13; found by its
            // signature, the name is not part of the public API
            for (Method method : LocationManager.class.getMethods()) {
                Class<?>[] parameters = method.getParameterTypes();
                if (parameters.length == 2 && parameters[0] == Executor.class
                        && parameters[1] == listenerClass
                        && !method.getName().startsWith("remove")
                        && !method.getName().startsWith("unregister")) {
                    method.invoke(manager, executor, requestListener);
                    Log.i(HostBridge.TAG, "following position requests ("
                            + method.getName() + ")");
                    return true;
                }
            }
            Log.w(HostBridge.TAG, "this Android cannot tell when apps want the position:"
                    + " no host position");
            return false;
        } catch (ReflectiveOperationException | RuntimeException e) {
            Log.w(HostBridge.TAG, "cannot tell when apps want the position: no host position", e);
            return false;
        }
    }

    private synchronized void setWanted(boolean nowWanted) {
        if (wanted == nowWanted) {
            return;
        }
        wanted = nowWanted;
        Log.i(HostBridge.TAG, nowWanted ? "apps want the position" : "no app wants the position");
        handler.removeCallbacks(renew);
        send(nowWanted);
        if (nowWanted) {
            handler.postDelayed(renew, RENEW_MS);
        }
    }

    private synchronized void renew() {
        if (wanted) {
            send(true);
            handler.postDelayed(renew, RENEW_MS);
        }
    }

    private void send(boolean active) {
        HostBridge h = host;
        if (h == null) {
            return;
        }
        try {
            h.setLocationRequest(active);
        } catch (Exception e) {
            Log.w(HostBridge.TAG, "host did not take the position request", e);
        }
    }

    /** One fix from the host (binder thread). */
    void onHostLocation(double latitude, double longitude, double accuracy, int flags,
            double altitude, double speed, double bearing) {
        synchronized (this) {
            if (!providerReady) {
                return;
            }
        }
        Location location = new Location(PROVIDER);
        location.setLatitude(latitude);
        location.setLongitude(longitude);
        location.setAccuracy((float) Math.max(accuracy, 1.0));
        location.setTime(System.currentTimeMillis());
        location.setElapsedRealtimeNanos(SystemClock.elapsedRealtimeNanos());
        if ((flags & 1) != 0) {
            location.setAltitude(altitude);
        }
        if ((flags & 2) != 0) {
            location.setSpeed((float) speed);
        }
        if ((flags & 4) != 0) {
            location.setBearing((float) bearing);
        }
        try {
            manager.setTestProviderLocation(PROVIDER, location);
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "Android did not take the host position", e);
        }
    }
}
