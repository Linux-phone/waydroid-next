// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.accounts.AbstractAccountAuthenticator;
import android.accounts.Account;
import android.accounts.AccountAuthenticatorResponse;
import android.accounts.AccountManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.IBinder;

/**
 * The "Linux" account that owns the host contacts. It has no credentials and
 * cannot be added by hand: ContactsSync creates it.
 */
public class Authenticator extends Service {
    private Impl impl;

    @Override
    public void onCreate() {
        impl = new Impl(this);
    }

    @Override
    public IBinder onBind(Intent intent) {
        return impl.getIBinder();
    }

    private static final class Impl extends AbstractAccountAuthenticator {
        Impl(Context context) {
            super(context);
        }

        private static Bundle unsupported() {
            Bundle result = new Bundle();
            result.putInt(AccountManager.KEY_ERROR_CODE, AccountManager.ERROR_CODE_UNSUPPORTED_OPERATION);
            result.putString(AccountManager.KEY_ERROR_MESSAGE, "Managed by Waydroid");
            return result;
        }

        @Override
        public Bundle editProperties(AccountAuthenticatorResponse r, String accountType) {
            return unsupported();
        }

        @Override
        public Bundle addAccount(AccountAuthenticatorResponse r, String accountType,
                String authTokenType, String[] features, Bundle options) {
            return unsupported();
        }

        @Override
        public Bundle confirmCredentials(AccountAuthenticatorResponse r, Account account, Bundle options) {
            return unsupported();
        }

        @Override
        public Bundle getAuthToken(AccountAuthenticatorResponse r, Account account,
                String authTokenType, Bundle options) {
            return unsupported();
        }

        @Override
        public String getAuthTokenLabel(String authTokenType) {
            return null;
        }

        @Override
        public Bundle updateCredentials(AccountAuthenticatorResponse r, Account account,
                String authTokenType, Bundle options) {
            return unsupported();
        }

        @Override
        public Bundle hasFeatures(AccountAuthenticatorResponse r, Account account, String[] features) {
            Bundle result = new Bundle();
            result.putBoolean(AccountManager.KEY_BOOLEAN_RESULT, false);
            return result;
        }
    }
}
