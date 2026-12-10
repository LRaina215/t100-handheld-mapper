package dev.t100.scan;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.View;

/** Draw the Pi's trinary occupancy grid with crisp cells, fit-to-view, pinch and pan. */
final class GridPreview extends View {
    private Bitmap bitmap;
    private final RectF bounds = new RectF();
    private final Paint paint = new Paint();
    private final ScaleGestureDetector pinch;
    private final GestureDetector drag;
    private float zoom = 1, offsetX, offsetY;
    private boolean expanded;

    GridPreview(Context context) {
        super(context);
        setBackgroundColor(0xff203038);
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

    void setBitmap(Bitmap value) {
        bitmap = value;
        invalidate();
    }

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
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        if (!expanded) return false;
        pinch.onTouchEvent(event);
        drag.onTouchEvent(event);
        return true;
    }
}
