// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.Manifest;
import android.accounts.Account;
import android.accounts.AccountManager;
import android.content.ContentProviderOperation;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.HandlerThread;
import android.provider.ContactsContract;
import android.provider.ContactsContract.CommonDataKinds.Email;
import android.provider.ContactsContract.CommonDataKinds.Organization;
import android.provider.ContactsContract.CommonDataKinds.Phone;
import android.provider.ContactsContract.CommonDataKinds.Photo;
import android.provider.ContactsContract.CommonDataKinds.StructuredName;
import android.provider.ContactsContract.Data;
import android.provider.ContactsContract.RawContacts;
import android.util.Base64;
import android.util.Log;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Mirrors the host contacts (Plasma Mobile Phonebook) into Android's contacts
 * provider, under a "Linux" account. The host is the only source of truth:
 * each sync makes the account match its list exactly. Runs on its own thread.
 */
final class ContactsSync {
    static final String ACCOUNT_TYPE = "id.waydro.bridge.host";
    static final String ACCOUNT_NAME = "Linux";
    private static final int BATCH = 300;   // operations per applyBatch

    private final Context context;
    private final Handler handler;
    private final Account account = new Account(ACCOUNT_NAME, ACCOUNT_TYPE);
    private HostBridge host;
    private boolean scheduled;

    /** One host contact, as sent by IHostBridge.getContacts. */
    static final class HostContact {
        String uid, version, displayName, givenName, familyName, organization;
        boolean hasPhoto;
        final List<String[]> phones = new ArrayList<>();   // value, type, label
        final List<String[]> emails = new ArrayList<>();
    }

    ContactsSync(Context context) {
        this.context = context;
        HandlerThread thread = new HandlerThread("contacts-sync");
        thread.start();
        handler = new Handler(thread.getLooper());
    }

    void attach(HostBridge newHost) {
        handler.post(() -> host = newHost);
        requestSync();
    }

    void detach() {
        handler.post(() -> host = null);
    }

    /** Coalesces bursts of change notifications into one sync. */
    void requestSync() {
        handler.post(() -> {
            if (scheduled) {
                return;
            }
            scheduled = true;
            handler.postDelayed(() -> {
                scheduled = false;
                sync();
            }, 1000);
        });
    }

    private void sync() {
        HostBridge h = host;
        if (h == null) {
            return;
        }
        if (context.checkSelfPermission(Manifest.permission.WRITE_CONTACTS)
                != PackageManager.PERMISSION_GRANTED) {
            Log.w(HostBridge.TAG, "contacts: WRITE_CONTACTS not granted (Waydroid grants it at unlock)");
            return;
        }
        List<HostContact> contacts;
        try {
            contacts = h.getContacts();
        } catch (Exception e) {
            Log.w(HostBridge.TAG, "contacts: cannot read host contacts", e);
            return;
        }
        try {
            apply(h, contacts);
        } catch (Exception e) {
            Log.e(HostBridge.TAG, "contacts: sync failed", e);
        }
    }

    private static Uri asSyncAdapter(Uri uri) {
        return uri.buildUpon()
                .appendQueryParameter(ContactsContract.CALLER_IS_SYNCADAPTER, "true")
                .appendQueryParameter(RawContacts.ACCOUNT_NAME, ACCOUNT_NAME)
                .appendQueryParameter(RawContacts.ACCOUNT_TYPE, ACCOUNT_TYPE)
                .build();
    }

