package dev.t100.scan;

import android.content.Context;
import android.os.SystemClock;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Matrix;
import android.graphics.Path;
import android.graphics.RectF;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.View;
import java.nio.FloatBuffer;
import java.util.Collections;
import java.util.List;

/** Draw the Pi's trinary occupancy grid with crisp cells, fit-to-view, pinch and pan. */
final class GridPreview extends View {
    static final int DARK = 0xff0b1921, FREE = 0xff365a64, OBSTACLE = 0xffd1e5de;
    private static final int RECENT_POSES = 256;
    private static final long RECENT_MS = 10_000;
    static final class Frame {
        final Bitmap image;
        final GridGeometry geometry;
        final List<float[]> openings;
        final Path[] contours;
        final int free, occupied;
        final RectF observed;

        Frame(Bitmap image, GridGeometry geometry, List<float[]> openings, int free, int occupied, RectF observed) {
            this.image = image;
            this.geometry = geometry;
            this.openings = openings;
            this.free = free;
            this.occupied = occupied;
            this.observed = observed;
            contours = new Path[openings.size()];
            for (int i = 0; i < contours.length; i++) {
                float[] xy = openings.get(i);
                Path p = new Path();
                p.moveTo(xy[0], xy[1]);
                for (int j = 2; j < xy.length; j += 2) p.lineTo(xy[j], xy[j+1]);
                contours[i] = p;
            }
        }
    }

    private Frame frame;
    private final RectF bounds = new RectF();
    private final Paint paint = new Paint();
    private final Paint edgePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Matrix imageToScreen = new Matrix();
    private final Path screenEdge = new Path();
    private List<GridFrontiers.Opening> suggestions = Collections.emptyList();
    private int frontierCount;
    private final float density;
    private final DashPathEffect smallDash, fullDash;
    private boolean showFrontiers = true;
    private final ScaleGestureDetector pinch;
    private final GestureDetector drag;
    private float zoom = 1, offsetX, offsetY;
    private boolean expanded;
    private final Matrix worldToImage = new Matrix();
    private final Path route = new Path(), recent = new Path(), symbol = new Path();
    private final Paint trackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float[] tailX = new float[RECENT_POSES], tailY = new float[RECENT_POSES];
    private final long[] tailTime = new long[RECENT_POSES];
    private int tailStart, tailSize;
    private String trackId = "";
    private int poseCount;
    private float startX, startY, x, y, headingX, headingY;

