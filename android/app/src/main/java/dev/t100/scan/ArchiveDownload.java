package dev.t100.scan;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.provider.MediaStore;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;

import java.io.File;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

/** A single unpublished ZIP. Its on-disk length is the resume offset, including after process death. */
final class ArchiveDownload {
    interface Connection { HttpURLConnection open(String path) throws IOException; }
    interface Progress { void update(long received, long total, boolean resumed); }

    static final String PARTIAL = "partial:";
    private static final String FOLDER = Environment.DIRECTORY_DOWNLOADS + "/T100/";
    private static final String ZIP = "application/zip";

    // An activity may be recreated while a worker from the previous instance is still finishing.
    static synchronized String save(Context context, SharedPreferences prefs, String id, long size,
                                    String sha, Connection connect, Progress progress) throws IOException {
        if (size <= 0 || !id.matches("\\d{8}-\\d{6}-[0-9a-f]{6}") || !sha.matches("([0-9a-f]{64})?"))
            throw new IOException("Invalid archive metadata");
        String key = PARTIAL + id;
        String identity = size + ":" + sha + "|";
        String name = "T100-" + id + ".zip";
        String record = prefs.getString(key, "");
        if (!record.isEmpty() && !record.startsWith(identity)) {
            discard(context, prefs, id);
            record = "";
        }
        Uri uri = null;
        File part = null;
        String location;
        ParcelFileDescriptor file;
        ContentResolver resolver = context.getContentResolver();
        if (Build.VERSION.SDK_INT >= 29) {
            if (!record.isEmpty()) uri = Uri.parse(record.substring(identity.length()));
            int pending = uri == null ? -1 : pendingState(resolver, uri);
            // The OS may have published the file immediately before a process death.
            if (pending == 0) return remember(prefs, key, id, location(resolver, uri));
            if (pending < 0) {
                ContentValues row = new ContentValues();
                row.put(MediaStore.Downloads.DISPLAY_NAME, name);
                row.put(MediaStore.Downloads.MIME_TYPE, ZIP);
                row.put(MediaStore.Downloads.RELATIVE_PATH, FOLDER);
                row.put(MediaStore.Downloads.IS_PENDING, 1);
                uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, row);
                if (uri == null) throw new IOException("Cannot create download");
                if (!prefs.edit().putString(key, identity + uri).commit()) {
                    resolver.delete(uri, null, null);
                    throw new IOException("Cannot remember download");
                }
            }
            file = resolver.openFileDescriptor(uri, "rw");
            if (file == null) throw new IOException("Cannot open download");
            location = null;
        } else {
            File dir = context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
            if (dir == null) throw new IOException("Downloads unavailable");
            part = new File(dir, name + ".part");
            location = new File(dir, name).getAbsolutePath();
            if (record.isEmpty()) {
                if (part.exists() && !part.delete()) throw new IOException("Cannot replace previous partial file");
                if (!prefs.edit().putString(key, identity).commit()) throw new IOException("Cannot remember download");
            }
            file = ParcelFileDescriptor.open(part, ParcelFileDescriptor.MODE_READ_WRITE | ParcelFileDescriptor.MODE_CREATE);
        }
        try (ParcelFileDescriptor pfd = file) {
            receive(pfd.getFileDescriptor(), id, size, sha, connect, progress);
        } catch (ErrnoException e) {
            throw new IOException("Cannot update local ZIP", e);
        }
        if (uri != null) {
            ContentValues complete = new ContentValues();
            complete.put(MediaStore.Downloads.IS_PENDING, 0);
            if (resolver.update(uri, complete, null, null) != 1) throw new IOException("Cannot publish download");
            location = location(resolver, uri);
        } else if (!part.renameTo(new File(location))) {
            throw new IOException("Cannot publish download");
        }
        return remember(prefs, key, id, location);
    }

    private static String remember(SharedPreferences prefs, String key, String id, String location) throws IOException {
        if (!prefs.edit().putString(id, location).remove(key).commit()) throw new IOException("Cannot remember saved ZIP");
        return location;
    }

    private static String location(ContentResolver resolver, Uri uri) throws IOException {
        try (Cursor c = resolver.query(uri, new String[]{MediaStore.Downloads.DISPLAY_NAME}, null, null, null)) {
            if (c == null || !c.moveToFirst()) throw new IOException("Missing saved ZIP");
            return FOLDER + c.getString(0);
        }
    }

    private static int pendingState(ContentResolver resolver, Uri uri) throws IOException {
        try (Cursor c = resolver.query(uri, new String[]{MediaStore.Downloads.IS_PENDING}, null, null, null)) {
            if (c == null) throw new IOException("Downloads unavailable");
            return c.moveToFirst() ? c.getInt(0) : -1;
        }
    }

    static synchronized void discard(Context context, SharedPreferences prefs, String id) throws IOException {
        String key = PARTIAL + id;
        String value = prefs.getString(key, "");
        if (value.isEmpty()) return;
        if (Build.VERSION.SDK_INT >= 29) {
            Uri uri = Uri.parse(value.substring(value.indexOf('|') + 1));
            if (pendingState(context.getContentResolver(), uri) == 1)
                context.getContentResolver().delete(uri, null, null);
        } else {
            File dir = context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
            if (dir == null) throw new IOException("Downloads unavailable");
            File part = new File(dir, "T100-" + id + ".zip.part");
            if (part.exists() && !part.delete()) throw new IOException("Cannot remove unfinished ZIP");
        }
        prefs.edit().remove(key).apply();
    }

    private static void receive(FileDescriptor fd, String id, long size, String sha,
                                Connection connect, Progress progress) throws IOException, ErrnoException {
        long offset = Os.fstat(fd).st_size;
        if (offset > size || sha.isEmpty()) offset = 0;
        boolean resumed = offset > 0;
        String tag = "\"" + sha + "\"";
        HttpURLConnection c = null;
        try {
            if (offset < size) {
                c = connect.open("/download/" + id);
                c.setRequestProperty("Accept-Encoding", "identity");
                if (offset > 0) {
                    c.setRequestProperty("Range", "bytes=" + offset + "-");
                    c.setRequestProperty("If-Range", tag);
                }
                int code = c.getResponseCode();
                if (offset > 0 && (code == 416 || (code == 206 && !validRange(c, offset, size, tag)))) {
                    c.disconnect();
                    c = connect.open("/download/" + id);
                    c.setRequestProperty("Accept-Encoding", "identity");
                    code = c.getResponseCode();
                }
                if (code == 200 && c.getContentLengthLong() == size) {
                    String offered = c.getHeaderField("ETag");
                    if (!sha.isEmpty() && offered != null && !tag.equals(offered))
                        throw new IOException("Archive version changed");
                    offset = 0;
                    resumed = false;
                } else if (code != 206 || offset == 0 || !validRange(c, offset, size, tag)) {
                    throw new IOException("Archive unavailable: HTTP " + code);
                }
            }
            if (offset == 0) Os.ftruncate(fd, 0);
            Os.lseek(fd, 0, OsConstants.SEEK_SET);
            byte[] buffer = new byte[128 * 1024];
            MessageDigest digest;
            try { digest = MessageDigest.getInstance("SHA-256"); }
            catch (NoSuchAlgorithmException e) { throw new IOException("SHA-256 unavailable", e); }

            progress.update(offset, size, resumed);
            for (long remaining = offset; remaining > 0; ) {
                int n = Os.read(fd, buffer, 0, (int)Math.min(remaining, buffer.length));
                if (n <= 0) throw new IOException("Cannot read unfinished ZIP");
                digest.update(buffer, 0, n);
                remaining -= n;
            }
            if (c != null) {
                try (InputStream in = c.getInputStream()) {
                    long received = offset;
                    int lastPercent = (int)(100.0 * offset / size);
                    while (received < size) {
                        int n = in.read(buffer, 0, (int)Math.min(size - received, buffer.length));
                        if (n < 0) throw new IOException("Incomplete download");
                        for (int written = 0; written < n; ) {
                            int count = Os.write(fd, buffer, written, n - written);
                            if (count <= 0) throw new IOException("Cannot write download");
                            written += count;
                        }
                        digest.update(buffer, 0, n);
                        received += n;
                        int percent = (int)(100.0 * received / size);
                        if (percent >= lastPercent + 2 || received == size) {
                            progress.update(received, size, resumed);
                            lastPercent = percent;
                        }
                    }
                }
            }
            if (!sha.isEmpty() && !sha.equals(hex(digest.digest()))) {
                Os.ftruncate(fd, 0);
                throw new IOException("ZIP checksum mismatch");
            }
            Os.fsync(fd);
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private static boolean validRange(HttpURLConnection c, long offset, long total, String tag) {
        return tag.equals(c.getHeaderField("ETag")) && c.getContentLengthLong() == total - offset
                && ("bytes " + offset + "-" + (total - 1) + "/" + total).equals(c.getHeaderField("Content-Range"));
    }

    private static String hex(byte[] bytes) {
        StringBuilder result = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            result.append(Character.forDigit((b & 255) >>> 4, 16));
            result.append(Character.forDigit(b & 15, 16));
        }
        return result.toString();
    }
}