    private void ensureAccount(ContentResolver resolver) {
        AccountManager am = AccountManager.get(context);
        if (am.getAccountsByType(ACCOUNT_TYPE).length == 0) {
            am.addAccountExplicitly(account, null, null);
        }
        // Syncable for the Contacts app, but never on Android's own schedule.
        // Optional: a failure here must not stop the sync itself.
        try {
            ContentResolver.setIsSyncable(account, ContactsContract.AUTHORITY, 1);
            ContentResolver.setSyncAutomatically(account, ContactsContract.AUTHORITY, false);
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "contacts: cannot change sync settings", e);
        }
        // Contacts outside any group are hidden unless the account says otherwise
        ContentValues values = new ContentValues();
        values.put(ContactsContract.Settings.UNGROUPED_VISIBLE, 1);
        try {
            int updated = resolver.update(asSyncAdapter(ContactsContract.Settings.CONTENT_URI), values,
                    ContactsContract.Settings.ACCOUNT_NAME + "=? AND "
                            + ContactsContract.Settings.ACCOUNT_TYPE + "=?",
                    new String[] {ACCOUNT_NAME, ACCOUNT_TYPE});
            if (updated == 0) {
                values.put(ContactsContract.Settings.ACCOUNT_NAME, ACCOUNT_NAME);
                values.put(ContactsContract.Settings.ACCOUNT_TYPE, ACCOUNT_TYPE);
                resolver.insert(asSyncAdapter(ContactsContract.Settings.CONTENT_URI), values);
            }
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "contacts: cannot make the account visible", e);
        }
    }

    private void apply(HostBridge h, List<HostContact> contacts) throws Exception {
        ContentResolver resolver = context.getContentResolver();
        ensureAccount(resolver);

        // What Android has now: uid -> (raw contact id, version)
        Map<String, long[]> ids = new HashMap<>();
        Map<String, String> versions = new HashMap<>();
        try (Cursor c = resolver.query(asSyncAdapter(RawContacts.CONTENT_URI),
                new String[] {RawContacts._ID, RawContacts.SOURCE_ID, RawContacts.SYNC1, RawContacts.DIRTY},
                RawContacts.ACCOUNT_TYPE + "=? AND " + RawContacts.DELETED + "=0",
                new String[] {ACCOUNT_TYPE}, null)) {
            while (c != null && c.moveToNext()) {
                ids.put(c.getString(1), new long[] {c.getLong(0)});
                // Changed inside Android (DIRTY): restore the host's version
                versions.put(c.getString(1), c.getInt(3) != 0 ? "" : c.getString(2));
            }
        }

        ArrayList<ContentProviderOperation> ops = new ArrayList<>();
        int added = 0, updated = 0, removed = 0;
        Map<String, HostContact> wanted = new HashMap<>();
        for (HostContact contact : contacts) {
            wanted.put(contact.uid, contact);
        }
        for (Map.Entry<String, long[]> entry : ids.entrySet()) {
            if (!wanted.containsKey(entry.getKey())) {
                ops.add(ContentProviderOperation.newDelete(asSyncAdapter(
                        Uri.withAppendedPath(RawContacts.CONTENT_URI, String.valueOf(entry.getValue()[0]))))
                        .build());
                removed++;
                flushIfFull(resolver, ops);
            }
        }
        for (HostContact contact : contacts) {
            long[] existing = ids.get(contact.uid);
            if (existing != null && contact.version.equals(versions.get(contact.uid))) {
                continue;
            }
            byte[] photo = null;
            if (contact.hasPhoto) {
                try {
                    String b64 = h.getContactPhoto(contact.uid);
                    if (b64 != null && !b64.isEmpty()) {
                        photo = Base64.decode(b64, Base64.DEFAULT);
                    }
                } catch (Exception e) {
                    Log.w(HostBridge.TAG, "contacts: no photo for one contact", e);
                }
            }
            if (existing == null) {
                addContact(ops, contact, photo);
                added++;
            } else {
                replaceData(ops, existing[0], contact, photo);
                updated++;
            }
            flushIfFull(resolver, ops);
        }
        flush(resolver, ops);
        Log.i(HostBridge.TAG, "contacts: " + contacts.size() + " host contacts, +" + added
                + " ~" + updated + " -" + removed);
    }

    private void addContact(ArrayList<ContentProviderOperation> ops, HostContact contact, byte[] photo) {
        int back = ops.size();
        ops.add(ContentProviderOperation.newInsert(asSyncAdapter(RawContacts.CONTENT_URI))
                .withValue(RawContacts.ACCOUNT_NAME, ACCOUNT_NAME)
                .withValue(RawContacts.ACCOUNT_TYPE, ACCOUNT_TYPE)
                .withValue(RawContacts.SOURCE_ID, contact.uid)
                .withValue(RawContacts.SYNC1, contact.version)
                .build());
        addData(ops, -1, back, contact, photo);
    }

    private void replaceData(ArrayList<ContentProviderOperation> ops, long rawId,
            HostContact contact, byte[] photo) {
        ops.add(ContentProviderOperation.newDelete(asSyncAdapter(Data.CONTENT_URI))
                .withSelection(Data.RAW_CONTACT_ID + "=?", new String[] {String.valueOf(rawId)})
                .build());
        ops.add(ContentProviderOperation.newUpdate(asSyncAdapter(
                Uri.withAppendedPath(RawContacts.CONTENT_URI, String.valueOf(rawId))))
                .withValue(RawContacts.SYNC1, contact.version)
                .withValue(RawContacts.DIRTY, 0)
                .build());
        addData(ops, rawId, -1, contact, photo);
    }

    /** Data rows of one contact, for an existing raw contact or one inserted at index back. */
    private static void addData(ArrayList<ContentProviderOperation> ops, long rawId, int back,
            HostContact contact, byte[] photo) {
        List<ContentValues> rows = new ArrayList<>();
        ContentValues name = new ContentValues();
        name.put(Data.MIMETYPE, StructuredName.CONTENT_ITEM_TYPE);
        name.put(StructuredName.DISPLAY_NAME, contact.displayName);
        if (!contact.givenName.isEmpty()) name.put(StructuredName.GIVEN_NAME, contact.givenName);
        if (!contact.familyName.isEmpty()) name.put(StructuredName.FAMILY_NAME, contact.familyName);
        rows.add(name);
        if (!contact.organization.isEmpty()) {
            ContentValues org = new ContentValues();
            org.put(Data.MIMETYPE, Organization.CONTENT_ITEM_TYPE);
            org.put(Organization.COMPANY, contact.organization);
            rows.add(org);
        }
        for (String[] p : contact.phones) {
            ContentValues v = new ContentValues();
            v.put(Data.MIMETYPE, Phone.CONTENT_ITEM_TYPE);
            v.put(Phone.NUMBER, p[0]);
            v.put(Phone.TYPE, Integer.parseInt(p[1]));
            if (!p[2].isEmpty()) v.put(Phone.LABEL, p[2]);
            rows.add(v);
        }
        for (String[] e : contact.emails) {
            ContentValues v = new ContentValues();
            v.put(Data.MIMETYPE, Email.CONTENT_ITEM_TYPE);
            v.put(Email.ADDRESS, e[0]);
            v.put(Email.TYPE, Integer.parseInt(e[1]));
            if (!e[2].isEmpty()) v.put(Email.LABEL, e[2]);
            rows.add(v);
        }
        if (photo != null) {
            ContentValues v = new ContentValues();
            v.put(Data.MIMETYPE, Photo.CONTENT_ITEM_TYPE);
            v.put(Photo.PHOTO, photo);
            rows.add(v);
        }
        for (ContentValues row : rows) {
            ContentProviderOperation.Builder b =
                    ContentProviderOperation.newInsert(asSyncAdapter(Data.CONTENT_URI)).withValues(row);
            if (back >= 0) {
                b.withValueBackReference(Data.RAW_CONTACT_ID, back);
            } else {
                b.withValue(Data.RAW_CONTACT_ID, rawId);
            }
            ops.add(b.build());
        }
    }

    private void flushIfFull(ContentResolver resolver, ArrayList<ContentProviderOperation> ops)
            throws Exception {
        if (ops.size() >= BATCH) {
            flush(resolver, ops);
        }
    }

    private static void flush(ContentResolver resolver, ArrayList<ContentProviderOperation> ops)
            throws Exception {
        if (!ops.isEmpty()) {
            resolver.applyBatch(ContactsContract.AUTHORITY, ops);
            ops.clear();
        }
    }
}
