// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.RemoteException;
import android.util.Log;

import java.lang.reflect.Method;

/**
 * Hand-written proxy for the host service registered by Waydroid
 * (tools/interfaces/IHostBridge.py). Kept free of generated AIDL code so the
 * app builds with nothing but javac, d8 and aapt2: keep the transaction codes
 * and field order in sync with the Python side.
 */
final class HostBridge {
    static final String TAG = "WaydroidBridge";

    static final String SERVICE_NAME = "waydroidbridge";
    static final String DESCRIPTOR = "id.waydro.bridge.IHostBridge";
    static final int TRANSACTION_ping = IBinder.FIRST_CALL_TRANSACTION;
    static final int TRANSACTION_updatePlayer = IBinder.FIRST_CALL_TRANSACTION + 1;
    static final int TRANSACTION_removePlayer = IBinder.FIRST_CALL_TRANSACTION + 2;
    static final int TRANSACTION_openUri = IBinder.FIRST_CALL_TRANSACTION + 3;
    static final int TRANSACTION_getLinkSchemes = IBinder.FIRST_CALL_TRANSACTION + 4;
    static final int TRANSACTION_getContacts = IBinder.FIRST_CALL_TRANSACTION + 5;
    static final int TRANSACTION_getContactPhoto = IBinder.FIRST_CALL_TRANSACTION + 6;
    static final int TRANSACTION_updateHandlers = IBinder.FIRST_CALL_TRANSACTION + 7;
    static final int TRANSACTION_getSetting = IBinder.FIRST_CALL_TRANSACTION + 8;
    static final int TRANSACTION_setLocationRequest = IBinder.FIRST_CALL_TRANSACTION + 9;

    /** openUri results */
    static final int OPEN_OK = 0;
    static final int OPEN_REFUSED = 1;
    static final int OPEN_FAILED = 2;

    static final String CALLBACK_DESCRIPTOR = "id.waydro.bridge.IBridgeCallback";
    static final int TRANSACTION_onPong = IBinder.FIRST_CALL_TRANSACTION;
    static final int TRANSACTION_mediaCommand = IBinder.FIRST_CALL_TRANSACTION + 1;
    static final int TRANSACTION_contactsChanged = IBinder.FIRST_CALL_TRANSACTION + 2;
    static final int TRANSACTION_openInApp = IBinder.FIRST_CALL_TRANSACTION + 3;
    static final int TRANSACTION_settingsChanged = IBinder.FIRST_CALL_TRANSACTION + 4;
    static final int TRANSACTION_locationUpdate = IBinder.FIRST_CALL_TRANSACTION + 5;

    /** Handles calls coming from the host. */
    interface MediaCommandListener {
        void onMediaCommand(String playerId, int command, long argument);
    }

    /** Receives calls coming from the host. */
    static final class Callback extends Binder {
        private volatile MediaCommandListener mediaListener;
        private volatile Runnable contactsListener;
        private volatile AppHandlers appHandlers;
        private volatile Runnable settingsListener;
        private volatile LocationBridge location;

        void setSettingsListener(Runnable listener) {
            settingsListener = listener;
        }

        void setLocation(LocationBridge bridge) {
            location = bridge;
        }

        void setAppHandlers(AppHandlers handlers) {
            appHandlers = handlers;
        }

        void setContactsListener(Runnable listener) {
            contactsListener = listener;
        }

        Callback() {
            attachInterface(null, CALLBACK_DESCRIPTOR);
        }

        void setMediaCommandListener(MediaCommandListener listener) {
            mediaListener = listener;
        }

        @Override
        protected boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                throws RemoteException {
            switch (code) {
                case TRANSACTION_onPong:
                    data.enforceInterface(CALLBACK_DESCRIPTOR);
                    Log.i(TAG, "onPong from host: " + data.readString());
                    return true;
                case TRANSACTION_mediaCommand: {
                    data.enforceInterface(CALLBACK_DESCRIPTOR);
                    String playerId = data.readString();
                    int command = data.readInt();
                    long argument = data.readLong();
                    MediaCommandListener listener = mediaListener;
                    if (listener != null) {
                        listener.onMediaCommand(playerId, command, argument);
                    }
                    return true;
                }
                case TRANSACTION_openInApp: {
                    data.enforceInterface(CALLBACK_DESCRIPTOR);
                    String pkg = data.readString();
                    String target = data.readString();
                    String type = data.readString();
                    AppHandlers handlers = appHandlers;
                    if (handlers != null && pkg != null && target != null) {
                        handlers.openInApp(pkg, target, type);
                    }
                    return true;
                }
                case TRANSACTION_settingsChanged: {
                    data.enforceInterface(CALLBACK_DESCRIPTOR);
                    Runnable listener = settingsListener;
                    if (listener != null) {
                        listener.run();
                    }
                    return true;
                }
                case TRANSACTION_locationUpdate: {
                    data.enforceInterface(CALLBACK_DESCRIPTOR);
                    double latitude = data.readDouble();
                    double longitude = data.readDouble();
                    double accuracy = data.readDouble();
                    int fixFlags = data.readInt();
                    double altitude = data.readDouble();
                    double speed = data.readDouble();
                    double bearing = data.readDouble();
                    LocationBridge bridge = location;
                    if (bridge != null) {
                        bridge.onHostLocation(latitude, longitude, accuracy, fixFlags,
                                altitude, speed, bearing);
                    }
                    return true;
                }
                case TRANSACTION_contactsChanged: {
                    data.enforceInterface(CALLBACK_DESCRIPTOR);
                    Runnable listener = contactsListener;
                    if (listener != null) {
                        listener.run();
                    }
                    return true;
                }
                default:
                    return super.onTransact(code, data, reply, flags);
            }
        }
    }

