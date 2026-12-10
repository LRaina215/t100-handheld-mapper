package dev.t100.scan;

/** Local direction of travel in the gravity-aligned map's horizontal plane. */
final class TravelHeading {
    private static final float MIN_DISPLACEMENT_M = .14f;
    private static final float TRAILING_DISTANCE_M = .07f;
    private boolean anchored;
    private float anchorX, anchorY, forwardX, forwardY;

    void reset() {
        anchored = false;
        forwardX = forwardY = 0;
    }

    void add(float x, float y) {
        if (!anchored) {
            anchorX = x;
            anchorY = y;
            anchored = true;
            return;
        }
        float dx = x - anchorX, dy = y - anchorY;
        float distance = (float)Math.hypot(dx, dy);
        if (distance < MIN_DISPLACEMENT_M) return;
        forwardX = dx / distance;
        forwardY = dy / distance;
        // Keep part of the recent displacement for a smooth turn, leaving a dead band
        // between updates so that stationary position noise does not turn the marker.
        anchorX = x - TRAILING_DISTANCE_M * forwardX;
        anchorY = y - TRAILING_DISTANCE_M * forwardY;
    }

    boolean known() { return forwardX != 0 || forwardY != 0; }
    float x() { return forwardX; }
    float y() { return forwardY; }
}