    GridPreview(Context context) {
        super(context);
        density = getResources().getDisplayMetrics().density;
        setBackgroundColor(DARK);
        smallDash = new DashPathEffect(new float[]{3.2f*density, 2.2f*density}, 0);
        fullDash = new DashPathEffect(new float[]{5.5f*density, 3.0f*density}, 0);
        paint.setFilterBitmap(false);
        edgePaint.setStyle(Paint.Style.STROKE);
        edgePaint.setStrokeCap(Paint.Cap.ROUND);
        edgePaint.setStrokeJoin(Paint.Join.ROUND);
        edgePaint.setColor(0xfff36aa6);
        trackPaint.setStrokeJoin(Paint.Join.ROUND);
        trackPaint.setStrokeCap(Paint.Cap.ROUND);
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

    /** Called once per downloaded PNG on the grid worker, before it reaches the UI thread. */
    static Frame prepare(Bitmap source, GridGeometry geometry) {
        int width = source.getWidth(), height = source.getHeight();
        int[] pixels = new int[width*height];
        source.getPixels(pixels, 0, width, 0, 0, width, height);
        byte[] cells = geometry == null ? null : new byte[pixels.length];
        int free = 0, occupied = 0, left = width, right = 0, top = height, bottom = 0;
        for (int i = 0; i < pixels.length; i++) {
            int gray = pixels[i] & 255; // RGB_565 can round 205/254 slightly.
            byte cell = gray > 235 ? GridFrontiers.FREE : gray < 64 ? GridFrontiers.WALL : GridFrontiers.UNKNOWN;
            if (cells != null) cells[i] = cell;
            if (cell == GridFrontiers.FREE) free++;
            else if (cell == GridFrontiers.WALL) occupied++;
            if (cell != GridFrontiers.UNKNOWN) {
                int x = i % width, y = i / width;
                left = Math.min(left, x); right = Math.max(right, x+1);
                top = Math.min(top, y); bottom = Math.max(bottom, y+1);
            }
            pixels[i] = cell == GridFrontiers.FREE ? FREE : cell == GridFrontiers.WALL ? OBSTACLE : DARK;
        }
        Bitmap screen = Bitmap.createBitmap(pixels, width, height, Bitmap.Config.ARGB_8888);
        List<float[]> openings = cells == null ? Collections.emptyList() :
                GridFrontiers.find(cells, width, height, geometry.resolution);
        RectF observed = new RectF(0,0,width,height);
        if (geometry != null && free + occupied > 0) {
            float ppm = (float)(1 / geometry.resolution);
            float dx = Math.max(1.5f*ppm, (10*ppm - (right-left))/2);
            float dy = Math.max(1.5f*ppm, (9*ppm - (bottom-top))/2);
            observed.set(left-dx, top-dy, right+dx, bottom+dy);
        }
        return new Frame(screen, geometry, openings, free, occupied, observed);
    }

    void setFrame(Frame value) {
        Frame previous = frame;
        frame = value;
        GridGeometry geometry = frame == null ? null : frame.geometry;
        if (geometry != null) {
            float c = (float)(Math.cos(geometry.yaw) / geometry.resolution);
            float s = (float)(Math.sin(geometry.yaw) / geometry.resolution);
            float ox = (float)geometry.originX, oy = (float)geometry.originY;
            worldToImage.setValues(new float[]{c, s, -c*ox-s*oy, s, -c, geometry.height-s*ox+c*oy, 0, 0, 1});
        }
        frontierCount = 0;
        if (geometry == null) suggestions = Collections.emptyList();
        else {
            if (previous == null || previous.geometry == null
                    || !geometry.scanId.equals(previous.geometry.scanId)
                    || geometry.live != previous.geometry.live) suggestions = Collections.emptyList();
            double extent = geometry.height * geometry.resolution;
            suggestions = GridFrontiers.stabilize(frame.openings, geometry.resolution,
                    geometry.originX - extent*Math.sin(geometry.yaw),
                    geometry.originY + extent*Math.cos(geometry.yaw), geometry.yaw, geometry.live, suggestions);
            for (GridFrontiers.Opening p : suggestions) if (p.active) frontierCount++;
        }
        invalidate();
    }

    void resetTrack(String savedId) {
        trackId = savedId;
        // An incoming stream reset invalidates the previous live frame as well as its poses.
        if (savedId.isEmpty() && frame != null && frame.geometry != null && frame.geometry.live) frame = null;
        poseCount = 0;
        headingX = headingY = 0;
        tailStart = 0;
        tailSize = 0;
        route.rewind();
        invalidate();
    }

    void appendTrack(FloatBuffer poses, int count, boolean liveIncrement, float forwardX, float forwardY) {
        headingX = forwardX;
        headingY = forwardY;
        long now = SystemClock.elapsedRealtime();
        if (!liveIncrement) tailSize = 0;
        // SavedView sends the whole ordered route without timestamps. Highlight its final approach.
        int savedTail = trackId.isEmpty() ? count : Math.max(0, count - 100);
        for (int i = 0; i < count; i++) {
            x = poses.get(); y = poses.get();
            poses.position(poses.position() + 5); // Z and body orientation are not needed for the 2-D track.
            if (poseCount == 0) {
                startX = x; startY = y;
                route.moveTo(x, y);
            } else route.lineTo(x, y);
            poseCount++;
            if (liveIncrement || i >= savedTail) {
                int index = (tailStart + tailSize) % RECENT_POSES;
                tailX[index] = x;
                tailY[index] = y;
                tailTime[index] = now;
                if (tailSize < RECENT_POSES) tailSize++;
                else tailStart = (tailStart + 1) % RECENT_POSES;
            }
        }
        invalidate();
    }

    private boolean registered() {
        if (frame == null || poseCount == 0 || frame.geometry == null) return false;
        return frame.geometry.live ? trackId.isEmpty() : frame.geometry.scanId.equals(trackId);
    }

    void setShowFrontiers(boolean value) {
        showFrontiers = value;
        invalidate();
    }

    String frontierHint() {
        return frame == null ? "等待新帧" : GridFrontiers.hint(frontierCount, frame.free, frame.occupied);
    }
    boolean hasFrame() { return frame != null; }

    void setExpanded(boolean value) {
        expanded = value;
        invalidate();
        setContentDescription(value ? "二维栅格，可双指缩放或拖动" : null);
    }

    void fit() {
        zoom = 1;
        offsetX = offsetY = 0;
        invalidate();
    }

    @Override protected void onDraw(Canvas canvas) {
        if (frame == null) return;
        Bitmap bitmap = frame.image;
        float available = expanded ? Math.max(getHeight() * .55f, getHeight() - 124 * density) : getHeight();
        float scale = zoom * Math.min((float)getWidth() / bitmap.getWidth(), available / bitmap.getHeight());
        float w = scale * bitmap.getWidth(), h = scale * bitmap.getHeight();
        float maxX = Math.max(0, (w - getWidth()) / 2), maxY = Math.max(0, (h - getHeight()) / 2);
        offsetX = Math.max(-maxX, Math.min(maxX, offsetX));
        offsetY = Math.max(-maxY, Math.min(maxY, offsetY));
        float left = (getWidth() - w) / 2 + offsetX, top = (getHeight() - h) / 2 + offsetY;
        if (!expanded) {
            // Fit the observed part of the map as the Pi's unknown canvas expands.
            RectF area = frame.observed;
            scale = Math.min(getWidth()/area.width(),getHeight()/area.height());
            left = getWidth()*.5f - scale*area.centerX();
            top = getHeight()*.5f - scale*area.centerY();
            w = scale * bitmap.getWidth(); h = scale * bitmap.getHeight();
        }
        bounds.set(left, top, left + w, top + h);
        canvas.drawBitmap(bitmap, null, bounds, paint);
        int save = canvas.save();
        canvas.clipRect(bounds);
        if (showFrontiers && frontierCount > 0) {
            imageToScreen.setScale(scale, scale);
            imageToScreen.postTranslate(left, top);
            for (GridFrontiers.Opening p : suggestions) {
                if (!p.active) continue;
                frame.contours[p.index].transform(imageToScreen, screenEdge);
                double near = expanded ? 1 : .62 + .38/(1+Math.exp(Math.hypot(p.x-x,p.y-y)-4));
                edgePaint.setColor(0xaa170e22);
                edgePaint.setAlpha((int)(170*near));
                edgePaint.setPathEffect(null);
                edgePaint.setStrokeWidth((expanded ? 5 : 3.3f)*density);
                canvas.drawPath(screenEdge, edgePaint);
                edgePaint.setColor(0xffff8fbf);
                edgePaint.setAlpha((int)(255*near));
                edgePaint.setPathEffect(expanded ? fullDash : smallDash);
                edgePaint.setStrokeWidth((expanded ? 2.9f : 2)*density);
                canvas.drawPath(screenEdge, edgePaint);
            }
        }
        if (!registered()) { canvas.restoreToCount(save); return; }
        canvas.translate(left, top);
        canvas.scale(scale, scale);
        canvas.concat(worldToImage);
        float unit = (float)frame.geometry.resolution * density / scale;
        drawRegisteredTrack(canvas, unit * (expanded ? 1f : .66f));
        canvas.restoreToCount(save);
    }

    private void drawRegisteredTrack(Canvas canvas, float unit) {
        trackPaint.setStyle(Paint.Style.STROKE);
        trackPaint.setStrokeWidth(3.8f * unit);
        trackPaint.setColor(0xff142027);
        canvas.drawPath(route, trackPaint);
        trackPaint.setStrokeWidth(1.6f * unit);
        trackPaint.setColor(0xffa8b5bd);
        canvas.drawPath(route, trackPaint);
        recent.rewind();
        long cutoff = SystemClock.elapsedRealtime() - RECENT_MS;
        while (trackId.isEmpty() && tailSize > 0 && tailTime[tailStart] < cutoff) {
            tailStart = (tailStart + 1) % RECENT_POSES;
            tailSize--;
        }
        for (int i = 0; i < tailSize; i++) {
            int at = (tailStart + i) % RECENT_POSES;
            if (i == 0) recent.moveTo(tailX[at], tailY[at]);
            else recent.lineTo(tailX[at], tailY[at]);
        }
        float recentWidth = 2.7f * unit;
        trackPaint.setStrokeWidth(recentWidth);
        trackPaint.setColor(0xfff2f7f8);
        canvas.drawPath(recent, trackPaint);
        symbol.rewind();
        float radius = .83f * recentWidth;
        symbol.moveTo(startX, startY + radius);
        symbol.lineTo(startX + radius, startY);
        symbol.lineTo(startX, startY - radius);
        symbol.lineTo(startX - radius, startY);
        symbol.close();
        trackPaint.setStyle(Paint.Style.STROKE);
        trackPaint.setStrokeWidth(.52f * recentWidth);
        trackPaint.setColor(DARK);
        canvas.drawPath(symbol, trackPaint);
        trackPaint.setStrokeWidth(.32f * recentWidth);
        trackPaint.setColor(0xfff2f7f8);
        canvas.drawPath(symbol, trackPaint);
        symbol.rewind();
        float norm = (float)Math.hypot(headingX, headingY);
        if (norm < 0.05f) symbol.addCircle(x, y, .40f * recentWidth, Path.Direction.CW);
        else {
            float scale = 1.225f * recentWidth;
            float dx = scale * headingX / norm, dy = scale * headingY / norm;
            for (int i=0; i<PoseArrow.SHAPE.length; i+=2) {
                float u=PoseArrow.SHAPE[i], v=PoseArrow.SHAPE[i+1];
                float px=x+u*dx-v*dy, py=y+u*dy+v*dx;
                if (i==0) symbol.moveTo(px,py);
                else symbol.lineTo(px,py);
            }
            symbol.close();
        }
        drawSymbol(canvas, 0xffb9ff55, recentWidth);
    }

    private void drawSymbol(Canvas canvas, int color, float strokeWidth) {
        trackPaint.setStyle(Paint.Style.FILL_AND_STROKE);
        trackPaint.setStrokeWidth(.12f * strokeWidth);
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
