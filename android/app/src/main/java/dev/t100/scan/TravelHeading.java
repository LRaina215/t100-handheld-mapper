package dev.t100.scan;

/** Horizontal travel direction. The mounting pitch and a turn in place do not steer the arrow. */
final class TravelHeading {
    private boolean anchored, valid;
    private float anchorX, anchorY;
    private double arrow;

    void reset() {
        anchored = valid = false;
        arrow = 0;
    }

    void add(float x, float y) {
        if (!anchored) {
            anchorX = x;
            anchorY = y;
            anchored = true;
            return;
        }
        float dx = x - anchorX, dy = y - anchorY;
        double distance = Math.hypot(dx, dy);
        if (distance < .125) return;
        double target = Math.atan2(dy, dx);
        if (!valid) arrow = target;
        else arrow += wrap(target - arrow) * Math.min(.78, 1 - Math.exp(-Math.min(.4, distance)/.215));
        valid = true;
        anchorX = x - (float)(.08 * dx / distance);
        anchorY = y - (float)(.08 * dy / distance);
    }

    private static double wrap(double a) { return Math.atan2(Math.sin(a), Math.cos(a)); }
    boolean known() { return valid; }
    float x() { return valid ? (float)Math.cos(arrow) : 0; }
    float y() { return valid ? (float)Math.sin(arrow) : 0; }

    // Integrate independently of the feed rate, so the camera moves between incoming poses.
    // The arrow responds first. Damped yaw and translation catch up without snapping.
    final class Chase {
        private double yaw, rate;
        private final double[] velocity = new double[3];
        private boolean initialized;

        void reset() { initialized = false; }

        boolean advance(float[] center, float[] position, double dt) {
            if (!initialized) {
                System.arraycopy(position, 0, center, 0, 3);
                velocity[0] = velocity[1] = velocity[2] = rate = 0;
                yaw = arrow;
                initialized = true;
            }
            dt = Math.max(0, Math.min(.3, dt));
            int steps = Math.max(1, (int)Math.ceil(dt / .012));
            double s = dt / steps;
            for (int n = 0; n < steps; n++) {
                double accel = 21.2 * wrap(arrow - yaw) - 9.2 * rate;
                rate += s * 5.5 * Math.tanh(accel / 5.5);
                rate = Math.max(-1.96, Math.min(1.96, rate));
                yaw += s * rate;
                for (int i = 0; i < 3; i++) {
                    double error = position[i] - center[i];
                    velocity[i] += s * ((i == 2 ? 28 : 93) * error - (i == 2 ? 10.6 : 19.3) * velocity[i]);
                    center[i] += s * velocity[i];
                }
            }
            for (int i = 0; i < 3; i++)
                if (Math.abs(position[i]-center[i]) > .002 || Math.abs(velocity[i]) > .005) return true;
            return Math.abs(wrap(arrow-yaw)) > .001 || Math.abs(rate) > .002;
        }

        float heading() { return (float)yaw; }
    }
}
