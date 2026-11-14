// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.content.ComponentName;
import android.content.Context;
import android.content.pm.PackageManager;
import android.util.Log;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * Enables the link aliases of OpenOnHostActivity that match what the host
 * accepts ([links] in appsupport.cfg). A disabled alias leaves those links to
 * Android apps, with no "Open on Linux" entry in the app chooser.
 */
final class LinkHandlers {
    private static final String[][] ALIASES = {
        // alias, schemes it handles
        {".LinkWeb", "http", "https"},
        {".LinkMail", "mailto"},
        {".LinkPhone", "tel"},
        {".LinkSms", "sms", "smsto"},
        {".LinkMaps", "geo"},
    };

    private LinkHandlers() {
    }

    static void update(Context context, HostBridge host) {
        String answer;
        try {
            answer = host.getLinkSchemes();
        } catch (Exception e) {
            Log.w(HostBridge.TAG, "host does not report link schemes, keeping link handlers", e);
            return;
        }
        Log.i(HostBridge.TAG, "link schemes taken by the host: [" + answer + "]");
        Set<String> schemes = new HashSet<>(Arrays.asList(
                answer == null ? new String[0] : answer.trim().split("\\s+")));
        PackageManager pm = context.getPackageManager();
        for (String[] alias : ALIASES) {
            boolean enable = false;
            for (int i = 1; i < alias.length; i++) {
                enable |= schemes.contains(alias[i]);
            }
            ComponentName name = new ComponentName(context, context.getPackageName() + alias[0]);
            int state = enable ? PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
                    : PackageManager.COMPONENT_ENABLED_STATE_DISABLED;
            if (pm.getComponentEnabledSetting(name) != state) {
                pm.setComponentEnabledSetting(name, state, PackageManager.DONT_KILL_APP);
                Log.i(HostBridge.TAG, (enable ? "enabled " : "disabled ") + alias[0]);
            }
        }
    }
}
