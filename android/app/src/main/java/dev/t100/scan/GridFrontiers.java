package dev.t100.scan;

/** Free cells along a continuous opening into unknown space on the Pi's trinary preview. */
final class GridFrontiers {
    static final byte WALL = 0, UNKNOWN = 1, FREE = 2;
    private static final byte EDGE = 3;
    // Ten cells span 50 cm in the standard 5 cm grid. Filter in grid space, independent of zoom.
    private static final int MIN_SPAN = 10;
    static final float[] NONE = new float[0];

    private GridFrontiers() {}

    /** Uses the supplied cells as scratch space. Coordinates are pixel centers in the original PNG. */
    static float[] find(byte[] cells, int width, int height) {
        int candidates = 0;
        for (int y = 3; y < height - 3; y++) {
            for (int x = 3; x < width - 3; x++) {
                int i = y * width + x;
                if (cells[i] == FREE && isOpening(cells, i, width)) {
                    cells[i] = EDGE;
                    candidates++;
                }
            }
        }
        if (candidates < MIN_SPAN) return NONE;

        int[] queue = new int[candidates];
        int kept = 0;
        for (int i = 0; i < cells.length; i++) {
            if (cells[i] != EDGE) continue;
            int end = kept;
            queue[end++] = i;
            cells[i] = FREE;
            int minX = i % width, maxX = minX, minY = i / width, maxY = minY;
            for (int j = kept; j < end; j++) {
                int cell = queue[j], x = cell % width, y = cell / width;
                minX = Math.min(minX, x);
                maxX = Math.max(maxX, x);
                minY = Math.min(minY, y);
                maxY = Math.max(maxY, y);
                for (int row = cell - width; row <= cell + width; row += width) {
                    for (int n = row - 1; n <= row + 1; n++) {
                        if (cells[n] == EDGE) {
                            queue[end++] = n;
                            cells[n] = FREE;
                        }
                    }
                }
            }
            int dx = maxX - minX, dy = maxY - minY;
            if (Math.hypot(dx, dy) >= MIN_SPAN - 1) kept = end;
        }
        if (kept == 0) return NONE;
        float[] points = new float[2 * kept];
        for (int j = 0; j < kept; j++) {
            points[2 * j] = queue[j] % width + .5f;
            points[2 * j + 1] = queue[j] / width + .5f;
        }
        return points;
    }

    private static boolean isOpening(byte[] cells, int i, int width) {
        if (cells[i - 1] != UNKNOWN && cells[i + 1] != UNKNOWN
                && cells[i - width] != UNKNOWN && cells[i + width] != UNKNOWN) return false;
        int unknown = 0, free = 0;
        for (int dy = -3; dy <= 3; dy++) {
            int row = i + dy * width;
            for (int dx = -3; dx <= 3; dx++) {
                byte cell = cells[row + dx];
                if (cell == WALL && Math.abs(dx) <= 1 && Math.abs(dy) <= 1) return false;
                if (cell == UNKNOWN) unknown++;
                if (cell >= FREE) free++;
            }
        }
        // Require space on both sides, so isolated speckles and thin unobserved strips do not count.
        return unknown >= 18 && free >= 12;
    }
}
