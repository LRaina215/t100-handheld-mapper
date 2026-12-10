package dev.t100.scan;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Ordered stretches of the actual free/unknown boundary, in PNG pixel coordinates. */
final class GridFrontiers {
    static final byte WALL = 0, UNKNOWN = 1, FREE = 2;
    static final int LIMIT = 5;
    private static final int HAS_INCOMING = 16;

    private GridFrontiers() {}

    static List<float[]> find(byte[] cells, int width, int height, double resolution) {
        int stride = width + 1;
        byte[] graph = new byte[stride * (height + 1)];
        int[] step = {1, stride, -1, -stride};
        // Directed edges wind around free space. They meet even at a turn in the boundary.
        for (int y = 3; y < height - 3; y++) {
            for (int x = 3; x < width - 3; x++) {
                int cell = y * width + x;
                if (cells[cell] != FREE || !isOpening(cells, cell, width)) continue;
                int corner = y * stride + x;
                if (cells[cell-width] == UNKNOWN) add(graph, corner, 0, step);
                if (cells[cell+1] == UNKNOWN) add(graph, corner+1, 1, step);
                if (cells[cell+width] == UNKNOWN) add(graph, corner+stride+1, 2, step);
                if (cells[cell-1] == UNKNOWN) add(graph, corner+stride, 3, step);
            }
        }
        List<float[]> paths = new ArrayList<>();
        int[] trail = new int[64];
        // Trace open ends first, then any remaining loops or branches.
        for (int pass = 0; pass < 2; pass++) {
            for (int start = 0; start < graph.length; start++) {
                if (pass == 0 && (graph[start] & HAS_INCOMING) != 0) continue;
                while ((graph[start] & 15) != 0) {
                    int current = start, count = 1;
                    int direction = Integer.numberOfTrailingZeros(graph[start] & 15);
                    int left = start % stride, right = left, top = start / stride, bottom = top;
                    trail[0] = start;
                    while ((graph[current] & 15) != 0) {
                        int choices = graph[current] & 15;
                        // Prefer the same free-cell side at a diagonal contact.
                        int turn = (direction + 1) & 3;
                        if ((choices & (1 << turn)) != 0) direction = turn;
                        else if ((choices & (1 << direction)) == 0) direction = Integer.numberOfTrailingZeros(choices);
                        graph[current] &= ~(1 << direction);
                        current += step[direction];
                        if (count == trail.length) trail = Arrays.copyOf(trail, 2 * count);
                        trail[count++] = current;
                        int px = current % stride, py = current / stride;
                        left = Math.min(left, px); right = Math.max(right, px);
                        top = Math.min(top, py); bottom = Math.max(bottom, py);
                    }
                    if (Math.hypot(right-left, bottom-top) * resolution < 0.50) continue;
                    float[] xy = new float[count * 2];
                    for (int i = 0; i < count; i++) {
                        xy[2*i] = trail[i] % stride;
                        xy[2*i+1] = trail[i] / stride;
                    }
                    paths.add(xy);
                }
            }
        }
        return paths;
    }

    private static void add(byte[] graph, int from, int direction, int[] step) {
        graph[from] |= 1 << direction;
        graph[from + step[direction]] |= HAS_INCOMING;
    }

    /** Fill the reusable output with the closest distinct boundaries within six metres. */
    static void nearest(List<float[]> paths, float x, float y, double resolution, int[] selected, float[] distances) {
        Arrays.fill(selected, -1);
        Arrays.fill(distances, (float)(36.0 / (resolution * resolution)));
        for (int i = 0; i < paths.size(); i++) {
            float[] xy = paths.get(i);
            float best = Float.POSITIVE_INFINITY;
            for (int p = 0; p < xy.length; p += 2) {
                float dx = xy[p] - x, dy = xy[p+1] - y;
                best = Math.min(best, dx*dx + dy*dy);
            }
            for (int rank = 0; rank < selected.length; rank++) {
                if (best >= distances[rank]) continue;
                int remaining = selected.length - rank - 1;
                System.arraycopy(selected, rank, selected, rank+1, remaining);
                System.arraycopy(distances, rank, distances, rank+1, remaining);
                selected[rank] = i;
                distances[rank] = best;
                break;
            }
        }
    }

    private static boolean isOpening(byte[] cells, int i, int width) {
        if (cells[i-1] != UNKNOWN && cells[i+1] != UNKNOWN &&
                cells[i-width] != UNKNOWN && cells[i+width] != UNKNOWN) return false;
        int unknown = 0, free = 0;
        for (int dy = -3; dy <= 3; dy++) {
            int row = i + dy * width;
            for (int dx = -3; dx <= 3; dx++) {
                byte cell = cells[row + dx];
                if (cell == WALL && Math.abs(dx) <= 1 && Math.abs(dy) <= 1) return false;
                if (cell == UNKNOWN) unknown++;
                if (cell == FREE) free++;
            }
        }
        return unknown >= 18 && free >= 12;
    }
}
