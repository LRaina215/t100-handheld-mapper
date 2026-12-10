package dev.t100.scan;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Registration of a grid in its matching live or saved map frame. The image's first row is the top. */
final class GridGeometry {
    final String scanId;
    final boolean live;
    final int width, height;
    final double originX, originY, yaw, resolution;

    private GridGeometry(String id, boolean live, int width, int height, double x, double y, double yaw, double resolution) {
        this.scanId = id;
        this.live = live;
        this.width = width;
        this.height = height;
        this.originX = x;
        this.originY = y;
        this.yaw = yaw;
        this.resolution = resolution;
    }

    static GridGeometry read(String header, String id, boolean finished, int width, int height) {
        if (header == null) return null;
        try {
            JSONObject values = new JSONObject(header);
            JSONArray shape = values.getJSONArray("shape_rows_cols");
            if (!id.equals(values.getString("scan_id")) || shape.getInt(0) != height || shape.getInt(1) != width)
                return null;
            String frame = values.getString("frame");
            if (!(finished ? "map" : "live-z-up").equals(frame)) return null;
            JSONArray origin = values.getJSONArray("grid_origin");
            double x = origin.getDouble(0), y = origin.getDouble(1), yaw = origin.getDouble(2);
            double resolution = values.getDouble("resolution_m");
            if (!Double.isFinite(x) || !Double.isFinite(y) || !Double.isFinite(yaw)
                    || !Double.isFinite(resolution) || resolution <= 0) return null;
            return new GridGeometry(id, !finished, width, height, x, y, yaw, resolution);
        } catch (JSONException e) {
            return null;
        }
    }
}
