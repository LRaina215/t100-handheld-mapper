package dev.t100.scan;

import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.drawable.Drawable;

/** Small line icons drawn at the display's native density. */
final class HudGlyph extends Drawable {
    static final int CHASE=0, FOLLOW=1, ALL=2, PLAN=3, COLOR=4, ROOF=5, CUT=6, STOP=7;
    private final Paint ink = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path p = new Path();

    HudGlyph(int icon, int color, int size) {
        setBounds(0,0,size,size);
        ink.setColor(color);
        ink.setStyle(Paint.Style.STROKE);
        ink.setStrokeWidth(1.8f);
        ink.setStrokeCap(Paint.Cap.ROUND);
        ink.setStrokeJoin(Paint.Join.ROUND);
        switch(icon) {
            case CHASE:
                p.moveTo(21,3);p.lineTo(14,21);p.lineTo(11,13);p.lineTo(3,10);p.close();
                break;
            case FOLLOW: case ALL:
                for(int i=0;i<4;i++) {
                    int x=(i&1)==0?3:21, y=i<2?3:21;
                    p.moveTo(x,i<2?8:16);p.lineTo(x,y);p.lineTo(x==3?8:16,y);
                }
                if(icon==FOLLOW)p.addCircle(12,12,3.5f,Path.Direction.CW);
                break;
            case PLAN:
                p.moveTo(2,8);p.lineTo(12,3);p.lineTo(22,8);p.lineTo(12,13);p.close();
                p.moveTo(2,12);p.lineTo(12,17);p.lineTo(22,12);
                p.moveTo(2,16);p.lineTo(12,21);p.lineTo(22,16);
                break;
            case COLOR:
                p.moveTo(12,22);p.cubicTo(0,22,-2,3,12,2);p.cubicTo(23,2,26,16,17,16);
                p.cubicTo(10,15,18,22,12,22);p.close();
                for(int[] q:new int[][]{{7,10},{11,6},{16,7},{18,11}})
                    p.addCircle(q[0],q[1],.7f,Path.Direction.CW);
                break;
            case CUT: case ROOF:
                p.moveTo(2,12);p.quadTo(12,-3,22,12);p.quadTo(12,27,2,12);
                p.addCircle(12,12,3.5f,Path.Direction.CW);
                if(icon==CUT){p.moveTo(3,3);p.lineTo(21,21);}
                break;
            case STOP:
                ink.setStyle(Paint.Style.FILL);
                p.addRoundRect(3,3,21,21,3,3,Path.Direction.CW);
        }
    }

    @Override public void draw(Canvas canvas) {
        int save=canvas.save();
        canvas.translate(getBounds().left,getBounds().top);
        canvas.scale(getBounds().width()/24f,getBounds().height()/24f);
        canvas.drawPath(p,ink);
        canvas.restoreToCount(save);
    }
    @Override public void setAlpha(int value) {ink.setAlpha(value);}
    @Override public void setColorFilter(ColorFilter value) {ink.setColorFilter(value);}
    @Override public int getOpacity() {return PixelFormat.TRANSLUCENT;}
}
