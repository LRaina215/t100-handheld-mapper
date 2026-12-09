package dev.t100.scan;

import android.content.Context;
import android.opengl.GLSurfaceView;
import android.opengl.Matrix;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import javax.microedition.khronos.egl.EGLConfig;
import javax.microedition.khronos.opengles.GL10;
import static android.opengl.GLES20.*;

final class MapView extends GLSurfaceView implements GLSurfaceView.Renderer {
    private FloatBuffer cloud = buffer(300000 * 3);
    private FloatBuffer trail = buffer(24000 * 3);
    private final FloatBuffer axes = buffer(18);
    private final float[] view = new float[16], proj = new float[16], vp = new float[16];
    private final float[] last = new float[7], center = new float[3];
    private int count, poses, program, coord, transform, mode, tint, heightRef;
    private static final float DEFAULT_RANGE = 3.2f, DEFAULT_RISE = 0.8f;
    private static final float ROOF_MARGIN = 0.8f;
    private static final float VERTICAL_FOV = 52f, OVERVIEW_FILL = 0.82f;
    private float followRange = DEFAULT_RANGE, followRise = DEFAULT_RISE;
    private int roofLimit, cutRoof, planUniform;
    private boolean hideRoof = true;
    private float yaw = 0.9f, pitch = 0.53f, distance = 9f, fingerX, fingerY;
    private enum Camera { FOLLOW, OVERVIEW, PLAN }
    private Camera camera = Camera.FOLLOW;
    private boolean pinched, fitPlan = true;
    private final float[] planProjection = new float[16];
    private float minX, maxX, minY, maxY, planX, planY, halfHeight = 3, aspect = 1;
    private volatile float horizontalOffset;

    float horizontalOffset() { return horizontalOffset; }
    private final ScaleGestureDetector pinch;