    /** One media session, as reported to the host. */
    static final class PlayerState {
        String id;
        String packageName;
        String appName;
        String title;
        String artist;
        String album;
        long durationMs;
        int state;
        long positionMs;
        long updateTimeMs;
        float speed;
        long actions;
        boolean artChanged;
        byte[] art;
    }

    private final IBinder remote;

    private HostBridge(IBinder remote) {
        this.remote = remote;
    }

    IBinder asBinder() {
        return remote;
    }

    /** android.os.ServiceManager is a hidden API; see overlay/system/etc/sysconfig. */
    static HostBridge connect() {
        try {
            Class<?> sm = Class.forName("android.os.ServiceManager");
            Method getService = sm.getMethod("getService", String.class);
            IBinder binder = (IBinder) getService.invoke(null, SERVICE_NAME);
            return binder != null ? new HostBridge(binder) : null;
        } catch (ReflectiveOperationException e) {
            Log.e(TAG, "ServiceManager is not reachable (hidden API blocked?)", e);
            return null;
        }
    }

    String ping(String message, IBinder callback) throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeString(message);
            data.writeStrongBinder(callback);
            remote.transact(TRANSACTION_ping, data, reply, 0);
            reply.readException();
            return reply.readString();
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    void updatePlayer(PlayerState p) throws RemoteException {
        Parcel data = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeString(p.id);
            data.writeString(p.packageName);
            data.writeString(p.appName);
            data.writeString(p.title);
            data.writeString(p.artist);
            data.writeString(p.album);
            data.writeLong(p.durationMs);
            data.writeInt(p.state);
            data.writeLong(p.positionMs);
            data.writeLong(p.updateTimeMs);
            data.writeFloat(p.speed);
            data.writeLong(p.actions);
            data.writeInt(p.artChanged ? 1 : 0);
            if (p.artChanged) {
                data.writeByteArray(p.art);
            }
            // One-way: never block the media thread on the host
            remote.transact(TRANSACTION_updatePlayer, data, null, IBinder.FLAG_ONEWAY);
        } finally {
            data.recycle();
        }
    }

    /** Asks the host to open a link with its default application. */
    int openUri(String uri, String fromPackage) throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeString(uri);
            data.writeString(fromPackage);
            remote.transact(TRANSACTION_openUri, data, reply, 0);
            reply.readException();
            return reply.readInt();
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    /** URI schemes the host accepts, separated by spaces (empty: none). */
    String getLinkSchemes() throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            remote.transact(TRANSACTION_getLinkSchemes, data, reply, 0);
            reply.readException();
            return reply.readString();
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    /** Host contacts; see IHostBridge.py (TRANSACTION_getContacts) for the format. */
    java.util.List<ContactsSync.HostContact> getContacts() throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            remote.transact(TRANSACTION_getContacts, data, reply, 0);
            reply.readException();
            int count = reply.readInt();
            java.util.List<ContactsSync.HostContact> list = new java.util.ArrayList<>(Math.max(count, 0));
            for (int i = 0; i < count; i++) {
                ContactsSync.HostContact c = new ContactsSync.HostContact();
                c.uid = nonNull(reply.readString());
                c.version = nonNull(reply.readString());
                c.displayName = nonNull(reply.readString());
                c.givenName = nonNull(reply.readString());
                c.familyName = nonNull(reply.readString());
                c.organization = nonNull(reply.readString());
                c.hasPhoto = reply.readInt() != 0;
                readItems(reply, c.phones);
                readItems(reply, c.emails);
                list.add(c);
            }
            return list;
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    private static void readItems(Parcel reply, java.util.List<String[]> into) {
        int n = reply.readInt();
        for (int i = 0; i < n; i++) {
            String value = nonNull(reply.readString());
            String type = String.valueOf(reply.readInt());
            String label = nonNull(reply.readString());
            into.add(new String[] {value, type, label});
        }
    }

    private static String nonNull(String s) {
        return s == null ? "" : s;
    }

    /** Contact photo as base64 JPEG, or an empty string. */
    String getContactPhoto(String uid) throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeString(uid);
            remote.transact(TRANSACTION_getContactPhoto, data, reply, 0);
            reply.readException();
            return reply.readString();
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    /** Which apps open which MIME types / x-scheme-handler/* (AppHandlers). */
    void updateHandlers(java.util.Map<String, ? extends java.util.Collection<String>> map)
            throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeInt(map.size());
            for (java.util.Map.Entry<String, ? extends java.util.Collection<String>> e : map.entrySet()) {
                data.writeString(e.getKey());
                data.writeInt(e.getValue().size());
                for (String type : e.getValue()) {
                    data.writeString(type);
                }
            }
            remote.transact(TRANSACTION_updateHandlers, data, reply, 0);
            reply.readException();
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    /** A host value Android follows ("locale"); empty when there is nothing to apply. */
    String getSetting(String key) throws RemoteException {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeString(key);
            remote.transact(TRANSACTION_getSetting, data, reply, 0);
            reply.readException();
            return nonNull(reply.readString());
        } finally {
            data.recycle();
            reply.recycle();
        }
    }

    /** Whether an Android app wants the position; to renew while true (LocationBridge). */
    void setLocationRequest(boolean active) throws RemoteException {
        Parcel data = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeInt(active ? 1 : 0);
            remote.transact(TRANSACTION_setLocationRequest, data, null, IBinder.FLAG_ONEWAY);
        } finally {
            data.recycle();
        }
    }

    void removePlayer(String id) throws RemoteException {
        Parcel data = Parcel.obtain();
        try {
            data.writeInterfaceToken(DESCRIPTOR);
            data.writeString(id);
            remote.transact(TRANSACTION_removePlayer, data, null, IBinder.FLAG_ONEWAY);
        } finally {
            data.recycle();
        }
    }
}
