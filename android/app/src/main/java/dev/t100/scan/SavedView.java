package dev.t100.scan;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

final class SavedView {
    private static final int MAX_POINTS = 1200000;
    private static final int MAX_POSES = 200000;

    final int pointCount, poseCount;
    final boolean hasIntensity;
    final FloatBuffer points, poses;
    final String digest;

    private SavedView(int pointCount, int poseCount, byte[] points, byte[] poses, byte[] checksum, boolean intensity) {
        this.hasIntensity = intensity;
        this.pointCount = pointCount;
        this.poseCount = poseCount;
        this.points = ByteBuffer.wrap(points).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
        this.poses = ByteBuffer.wrap(poses).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
        StringBuilder hex = new StringBuilder(64);
        for (byte value : checksum) {
            hex.append(Character.forDigit((value & 255) >>> 4, 16));
            hex.append(Character.forDigit(value & 15, 16));
        }
        digest = hex.toString();
    }

    static SavedView read(HttpURLConnection connection) throws IOException {
        try {
            connection.setRequestProperty("X-T100-Preview", "xyzi");
            if (connection.getResponseCode() != 200) throw new IOException("Saved map unavailable");
            try (DataInputStream stream = new DataInputStream(new BufferedInputStream(connection.getInputStream()))) {
                byte[] header = new byte[44];
                stream.readFully(header);
                ByteBuffer layout = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN);
                int signature = layout.getInt();
                boolean intensity = signature == 0x32533154;
                if (!intensity && signature != 0x31533154) throw new IOException("Invalid saved map signature");
                int points = layout.getInt(), poses = layout.getInt();
                if (points < 0 || points > MAX_POINTS || poses <= 0 || poses > MAX_POSES)
                    throw new IOException("Invalid saved map dimensions");
                byte[] pointData = new byte[(intensity ? 16 : 12)*points];
                byte[] poseData = new byte[28*poses];
                if (connection.getContentLengthLong() != header.length + pointData.length + poseData.length)
                    throw new IOException("Invalid saved map length");
                byte[] expected = new byte[32];
                layout.get(expected);
                stream.readFully(pointData);
                stream.readFully(poseData);
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                digest.update(pointData);
                if (!MessageDigest.isEqual(expected, digest.digest(poseData)))
                    throw new IOException("Saved map checksum mismatch");
                return new SavedView(points, poses, pointData, poseData, expected, intensity);
            }
        } catch (NoSuchAlgorithmException e) {
            throw new IOException("SHA-256 unavailable", e);
        } finally {
            connection.disconnect();
        }
    }
}
