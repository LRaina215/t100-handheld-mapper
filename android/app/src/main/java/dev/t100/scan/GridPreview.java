package dev.t100.scan;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Matrix;
import android.graphics.Path;
import android.graphics.RectF;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.View;
import java.nio.FloatBuffer;

/** Draw the Pi's trinary occupancy grid with crisp cells, fit-to-view, pinch and pan. */
final class GridPreview extends View {
    private Bitmap bitmap;
    private final RectF bounds = new RectF();
    private final Paint paint = new Paint();
    private final Paint edgePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private float[] frontiers = GridFrontiers.NONE;
    private boolean showFrontiers = true;
    private final ScaleGestureDetector pinch;
    private final GestureDetector drag;
    private float zoom = 1, offsetX, offsetY;
    private boolean expanded;
    private GridGeometry geometry;
    private final Matrix worldToImage = new Matrix();
    private final Path route = new Path(), recent = new Path(), symbol = new Path();
    private final Paint trackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float[] tailX = new float[60], tailY = new float[60];
    private String trackId = "";
    private int poseCount;
    private float startX, startY, x, y, headingX, headingY;

    GridPreview(Context context) {
        super(context);
        setBackgroundColor(0xff203038);
        edgePaint.setStrokeCap(Paint.Cap.ROUND);
        pinch = new ScaleGestureDetector(context, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override public boolean onScale(ScaleGestureDetector detector) {
                float next = Math.max(1, Math.min(16, zoom * detector.getScaleFactor()));
                float fx = detector.getFocusX() - getWidth() / 2f;
                float fy = detector.getFocusY() - getHeight() / 2f;
                offsetX = fx + (offsetX - fx) * next / zoom;
                offsetY = fy + (offsetY - fy) * next / zoom;
                zoom = next;
                invalidate();
                return true;
            }
        });
        drag = new GestureDetector(context, new GestureDetector.SimpleOnGestureListener() {
            @Override public boolean onDown(MotionEvent event) { return true; }
            @Override public boolean onScroll(MotionEvent a, MotionEvent b, float dx, float dy) {
                if (!pinch.isInProgress()) {
                    offsetX -= dx;
                    offsetY -= dy;
                    invalidate();
                }
                return true;
            }
        });
    }

    static float[] findFrontiers(Bitmap image) {
        int width = image.getWidth(), height = image.getHeight();
        byte[] cells = new byte[width * height];
        int[] row = new int[width];
        for (int y = 0; y < height; y++) {
            image.getPixels(row, 0, width, 0, y, width, 1);
            for (int x = 0; x < width; x++) {
                // RGB_565 rounds 254 (free) and 205 (unknown) slightly on some devices.
                int gray = row[x] & 255;
                cells[y * width + x] = gray > 235 ? GridFrontiers.FREE
                        : gray < 64 ? GridFrontiers.WALL : GridFrontiers.UNKNOWN;
            }
        }
        return GridFrontiers.find(cells, width, height);
    }

    void setFrame(Bitmap value, float[] openings, GridGeometry registration) {
        bitmap = value;
        geometry = registration;
        if (geometry != null) {
            // Undo the YAML origin's pose; PNG row zero is the top edge of the last grid row.
            float c = (float)(Math.cos(geometry.yaw) / geometry.resolution);
            float s = (float)(Math.sin(geometry.yaw) / geometry.resolution);
            float ox = (float)geometry.originX, oy = (float)geometry.originY;
            worldToImage.setValues(new float[]{c, s, -c*ox-s*oy, s, -c, geometry.height-s*ox+c*oy, 0, 0, 1});
        }
        frontiers = openings;
        invalidate();
    }

    void resetTrack(String savedId) {
        trackId = savedId;
        if (savedId.isEmpty() && geometry != null && geometry.live) geometry = null;
        poseCount = 0;
        route.rewind();
        if (expanded) invalidate();
    }

    void appendTrack(FloatBuffer poses, int count) {
        for (int i = 0; i < count; i++) {
            x = poses.get(); y = poses.get(); poses.get();
            float qx = poses.get(), qy = poses.get(), qz = poses.get(), qw = poses.get();
            if (poseCount == 0) {
                startX = x; startY = y;
                route.moveTo(x, y);
            } else route.lineTo(x, y);
            headingX = 1 - 2 * (qy*qy + qz*qz);
            headingY = 2 * (qx*qy + qw*qz);
            int index = poseCount++ % tailX.length;
            tailX[index] = x; tailY[index] = y;
        }
        if (expanded) invalidate();
    }

    void setShowFrontiers(boolean value) {
        showFrontiers = value;
        invalidate();
    }

    boolean hasFrontiers() { return frontiers.length != 0; }

    void setExpanded(boolean value) {
        expanded = value;
        setContentDescription(value ? "二维栅格，可双指缩放或拖动" : null);
    }

    void fit() {
        zoom = 1;
        offsetX = offsetY = 0;
        invalidate();
    }

    @Override protected void onDraw(Canvas canvas) {
        if (bitmap == null) return;
        float scale = zoom * Math.min((float)getWidth() / bitmap.getWidth(), (float)getHeight() / bitmap.getHeight());
        float w = scale * bitmap.getWidth(), h = scale * bitmap.getHeight();
        float maxX = Math.max(0, (w - getWidth()) / 2), maxY = Math.max(0, (h - getHeight()) / 2);
        offsetX = Math.max(-maxX, Math.min(maxX, offsetX));
        offsetY = Math.max(-maxY, Math.min(maxY, offsetY));
        float left = (getWidth() - w) / 2 + offsetX, top = (getHeight() - h) / 2 + offsetY;
        bounds.set(left, top, left + w, top + h);
        paint.setFilterBitmap(false);
        canvas.drawBitmap(bitmap, null, bounds, paint);
        boolean drawTrack = expanded && poseCount > 0 && geometry != null
                && (geometry.live ? trackId.isEmpty() : geometry.scanId.equals(trackId));
        if (!drawTrack && !(showFrontiers && hasFrontiers())) return;
        int save = canvas.save();
        canvas.clipRect(bounds);
        canvas.translate(left, top);
        canvas.scale(scale, scale);
        if (showFrontiers && hasFrontiers()) {
            // Keep the trace legible in the thumbnail; at high zoom show the individual boundary cells.
            float stroke = Math.max(1.2f, 1.55f * getResources().getDisplayMetrics().density / scale);
            edgePaint.setColor(0xffc45b0a);
            edgePaint.setStrokeWidth(stroke);
            canvas.drawPoints(frontiers, edgePaint);
        }
        if (drawTrack) {
            canvas.concat(worldToImage);
            drawRegisteredTrack(canvas, (float)geometry.resolution * getResources().getDisplayMetrics().density / scale);
        }
        canvas.restoreToCount(save);
    }

    private void drawRegisteredTrack(Canvas canvas, float unit) {
        trackPaint.setStyle(Paint.Style.STROKE);
        trackPaint.setStrokeWidth(3 * unit);
        trackPaint.setStrokeJoin(Paint.Join.ROUND);
        trackPaint.setColor(0xff192631);
        canvas.drawPath(route, trackPaint);
        trackPaint.setStrokeWidth(1.8f * unit);
        trackPaint.setColor(0xff406480);
        canvas.drawPath(route, trackPaint);
        recent.rewind();
        int first = Math.max(0, poseCount - tailX.length);
        for (int i = first; i < poseCount; i++) {
            int at = i % tailX.length;
            if (i == first) recent.moveTo(tailX[at], tailY[at]);
            else recent.lineTo(tailX[at], tailY[at]);
        }
        trackPaint.setColor(0xffff7833);
        canvas.drawPath(recent, trackPaint);
        symbol.rewind();
        float radius = 5 * unit;
        symbol.moveTo(startX, startY + radius);
        symbol.lineTo(startX + radius, startY);
        symbol.lineTo(startX, startY - radius);
        symbol.lineTo(startX - radius, startY);
        symbol.close();
        drawSymbol(canvas, 0xffffd152, unit);
        symbol.rewind();
        float norm = (float)Math.hypot(headingX, headingY);
        if (norm < 0.05f) symbol.addCircle(x, y, 5 * unit, Path.Direction.CW);
        else {
            float dx = 9 * unit * headingX / norm, dy = 9 * unit * headingY / norm;
            symbol.moveTo(x + dx, y + dy);
            symbol.lineTo(x - 0.64f*dx - 0.70f*dy, y - 0.64f*dy + 0.70f*dx);
            symbol.lineTo(x - 0.21f*dx, y - 0.21f*dy);
            symbol.lineTo(x - 0.64f*dx + 0.70f*dy, y - 0.64f*dy - 0.70f*dx);
            symbol.close();
        }
        drawSymbol(canvas, 0xff2effcc, unit);
    }

    private void drawSymbol(Canvas canvas, int color, float unit) {
        trackPaint.setStyle(Paint.Style.FILL_AND_STROKE);
        trackPaint.setStrokeWidth(2 * unit);
        trackPaint.setColor(0xff11232b);
        canvas.drawPath(symbol, trackPaint);
        trackPaint.setStyle(Paint.Style.FILL);
        trackPaint.setColor(color);
        canvas.drawPath(symbol, trackPaint);
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        if (!expanded) return false;
        pinch.onTouchEvent(event);
        drag.onTouchEvent(event);
        return true;
    }
}
