// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Bundle;
import android.util.Log;

import java.util.ArrayList;
import java.util.List;

/**
 * Receives links tapped in Android apps (web, mail, phone, SMS, maps) and
 * opens them on the host. When the host refuses the link (scheme not allowed,
 * links kept in Android) or cannot open it, the link goes to an Android app
 * instead, so nothing is ever lost.
 */
public class OpenOnHostActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Intent intent = getIntent();
        Uri uri = intent.getData();
        if (uri == null) {
            finish();
            return;
        }
        Uri referrer = getReferrer();
        String from = referrer != null && referrer.getHost() != null ? referrer.getHost() : "";
        // Binder call to the host: not on the main thread
        new Thread(() -> {
            int result = HostBridge.OPEN_FAILED;
            HostBridge host = HostBridge.connect();
            if (host != null) {
                try {
                    result = host.openUri(uri.toString(), from);
                } catch (Exception e) {
                    Log.w(HostBridge.TAG, "openUri failed", e);
                }
            }
            final int done = result;
            runOnUiThread(() -> {
                if (done != HostBridge.OPEN_OK) {
                    openInAndroid(intent);
                }
                finish();
            });
        }, "open-on-host").start();
    }

    /** Hands the link to the other Android apps that handle it. */
    private void openInAndroid(Intent original) {
        Intent intent = new Intent(original);
        intent.setComponent(null);
        intent.setPackage(null);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        intent.removeFlags(Intent.FLAG_ACTIVITY_FORWARD_RESULT);

        List<ComponentName> others = new ArrayList<>();
        List<ComponentName> self = new ArrayList<>();
        for (ResolveInfo info : getPackageManager().queryIntentActivities(
                intent, PackageManager.MATCH_DEFAULT_ONLY)) {
            ComponentName name = new ComponentName(
                    info.activityInfo.packageName, info.activityInfo.name);
            (getPackageName().equals(name.getPackageName()) ? self : others).add(name);
        }
        try {
            if (others.size() == 1) {
                intent.setComponent(others.get(0));
                startActivity(intent);
            } else if (!others.isEmpty()) {
                Intent chooser = Intent.createChooser(intent, null);
                chooser.putExtra(Intent.EXTRA_EXCLUDE_COMPONENTS,
                        self.toArray(new ComponentName[0]));
                chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(chooser);
            } else {
                Log.i(HostBridge.TAG, "no Android app for " + intent.getData().getScheme() + " links");
            }
        } catch (Exception e) {
            Log.w(HostBridge.TAG, "cannot open link in Android", e);
        }
    }
}
