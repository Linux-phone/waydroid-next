// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * Tells the host which Android apps open which file types and URI schemes.
 * Android has no API listing an app's intent filters, so a fixed list of
 * common types is probed. The host writes the result in the apps' launchers
 * (MimeType=), and opens files with OpenInApp below.
 */
final class AppHandlers {
    /** Host-side names: MIME types, or x-scheme-handler/<scheme>. */
    private static final String[] MIME_TYPES = {
        "application/pdf", "application/epub+zip", "application/zip",
        "application/x-bittorrent",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.presentation",
        "text/plain", "text/markdown", "text/calendar", "text/vcard", "text/x-vcard",
        "image/jpeg", "image/png", "image/gif", "image/webp", "image/heic", "image/svg+xml",
        "video/mp4", "video/webm", "video/x-matroska", "video/quicktime",
        "audio/mpeg", "audio/ogg", "audio/flac", "audio/mp4", "audio/x-wav", "audio/opus",
    };
    private static final String[] SCHEMES = {
        "mailto", "tel", "sms", "smsto", "geo", "magnet", "xmpp", "matrix", "sip",
    };

    private final Context context;
    private final Handler handler;
    private HostBridge host;

    AppHandlers(Context context) {
        this.context = context;
        HandlerThread thread = new HandlerThread("app-handlers");
        thread.start();
        handler = new Handler(thread.getLooper());
        // Installed, removed or updated apps change the map
        IntentFilter filter = new IntentFilter();
        filter.addAction(Intent.ACTION_PACKAGE_ADDED);
        filter.addAction(Intent.ACTION_PACKAGE_REMOVED);
        filter.addAction(Intent.ACTION_PACKAGE_CHANGED);
        filter.addAction(Intent.ACTION_PACKAGE_REPLACED);
        filter.addDataScheme("package");
        context.registerReceiver(new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent intent) {
                report();
            }
        }, filter, null, handler);
    }

    void attach(HostBridge newHost) {
        handler.post(() -> host = newHost);
        report();
    }

    void detach() {
        handler.post(() -> host = null);
    }

    private final Runnable sender = this::send;

    /** Coalesces bursts (package installs, repeated pings) into one report. */
    void report() {
        handler.removeCallbacks(sender);
        handler.postDelayed(sender, 2000);
    }

    private void send() {
        HostBridge h = host;
        if (h == null) {
            return;
        }
        PackageManager pm = context.getPackageManager();
        Map<String, TreeSet<String>> map = new TreeMap<>();
        Uri file = Uri.parse("content://" + SharedFilesProvider.AUTHORITY + "/probe");
        for (String type : MIME_TYPES) {
            Intent intent = new Intent(Intent.ACTION_VIEW).setDataAndType(file, type);
            add(map, pm.queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY), type);
        }
        for (String scheme : SCHEMES) {
            Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(scheme + ":probe"));
            add(map, pm.queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY),
                    "x-scheme-handler/" + scheme);
        }
        try {
            h.updateHandlers(map);
            Log.i(HostBridge.TAG, "handlers: reported " + map.size() + " apps");
        } catch (Exception e) {
            Log.w(HostBridge.TAG, "handlers: host does not take them", e);
        }
    }

    private void add(Map<String, TreeSet<String>> map, List<ResolveInfo> infos, String type) {
        for (ResolveInfo info : infos) {
            String pkg = info.activityInfo.packageName;
            if (pkg.equals(context.getPackageName())) {
                continue;       // "Open on Linux" must not loop back to the host
            }
            map.computeIfAbsent(pkg, k -> new TreeSet<>()).add(type);
        }
    }

    /** Opens a host file (path under /storage/emulated/0) or a URI in one app. */
    void openInApp(String pkg, String target, String mimeType) {
        Intent intent = new Intent(Intent.ACTION_VIEW);
        if (target.startsWith(SharedFilesProvider.ROOT + "/")) {
            Uri uri = SharedFilesProvider.uriFor(target);
            if (mimeType == null || mimeType.isEmpty()) {
                intent.setData(uri);
            } else {
                intent.setDataAndType(uri, mimeType);
            }
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } else {
            intent.setData(Uri.parse(target));
        }
        intent.setPackage(pkg);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            context.startActivity(intent);
        } catch (Exception e) {
            Log.w(HostBridge.TAG, "cannot open in " + pkg, e);
        }
    }
}
