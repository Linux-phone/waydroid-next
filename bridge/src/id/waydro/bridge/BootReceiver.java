// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Starts the process at boot and lets the ping be re-triggered from a shell. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        ((BridgeApp) context.getApplicationContext()).pingHost();
    }
}
