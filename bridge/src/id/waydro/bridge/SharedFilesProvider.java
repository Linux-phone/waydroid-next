// SPDX-License-Identifier: GPL-3.0-or-later
package id.waydro.bridge;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;

/**
 * Read-only access to files of the shared storage, granted per file to the
 * app that opens it (FLAG_GRANT_READ_URI_PERMISSION). Apps cannot be given
 * plain file:// paths since Android 7. Not exported: only granted URIs work.
 */
public class SharedFilesProvider extends ContentProvider {
    static final String AUTHORITY = "id.waydro.bridge.files";
    static final String ROOT = "/storage/emulated/0";

    static Uri uriFor(String path) {
        Uri.Builder b = new Uri.Builder().scheme("content").authority(AUTHORITY);
        for (String segment : path.substring(ROOT.length() + 1).split("/")) {
            b.appendPath(segment);
        }
        return b.build();
    }

    private static File fileFor(Uri uri) throws FileNotFoundException {
        File file = new File(ROOT, String.join("/", uri.getPathSegments()));
        try {
            String canonical = file.getCanonicalPath();
            if (!canonical.startsWith(ROOT + "/")) {
                throw new FileNotFoundException("outside shared storage");
            }
            return new File(canonical);
        } catch (IOException e) {
            throw new FileNotFoundException(e.getMessage());
        }
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) {
            throw new FileNotFoundException("read-only");
        }
        return ParcelFileDescriptor.open(fileFor(uri), ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public String getType(Uri uri) {
        String name = uri.getLastPathSegment();
        int dot = name == null ? -1 : name.lastIndexOf('.');
        if (dot < 0) {
            return "application/octet-stream";
        }
        String type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(
                name.substring(dot + 1).toLowerCase());
        return type != null ? type : "application/octet-stream";
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs,
            String sortOrder) {
        File file;
        try {
            file = fileFor(uri);
        } catch (FileNotFoundException e) {
            return null;
        }
        String[] columns = projection != null ? projection
                : new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(columns, 1);
        Object[] row = new Object[columns.length];
        for (int i = 0; i < columns.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(columns[i])) {
                row[i] = file.getName();
            } else if (OpenableColumns.SIZE.equals(columns[i])) {
                row[i] = file.length();
            }
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("read-only");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only");
    }
}