    MapView(Context ctx) {
        super(ctx);
        setEGLContextClientVersion(2);
        setPreserveEGLContextOnPause(true);
        setRenderer(this);
        setRenderMode(RENDERMODE_WHEN_DIRTY);
        pinch = new ScaleGestureDetector(ctx, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override public boolean onScale(ScaleGestureDetector d) {
                final float factor = d.getScaleFactor();
                pinched = true;
                queueEvent(() -> {
                    if (camera == Camera.PLAN) {
                        fitPlan = false;
                        halfHeight = clamp(halfHeight / factor, 0.5f, 5000f);
                    } else if (camera == Camera.FOLLOW) followRange = clamp(followRange / factor, 0.6f, 20f);
                    else distance = clamp(distance / factor, 0.5f, 500f);
                });
                requestRender(); return true;
            }
        });
    }
    private static FloatBuffer buffer(int floats) {
        return ByteBuffer.allocateDirect(floats * 4).order(ByteOrder.nativeOrder()).asFloatBuffer();
    }
    private static float clamp(float v, float lo, float hi) { return Math.max(lo, Math.min(hi, v)); }
    void resetMap() {
        minX = minY = Float.POSITIVE_INFINITY;
        maxX = maxY = Float.NEGATIVE_INFINITY;
        horizontalOffset = 0;
        fitPlan = true;
        count = poses = 0; cloud.clear(); trail.clear(); axes.clear();
    }
    void points(FloatBuffer data, int n) {
        if (count+n > cloud.capacity()/3) return;
        cloud.position(count*3); cloud.put(data); count+=n;
    }
    void trajectory(FloatBuffer data, int n) {
        if (poses+n > trail.capacity()/3) return;
        trail.position(poses*3);
        for (int i = 0; i < n; i++) {
            data.get(last);
            trail.put(last, 0, 3);
            minX = Math.min(minX, last[0]); maxX = Math.max(maxX, last[0]);
            minY = Math.min(minY, last[1]); maxY = Math.max(maxY, last[1]);
        }
        horizontalOffset = (float)Math.hypot(last[0] - trail.get(0), last[1] - trail.get(1));
        poses+=n;
        if(camera == Camera.FOLLOW) System.arraycopy(last,0,center,0,3);
    }
    void showSavedView(SavedView saved) {
        if (saved.pointCount > cloud.capacity()/3) cloud = buffer(saved.pointCount*3);
        if (saved.poseCount > trail.capacity()/3) trail = buffer(saved.poseCount*3);
        resetMap();
        points(saved.points, saved.pointCount);
        trajectory(saved.poses, saved.poseCount);
        if (camera == Camera.OVERVIEW) fitOverview();
    }
    void followPose() {
        queueEvent(() -> {
            camera = Camera.FOLLOW;
            followRise = DEFAULT_RISE;
            followRange = DEFAULT_RANGE;
            if (poses > 0) System.arraycopy(last, 0, center, 0, 3);
        });
        requestRender();
    }
    void setHideRoof(boolean hidden) {
        queueEvent(() -> {
            hideRoof = hidden;
            if (camera == Camera.OVERVIEW) fitOverview();
        });
        requestRender();
    }
    void planView() {
        queueEvent(() -> { camera = Camera.PLAN; fitPlan = true; });
        requestRender();
    }
    void overview() {
        queueEvent(() -> {
            if (count == 0 && poses == 0) return;
            camera = Camera.OVERVIEW;
            fitOverview();
        });
        requestRender();
    }

    private void fitOverview() {
        if (count == 0 && poses == 0) return;

        // The three basis vectors are camera right, up, and toward the eye.
        float cosYaw = (float)Math.cos(yaw), sinYaw = (float)Math.sin(yaw);
        float cosPitch = (float)Math.cos(pitch), sinPitch = (float)Math.sin(pitch);
        float backX = cosYaw * cosPitch, backY = sinYaw * cosPitch;
        float upX = -cosYaw * sinPitch, upY = -sinYaw * sinPitch;
        float vertical = OVERVIEW_FILL * (float)Math.tan(Math.toRadians(VERTICAL_FOV / 2));
        float horizontal = vertical * aspect;
        float roof = hideRoof && poses > 0 ? last[2] + ROOF_MARGIN : Float.POSITIVE_INFINITY;

        float minRight = Float.POSITIVE_INFINITY, minUp = Float.POSITIVE_INFINITY;
        float minBack = Float.POSITIVE_INFINITY;
        float maxRight = Float.NEGATIVE_INFINITY, maxUp = Float.NEGATIVE_INFINITY;
        float maxBack = Float.NEGATIVE_INFINITY;
        float rightEdge = Float.NEGATIVE_INFINITY, leftEdge = Float.NEGATIVE_INFINITY;
        float topEdge = Float.NEGATIVE_INFINITY, bottomEdge = Float.NEGATIVE_INFINITY;
        for (int layer = 0; layer < 2; layer++) {
            FloatBuffer points = layer == 0 ? cloud : trail;
            int length = (layer == 0 ? count : poses) * 3;
            for (int i = 0; i < length; i += 3) {
                float x = points.get(i), y = points.get(i + 1), z = points.get(i + 2);
                if (layer == 0 && z > roof) continue;
                float right = -sinYaw * x + cosYaw * y;
                float up = upX * x + upY * y + cosPitch * z;
                float back = backX * x + backY * y + sinPitch * z;
                minRight = Math.min(minRight, right); maxRight = Math.max(maxRight, right);
                minUp = Math.min(minUp, up); maxUp = Math.max(maxUp, up);
                minBack = Math.min(minBack, back); maxBack = Math.max(maxBack, back);

                // Each projected edge sets a minimum eye distance under perspective.
                rightEdge = Math.max(rightEdge, back + right / horizontal);
                leftEdge = Math.max(leftEdge, back - right / horizontal);
                topEdge = Math.max(topEdge, back + up / vertical);
                bottomEdge = Math.max(bottomEdge, back - up / vertical);
            }
        }
        if (!Float.isFinite(maxBack)) return;

        float right = (minRight + maxRight) / 2;
        float up = (minUp + maxUp) / 2;
        float back = (minBack + maxBack) / 2;
        center[0] = -sinYaw * right + upX * up + backX * back;
        center[1] = cosYaw * right + upY * up + backY * back;
        center[2] = cosPitch * up + sinPitch * back;
        float fitWidth = Math.max(rightEdge - right / horizontal, leftEdge + right / horizontal);
        float fitHeight = Math.max(topEdge - up / vertical, bottomEdge + up / vertical);
        distance = clamp(Math.max(Math.max(fitWidth, fitHeight), maxBack + 0.1f) - back, 2f, 500f);
    }

    @Override public boolean onTouchEvent(MotionEvent e) {
        pinch.onTouchEvent(e);
        int action=e.getActionMasked();
        if(action==MotionEvent.ACTION_DOWN) {pinched=false;fingerX=e.getX();fingerY=e.getY();}
        if(action==MotionEvent.ACTION_MOVE && e.getPointerCount()==1 && !pinched) {
            final float dx=e.getX()-fingerX, dy=e.getY()-fingerY;
            fingerX=e.getX(); fingerY=e.getY();
            final float pixelFraction = 1f / Math.max(1, getHeight());
            queueEvent(() -> {
                if (camera == Camera.PLAN) {
                    if (dx != 0 || dy != 0) {
                        fitPlan = false;
                        float metersPerPixel = 2f * halfHeight * pixelFraction;
                        planX -= dx * metersPerPixel;
                        planY += dy * metersPerPixel;
                    }
                    return;
                }
                yaw -= dx * 0.006f;
                if (camera == Camera.FOLLOW) followRise = clamp(followRise + dy * 3f * pixelFraction, 0.1f, 2.5f);
                else pitch = clamp(pitch + dy * 0.006f, -1.47f, 1.47f);
            });
            requestRender();
        }
        return true;
    }
    private static int shader(int kind,String src) {
        int s=glCreateShader(kind); glShaderSource(s,src); glCompileShader(s);
        int[] ok=new int[1]; glGetShaderiv(s,GL_COMPILE_STATUS,ok,0);
        if(ok[0]==0) throw new IllegalStateException(glGetShaderInfoLog(s)); return s;
    }
    @Override public void onSurfaceCreated(GL10 unused,EGLConfig cfg) {
        String vs="attribute vec3 pos;uniform mat4 vp;uniform float m,z0,roof,cut,plan;uniform vec3 tint;varying vec3 c;void main(){gl_Position=(m<0.5 && cut>0.5 && pos.z>roof)?vec4(2.0,2.0,2.0,1.0):vp*vec4(pos,1.0);gl_PointSize=m<0.5?mix(3.0,2.0,plan):14.0;float h=clamp((pos.z-z0+1.5)/3.0,0.0,1.0);c=m<0.5?mix(mix(vec3(0.08,0.48,0.83),vec3(0.18,0.94,0.79),min(1.0,2.0*h)),vec3(1.0,0.72,0.30),max(0.0,2.0*h-1.0))*mix(1.0,0.52,plan):tint;}";
        int vert=shader(GL_VERTEX_SHADER,vs), frag=shader(GL_FRAGMENT_SHADER,"precision mediump float;varying vec3 c;void main(){gl_FragColor=vec4(c,1.0);}");
        program=glCreateProgram();glAttachShader(program,vert);glAttachShader(program,frag);glLinkProgram(program);
        int[] ok=new int[1];glGetProgramiv(program,GL_LINK_STATUS,ok,0);
        if(ok[0]==0) throw new IllegalStateException(glGetProgramInfoLog(program));
        glDeleteShader(vert);glDeleteShader(frag);
        coord=glGetAttribLocation(program,"pos");transform=glGetUniformLocation(program,"vp");mode=glGetUniformLocation(program,"m");tint=glGetUniformLocation(program,"tint");heightRef=glGetUniformLocation(program,"z0");
        planUniform = glGetUniformLocation(program, "plan");
        roofLimit = glGetUniformLocation(program, "roof");
        cutRoof = glGetUniformLocation(program, "cut");
        glClearColor(0.028f,0.052f,0.074f,1f);
    }
    @Override public void onSurfaceChanged(GL10 unused,int w,int h){
        aspect = (float)w / Math.max(1, h);
        glViewport(0,0,w,h); Matrix.perspectiveM(proj,0,VERTICAL_FOV,aspect,0.03f,1300f);
        if (camera == Camera.OVERVIEW) fitOverview();
    }
    private void draw(FloatBuffer b,int n,int primitive,int first) {
        b.position(0);glVertexAttribPointer(coord,3,GL_FLOAT,false,0,b);glDrawArrays(primitive,first,n);
    }
    @Override public void onDrawFrame(GL10 unused) {
        glClear(GL_COLOR_BUFFER_BIT|GL_DEPTH_BUFFER_BIT); glUseProgram(program);
        if (camera == Camera.PLAN) {
            if (fitPlan && poses > 0) {
                planX = (minX + maxX) * 0.5f;
                planY = (minY + maxY) * 0.5f;
                halfHeight = Math.max(3f, Math.max((maxX-minX)/aspect, maxY-minY) * 0.68f);
            }
            Matrix.orthoM(planProjection, 0, -halfHeight*aspect, halfHeight*aspect,
                    -halfHeight, halfHeight, -1300f, 1300f);
            Matrix.setIdentityM(view, 0);
            Matrix.translateM(view, 0, -planX, -planY, -last[2]);
            Matrix.multiplyMM(vp, 0, planProjection, 0, view, 0);
        } else {
            boolean following = camera == Camera.FOLLOW;
            float flat = following ? followRange : distance * (float)Math.cos(pitch);
            float rise = following ? followRise : distance * (float)Math.sin(pitch);
            Matrix.setLookAtM(view,0,center[0]+flat*(float)Math.cos(yaw),center[1]+flat*(float)Math.sin(yaw),
                    center[2]+rise,center[0],center[1],center[2],0,0,1);
            Matrix.multiplyMM(vp,0,proj,0,view,0);
        }
        glUniformMatrix4fv(transform,1,false,vp,0);
        glEnableVertexAttribArray(coord);glEnable(GL_DEPTH_TEST);glUniform1f(heightRef,poses>0?last[2]:0);glUniform1f(mode,0);
        glUniform1f(planUniform, camera == Camera.PLAN ? 1f : 0f);
        glUniform1f(roofLimit, last[2] + ROOF_MARGIN);
        glUniform1f(cutRoof, hideRoof && poses > 0 ? 1f : 0f);
        if(count>0)draw(cloud,count,GL_POINTS,0);
        if(poses>0){
            glDisable(GL_DEPTH_TEST);glUniform1f(mode,1);glUniform3f(tint,1f,0.46f,0.28f);
            glLineWidth(3);draw(trail,poses,GL_LINE_STRIP,0);
            if (camera == Camera.PLAN) {
                glUniform3f(tint,0.45f,1f,0.79f); draw(trail,1,GL_POINTS,0);
                glUniform3f(tint,1f,0.46f,0.28f); draw(trail,1,GL_POINTS,poses-1);
                glDisableVertexAttribArray(coord);
                return;
            }
            draw(trail,1,GL_POINTS,poses-1);
            float x=last[3],y=last[4],z=last[5],w=last[6];
            float[] basis={1-2*(y*y+z*z),2*(x*y+w*z),2*(x*z-w*y),2*(x*y-w*z),1-2*(x*x+z*z),2*(y*z+w*x),2*(x*z+w*y),2*(y*z-w*x),1-2*(x*x+y*y)};
            axes.clear();
            for(int a=0;a<3;a++){axes.put(last,0,3);for(int j=0;j<3;j++)axes.put(last[j]+basis[3*a+j]*0.45f);}
            for(int a=0;a<3;a++){glUniform3f(tint,a==0?1:.15f,a==1?1:.25f,a==2?1:.2f);draw(axes,2,GL_LINES,2*a);}
        }
        glDisableVertexAttribArray(coord);
    }
}
