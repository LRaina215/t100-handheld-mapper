package dev.t100.scan;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import static android.opengl.GLES20.*;

/** A bevelled arrow with a clear shaft and a constant on-screen width, even in perspective. */
final class PoseArrow {
    static final float[] SHAPE = {2.16f,0, -.04f,-1, .10f,-.40f, -1.15f,-.40f,
                                 -1.36f,0, -1.15f,.40f, .10f,.40f, -.04f,1};
    private static final int OUTLINE = 0x071117, LIGHT = 0xb9ff55, SHADE = 0x51ce80;
    private final FloatBuffer mesh = ByteBuffer.allocateDirect(160 * 5 * 4)
            .order(ByteOrder.nativeOrder()).asFloatBuffer();
    private int program, position, color, origin, direction, pixelScale;

    private void put(float x, float y, int rgb) {
        mesh.put(x).put(y).put((rgb>>16)/255f).put(((rgb>>8)&255)/255f).put((rgb&255)/255f);
    }

    void create() {
        program = MapView.program(
                "attribute vec2 pos; attribute vec3 shade; varying vec3 c;"
                + "uniform vec2 origin, direction, unit; void main(){"
                + "vec2 p=direction*pos.x+vec2(-direction.y,direction.x)*pos.y;"
                + "gl_Position=vec4(origin+unit*p,0.,1.);c=shade;}",
                "precision mediump float; varying vec3 c; void main(){gl_FragColor=vec4(c,1.);}");
        position = glGetAttribLocation(program,"pos");
        color = glGetAttribLocation(program,"shade");
        origin = glGetUniformLocation(program,"origin");
        direction = glGetUniformLocation(program,"direction");
        pixelScale = glGetUniformLocation(program,"unit");

        mesh.clear();
        for (int i=0; i<SHAPE.length; i+=2) {
            int j=(i+2)%SHAPE.length;
            float x=SHAPE[i], y=SHAPE[i+1], a=SHAPE[j], b=SHAPE[j+1];
            float r=.19f/(float)Math.hypot(b-y,a-x), u=(y-b)*r, v=(a-x)*r;
            put(x+u,y+v,OUTLINE);put(x-u,y-v,OUTLINE);put(a+u,b+v,OUTLINE);
            put(a+u,b+v,OUTLINE);put(x-u,y-v,OUTLINE);put(a-u,b-v,OUTLINE);
            put(x-.18f,y,OUTLINE);put(x,y-.18f,OUTLINE);put(x+.18f,y,OUTLINE);
            put(x-.18f,y,OUTLINE);put(x,y+.18f,OUTLINE);put(x+.18f,y,OUTLINE);
        }
        for (int sign : new int[]{-1,1}) {
            int face=sign < 0 ? SHADE : LIGHT;
            put(2.16f,0,face); put(-.04f,sign,face); put(.10f,.40f*sign,face);
            put(2.16f,0,face); put(.10f,.40f*sign,face); put(-1.36f,0,face);
            put(-1.36f,0,face); put(.10f,.40f*sign,face); put(-1.15f,.40f*sign,face);
        }
        put(-1.18f,.13f,0xefffd8);put(1.8f,0,0xefffd8);put(-1.24f,-.065f,0xefffd8);
        mesh.flip();
    }

    void draw(float[] pose, TravelHeading heading, float[] vp, int width, int height, float stroke, float widthFactor) {
        float w = vp[3]*pose[0] + vp[7]*pose[1] + vp[11]*pose[2] + vp[15];
        if (width <= 0 || height <= 0 || w <= .001f) return;
        float x = (vp[0]*pose[0] + vp[4]*pose[1] + vp[8]*pose[2] + vp[12])/w;
        float y = (vp[1]*pose[0] + vp[5]*pose[1] + vp[9]*pose[2] + vp[13])/w;
        // Project a direction, including the perspective divide, without an arbitrary look-ahead.
        float dw = vp[3]*heading.x() + vp[7]*heading.y();
        float dx = width*(vp[0]*heading.x() + vp[4]*heading.y() - x*dw);
        float dy = height*(vp[1]*heading.x() + vp[5]*heading.y() - y*dw);
        float len = (float)Math.hypot(dx,dy);
        if (len < .0001f) return;
        glDisable(GL_DEPTH_TEST);
        glUseProgram(program);
        glUniform2f(origin,x,y);
        glUniform2f(direction,dx/len,dy/len);
        glUniform2f(pixelScale,widthFactor*stroke/width,widthFactor*stroke/height);
        glEnableVertexAttribArray(position);
        glEnableVertexAttribArray(color);
        mesh.position(0); glVertexAttribPointer(position,2,GL_FLOAT,false,20,mesh);
        mesh.position(2); glVertexAttribPointer(color,3,GL_FLOAT,false,20,mesh);
        glDrawArrays(GL_TRIANGLES,0,mesh.limit()/5);
        glDisableVertexAttribArray(position);
        glDisableVertexAttribArray(color);
    }
}
