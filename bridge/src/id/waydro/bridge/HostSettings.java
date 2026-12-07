// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.app.AlarmManager;
import android.app.UiModeManager;
import android.content.Context;
import android.os.LocaleList;
import android.util.Log;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

/**
 * Android settings that follow the host session: language, time zone and
 * dark theme ([android] sync_* in appsupport.cfg).
 */
final class HostSettings {
    private HostSettings() {
    }

    static void apply(Context context, HostBridge host) {
        applyLocale(context, host);
        applyTimeZone(context, host);
        applyTheme(context, host);
    }

    private static String ask(HostBridge host, String key) {
        try {
            return host.getSetting(key);
        } catch (Exception e) {
            return "";      // older host
        }
    }

    /** [android] sync_timezone; needs SET_TIME_ZONE. */
    private static void applyTimeZone(Context context, HostBridge host) {
        String zone = ask(host, "timezone");
        if (zone.isEmpty() || zone.equals(TimeZone.getDefault().getID())) {
            return;
        }
        try {
            ((AlarmManager) context.getSystemService(Context.ALARM_SERVICE)).setTimeZone(zone);
            Log.i(HostBridge.TAG, "time zone set from the host: " + zone);
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "cannot set the time zone to " + zone, e);
        }
    }

    /** [android] sync_theme; needs MODIFY_DAY_NIGHT_MODE. */
    private static void applyTheme(Context context, HostBridge host) {
        String theme = ask(host, "theme");
        int mode;
        if ("dark".equals(theme)) {
            mode = UiModeManager.MODE_NIGHT_YES;
        } else if ("light".equals(theme)) {
            mode = UiModeManager.MODE_NIGHT_NO;
        } else {
            return;
        }
        UiModeManager ui = (UiModeManager) context.getSystemService(Context.UI_MODE_SERVICE);
        try {
            if (ui.getNightMode() != mode) {
                ui.setNightMode(mode);
                Log.i(HostBridge.TAG, "theme set from the host: " + theme);
            }
        } catch (RuntimeException e) {
            Log.w(HostBridge.TAG, "cannot set the theme", e);
        }
    }

    private static void applyLocale(Context context, HostBridge host) {
        String tags;
        try {
            tags = host.getSetting("locale");
        } catch (Exception e) {
            // An older host does not know this call
            Log.i(HostBridge.TAG, "host does not report its language");
            return;
        }
        if (tags.isEmpty()) {
            return;
        }
        LocaleList wanted = LocaleList.forLanguageTags(tags);
        LocaleList current = context.getResources().getConfiguration().getLocales();
        List<Locale> merged = new ArrayList<>();
        for (int i = 0; i < wanted.size(); i++) {
            Locale locale = wanted.get(i);
            if (!locale.getLanguage().isEmpty() && !merged.contains(locale)) {
                merged.add(locale);
            }
        }
        if (merged.isEmpty()) {
            return;
        }
        int fromHost = merged.size();
        // Languages added in Android stay, after the host's ones
        for (int i = 0; i < current.size(); i++) {
            if (!merged.contains(current.get(i))) {
                merged.add(current.get(i));
            }
        }
        boolean same = current.size() >= fromHost;
        for (int i = 0; same && i < fromHost; i++) {
            same = current.get(i).equals(merged.get(i));
        }
        if (same) {
            return;
        }
        LocaleList list = new LocaleList(merged.toArray(new Locale[0]));
        try {
            // Hidden API, the one the Settings app uses; needs CHANGE_CONFIGURATION
            Class.forName("com.android.internal.app.LocalePicker")
                    .getMethod("updateLocales", LocaleList.class)
                    .invoke(null, list);
            Log.i(HostBridge.TAG, "system languages set from the host: " + list.toLanguageTags());
        } catch (ReflectiveOperationException | RuntimeException e) {
            Log.w(HostBridge.TAG, "cannot set the system language", e);
        }
    }
}
