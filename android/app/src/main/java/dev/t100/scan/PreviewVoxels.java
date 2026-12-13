package dev.t100.scan;

import java.util.Arrays;

/** Keep one measured return per 10 cm voxel for the optional sparse display.
 *  The original 5 cm vertices remain available when switching back. */
final class PreviewVoxels {
    private long[] table = new long[4096];
    private int used;

    void reset() {
        Arrays.fill(table, 0L);
        used = 0;
    }

    boolean first(float x, float y, float z) {
        // Same 21 bits per axis as the Pi. Add one to reserve zero for empty slots.
        long key = (((long)Math.floor(x / .1f) & 0x1fffff) << 42)
                | (((long)Math.floor(y / .1f) & 0x1fffff) << 21)
                | ((long)Math.floor(z / .1f) & 0x1fffff);
        if (3 * used >= 2 * table.length) {
            long[] old = table;
            table = new long[2 * old.length];
            used = 0;
            for (long k : old) if (k != 0) insert(k);
        }
        return insert(key + 1);
    }

    private boolean insert(long key) {
        long hash = (key ^ (key >>> 33)) * 0xff51afd7ed558ccdL;
        int mask = table.length - 1;
        int slot = (int)(hash ^ (hash >>> 33)) & mask;
        while (table[slot] != 0) {
            if (table[slot] == key) return false;
            slot = (slot + 1) & mask;
        }
        table[slot] = key;
        used++;
        return true;
    }
}
