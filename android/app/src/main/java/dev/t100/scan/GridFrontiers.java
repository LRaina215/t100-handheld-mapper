package dev.t100.scan;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Ordered stretches of the actual free/unknown boundary, in PNG pixel coordinates. */
final class GridFrontiers {
    static final byte WALL = 0, UNKNOWN = 1, FREE = 2;
    private static final int HAS_INCOMING = 16;

    private GridFrontiers() {}

    static String hint(int openings, int free, int occupied) {
        // Ignore unknown cells: the Pi grows the live image as the scanner moves.
        long known = (long)free + occupied;
        if (openings == 0 && known >= 400 && 10L * free < known) return "地面观测少";
        return "补扫 " + openings + " 处";
    }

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
                    double span = Math.hypot(right-left, bottom-top) * resolution;
                    double gap = Math.hypot(current%stride-start%stride, current/stride-start/stride);
                    if (span < .30 || gap * resolution < .25 || gap < .26 * (count-1)) continue;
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

    static final class Opening {
        final int index;
        final double x, y, span, strength;
        double quality;
        int age = 1;
        boolean active;

        Opening(int index, float[] xy, double scale, double left, double top, double yaw) {
            this.index = index;
            double sx = 0, sy = 0, minX = xy[0], minY = xy[1], maxX = minX, maxY = minY;
            int points = xy.length/2;
            for (int i = 0; i < xy.length; i+=2) {
                sx += xy[i]; sy += xy[i+1];
                minX = Math.min(minX,xy[i]); maxX = Math.max(maxX,xy[i]);
                minY = Math.min(minY,xy[i+1]); maxY = Math.max(maxY,xy[i+1]);
            }
            double c = Math.cos(yaw)*scale/points, s = Math.sin(yaw)*scale/points;
            x = left + c*sx + s*sy;
            y = top + s*sx - c*sy;
            span = Math.hypot(maxX-minX,maxY-minY)*scale;
            strength = Math.hypot(xy[0]-xy[xy.length-2],xy[1]-xy[xy.length-1])/(points-1);
            quality = span*(.25+strength);
        }

        double distance(Opening other) { return Math.hypot(x-other.x,y-other.y); }
    }

    // Grid bounds grow while walking. Match by world coordinates, never by PNG pixels.
    // Only fresh free/unknown edges can be suggested; an observed wall clears a hint immediately.
    static List<Opening> stabilize(List<float[]> paths, double resolution, double left, double top,
                                  double yaw, boolean live, List<Opening> previous) {
        List<Opening> candidates = new ArrayList<>();
        for (int i=0; i<paths.size(); i++) {
            Opening p = new Opening(i,paths.get(i),resolution,left,top,yaw);
            boolean keep = false;
            for (Opening old : previous) {
                if (p.distance(old) >= .45) continue;
                p.age = Math.max(p.age, old.age+1);
                keep |= old.active;
            }
            p.active = keep || ((!live || p.age >= 2) && p.span >= .50 && p.strength >= .40)
                    || ((!live || p.age >= 3) && p.span >= .45 && p.strength >= .60);
            if (keep) p.quality *= 1.35;
            candidates.add(p);
        }
        candidates.sort((a,b) -> Double.compare(b.quality,a.quality));
        for (int i=0; i<candidates.size(); i++) {
            Opening p = candidates.get(i);
            for (int j=0; p.active && j<i; j++) {
                Opening q = candidates.get(j);
                if (q.active && p.distance(q)<.85) p.active = false;
            }
        }
        return candidates;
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
        return unknown >= 17 && free >= 12;
    }
}
