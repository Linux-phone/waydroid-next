// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.accounts.Account;
import android.app.Service;
import android.content.AbstractThreadedSyncAdapter;
import android.content.ContentProviderClient;
import android.content.Intent;
import android.content.SyncResult;
import android.os.Bundle;
import android.os.IBinder;

/**
 * Contacts sync adapter of the "Linux" account. The Contacts app only lists
 * accounts that have one. The real work is pushed by the host (ContactsSync),
 * so a sync requested by Android just asks for a refresh.
 */
public class SyncService extends Service {
    private Adapter adapter;

    @Override
    public void onCreate() {
        adapter = new Adapter(this);
    }

    @Override
    public IBinder onBind(Intent intent) {
        return adapter.getSyncAdapterBinder();
    }

    private static final class Adapter extends AbstractThreadedSyncAdapter {
        Adapter(Service service) {
            super(service, true);
        }

        @Override
        public void onPerformSync(Account account, Bundle extras, String authority,
                ContentProviderClient provider, SyncResult syncResult) {
            if (getContext().getApplicationContext() instanceof BridgeApp) {
                ((BridgeApp) getContext().getApplicationContext()).requestContactsSync();
            }
        }
    }
}
