package dev.t100.scan;

import android.content.Context;
import android.opengl.GLSurfaceView;
import android.opengl.Matrix;
import android.os.SystemClock;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.nio.FloatBuffer;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.microedition.khronos.egl.EGLConfig;
import javax.microedition.khronos.opengles.GL10;
import static android.opengl.GLES20.*;

final class MapView extends GLSurfaceView implements GLSurfaceView.Renderer {
    private FloatBuffer cloud = buffer(300000 * 3);
    private FloatBuffer trail = buffer(24000 * 3);
    // Two strip vertices per pose: xyz, tangent xyz, and side. The vertex shader applies the pixel width.
    private static final int STRIP_FLOATS = 7;
    private FloatBuffer strip = buffer(24000 * 2 * STRIP_FLOATS);
    private final FloatBuffer marker = buffer(30);
    private final float[] identity = new float[16], p0 = new float[4], p1 = new float[4];
    private final float density;
    private float fixedHeight, floorZ;
    private boolean floorMeasured;
    private int nextFloorSample = 500;
    private int pointSize;
    private int freshness, cloudVbo, gpuCapacity, uploaded;
    private static final long FADE_MS = 4000;
    private static final class Batch {
        final int first;
        int end;
        final long at;
        Batch(int first, int end, long at) { this.first = first; this.end = end; this.at = at; }
    }
    private final ArrayDeque<Batch> fresh = new ArrayDeque<>();
    private final AtomicBoolean tickPending = new AtomicBoolean();
    private final Runnable tick = () -> { tickPending.set(false); requestRender(); };
    private boolean liveTail, savedScene;
    private long lastFrameMs;
    private long[] poseTimes = new long[24000];
    private int recentStart, returnStart, returnEnd;
    private long nextReturnCheck, lastReturnCue;
    private volatile long returnUntil;
    private boolean nearOldRoute;
    private volatile float metresPerPixel;
    private float focusX, focusY;
    private int fittedCloudCount = -1;
    private float[] planCloudBounds;
    private int tangentSide, screenSize, stroke;
    private final float[] view = new float[16], proj = new float[16], vp = new float[16];
    private final float[] last = new float[7], center = new float[3];
    private int count, poses, program, coord, transform, mode, tint, heightRef;
    private static final float DEFAULT_RANGE = 11.3f, DEFAULT_RISE = 6.8f;
    private static final float ROOF_MARGIN = 1.35f;
    private static final float VERTICAL_FOV = 52f, OVERVIEW_FILL = 0.82f;
    private float followRange = DEFAULT_RANGE, followRise = DEFAULT_RISE;
    private int roofLimit, cutRoof;
    private boolean hideRoof = true;
    private float yaw = -2.12f, pitch = 0.53f, distance = 9f, fingerX, fingerY;
    enum Camera { FOLLOW, OVERVIEW, PLAN }
    private volatile Camera camera = Camera.FOLLOW;
    private boolean pinched, fitPlan = true, frameAllReturns;
    private final float[] planProjection = new float[16];
    private float minX, maxX, minY, maxY, planX, planY, halfHeight = 3, aspect = 1;
    private volatile float horizontalOffset;

    Camera camera() { return camera; }
    float horizontalOffset() { return horizontalOffset; }
    float metresPerPixel() { return metresPerPixel; }
    boolean revisiting() { return SystemClock.elapsedRealtime() < returnUntil; }
    void endSnapshot() { liveTail = true; }
    private final ScaleGestureDetector pinch;

    MapView(Context ctx) {
        super(ctx);
        density = getResources().getDisplayMetrics().density;
        Matrix.setIdentityM(identity, 0);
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
                    } else if (camera == Camera.FOLLOW) {
                        float next = clamp(followRange / factor, 0.6f, 60f);
                        followRise *= next / followRange;
                        followRange = next;
                    }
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
        fittedCloudCount = -1;
        planCloudBounds = null;
        count = poses = 0; cloud.clear(); trail.clear();
        fixedHeight = 0; floorZ = -1.2f; floorMeasured = false; nextFloorSample = 500;
        fresh.clear(); uploaded = recentStart = 0;
        liveTail = savedScene = nearOldRoute = false;
        returnUntil = lastReturnCue = nextReturnCheck = lastFrameMs = 0;
    }
    void points(FloatBuffer data, int n) {
        if (n <= 0 || count+n > cloud.capacity()/3) return;
        if (liveTail) {
            long now = SystemClock.elapsedRealtime();
            Batch tail = fresh.peekLast();
            if (tail != null && now - tail.at < 100) tail.end = count+n;
            else fresh.addLast(new Batch(count, count+n, now));
        }
        cloud.position(count*3); cloud.put(data); count+=n;
    }
    void trajectory(FloatBuffer data, int n) {
        if (n <= 0 || poses+n > trail.capacity()/3) return;
        long now = SystemClock.elapsedRealtime();
        trail.position(poses*3);
        for (int i = 0; i < n; i++) {
            data.get(last);
            if (i == 0 && poses == 0) { fixedHeight = last[2]; floorZ = fixedHeight - 1.2f; }
            trail.put(last, 0, 3);
            int index = poses + i;
            poseTimes[index] = now;
            if (index > 0) appendStripVertexPair(index - 1, Math.max(0, index - 2), index);
            appendStripVertexPair(index, Math.max(0, index - 1), index);
            minX = Math.min(minX, last[0]); maxX = Math.max(maxX, last[0]);
            minY = Math.min(minY, last[1]); maxY = Math.max(maxY, last[1]);
        }
        horizontalOffset = (float)Math.hypot(last[0] - trail.get(0), last[1] - trail.get(1));
        if (poses == 0 && camera == Camera.FOLLOW) System.arraycopy(last,0,center,0,3);
        poses+=n;
        if (!liveTail) recentStart = poses;
        if (liveTail && now >= nextReturnCheck) {
            checkReturn(now);
            nextReturnCheck = now + 500;
        }
    }

    private void checkReturn(long now) {
        if (poses < 2 || now - poseTimes[0] < 30000) return;
        boolean wasAway = false;
        int nearest = -1;
        float best = 1.2f * 1.2f;
        for (int i = poses-2; i >= 0; i--) {
            float dx = trail.get(3*i) - last[0], dy = trail.get(3*i+1) - last[1];
            float d2 = dx*dx + dy*dy;
            if (d2 > 9) wasAway = true;
            if (wasAway && now - poseTimes[i] >= 30000 && d2 < best
                    && Math.abs(trail.get(3*i+2) - last[2]) < 0.6f) {
                best = d2;
                nearest = i;
            }
        }
        if (nearest >= 0 && !nearOldRoute && (lastReturnCue == 0 || now-lastReturnCue > 12000)) {
            returnUntil = now + 3500;
            lastReturnCue = now;
            returnStart = returnEnd = nearest;
            while (returnStart > 0 && nearReturn(returnStart-1)) returnStart--;
            while (returnEnd < poses-1 && now-poseTimes[returnEnd+1] >= 30000 && nearReturn(returnEnd+1)) returnEnd++;
        }
        nearOldRoute = nearest >= 0;
    }
    private boolean nearReturn(int i) {
        float dx = trail.get(3*i)-last[0], dy = trail.get(3*i+1)-last[1];
        return dx*dx+dy*dy <= 9 && Math.abs(trail.get(3*i+2)-last[2]) < 0.6f;
    }
    private void appendStripVertexPair(int pose, int before, int after) {
        int pos = 3 * pose, prev = 3 * before, next = 3 * after;
        float dx = trail.get(next) - trail.get(prev);
        float dy = trail.get(next+1) - trail.get(prev+1);
        float dz = trail.get(next+2) - trail.get(prev+2);
        strip.position(pose * 2 * STRIP_FLOATS);
        for (int side = -1; side <= 1; side += 2) {
            strip.put(trail.get(pos)).put(trail.get(pos+1)).put(trail.get(pos+2));
            strip.put(dx).put(dy).put(dz).put(side);
        }
    }

    void showSavedView(SavedView saved, boolean preserveCamera) {
        boolean keep = preserveCamera && (poses > 0 || count > 0);
        float[] previousCenter = center.clone();
        if (saved.pointCount > cloud.capacity()/3) cloud = buffer(saved.pointCount*3);
        if (saved.poseCount > trail.capacity()/3) {
            trail = buffer(saved.poseCount*3);
            strip = buffer(saved.poseCount * 2 * STRIP_FLOATS);
            poseTimes = new long[saved.poseCount];
        }
        resetMap();
        points(saved.points, saved.pointCount);
        trajectory(saved.poses, saved.poseCount);
        savedScene = true;
        // A finished map has no running clock. Distinguish its final approach in both views.
        recentStart = Math.max(0, poses - 100);
        if (keep) {
            System.arraycopy(previousCenter,0,center,0,3);
            fitPlan = false;
        } else {
            frameAllReturns = false;
            camera = Camera.OVERVIEW;
            fitOverview();
        }
    }
    void beginLiveView() {
        resetMap();
        camera = Camera.FOLLOW;
        followRange = DEFAULT_RANGE;
        followRise = DEFAULT_RISE;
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
        queueEvent(() -> { hideRoof = hidden; fittedCloudCount = -1; });
        requestRender();
    }
    void planView() {
        queueEvent(() -> { camera = Camera.PLAN; fitPlan = true; fittedCloudCount = -1; });
        requestRender();
    }
    void overview(boolean allReturns) {
        queueEvent(() -> {
            frameAllReturns = allReturns;
            camera = Camera.OVERVIEW;
            fitOverview();
        });
        requestRender();
    }

    private float[] sceneBounds(float roof) {
        // A small deterministic sample is sufficient to locate the occupied scene. Bounds only
        // affect camera framing. The full input and the complete trajectory are still drawn.
        int step = Math.max(1, (count + 4095) / 4096);
        int size = (count + step - 1) / step;
        float[][] sample = new float[3][size];
        int used = 0;
        for (int i = 0; i < count; i += step) {
            int pos = 3 * i;
            if (cloud.get(pos + 2) > roof) continue;
            for (int axis = 0; axis < 3; axis++) sample[axis][used] = cloud.get(pos + axis);
            used++;
        }
        if (used == 0) return null;
        float[] bounds = new float[6];
        int trim = used < 32 ? 0 : Math.max(1, used / 100);
        for (int axis = 0; axis < 3; axis++) {
            Arrays.sort(sample[axis], 0, used);
            float lo = sample[axis][trim], hi = sample[axis][used - trim - 1];
            float margin = Math.max(0.20f, (hi - lo) * 0.04f);
            bounds[2 * axis] = lo - margin;
            bounds[2 * axis + 1] = hi + margin;
        }
        return bounds;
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
        float roof = hideRoof && poses > 0 ? fixedHeight + ROOF_MARGIN : Float.POSITIVE_INFINITY;
        float[] bounds = frameAllReturns ? null : sceneBounds(roof);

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
                if (layer == 0 && bounds != null && (x < bounds[0] || x > bounds[1]
                        || y < bounds[2] || y > bounds[3] || z < bounds[4] || z > bounds[5])) continue;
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
        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) {
            pinched = false;
            fingerX = e.getX();
            fingerY = e.getY();
        }
        if (e.getPointerCount() == 2) {
            float x = (e.getX(0) + e.getX(1)) / 2, y = (e.getY(0) + e.getY(1)) / 2;
            if (action == MotionEvent.ACTION_MOVE) {
                final float dx = x - focusX, dy = y - focusY;
                final float pixels = Math.max(1, getHeight());
                queueEvent(() -> {
                    if (camera != Camera.OVERVIEW) return;
                    float factor = 2 * distance * (float)Math.tan(Math.toRadians(VERTICAL_FOV / 2)) / pixels;
                    float cosYaw = (float)Math.cos(yaw), sinYaw = (float)Math.sin(yaw);
                    float sinPitch = (float)Math.sin(pitch), cosPitch = (float)Math.cos(pitch);
                    center[0] += factor * (sinYaw * dx - cosYaw * sinPitch * dy);
                    center[1] += factor * (-cosYaw * dx - sinYaw * sinPitch * dy);
                    center[2] += factor * cosPitch * dy;
                });
                requestRender();
            }
            focusX = x;
            focusY = y;
            pinched = true;
        }
        if (action == MotionEvent.ACTION_MOVE && e.getPointerCount() == 1 && !pinched) {
            final float dx = e.getX() - fingerX, dy = e.getY() - fingerY;
            fingerX = e.getX(); fingerY = e.getY();
            final float pixelFraction = 1f / Math.max(1, getHeight());
            queueEvent(() -> {
                if (camera == Camera.PLAN) {
                    fitPlan = false;
                    float metersPerPixel = 2f * halfHeight * pixelFraction;
                    planX -= dx * metersPerPixel;
                    planY += dy * metersPerPixel;
                } else {
                    yaw -= dx * 0.006f;
                    if (camera == Camera.FOLLOW) followRise = clamp(followRise + dy * followRange * pixelFraction, 0.1f, 40f);
                    else pitch = clamp(pitch + dy * 0.006f, -1.47f, 1.47f);
                }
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
    private static int program(String vertex, String fragment) {
        int v = shader(GL_VERTEX_SHADER, vertex);
        int f = shader(GL_FRAGMENT_SHADER, fragment);
        int id = glCreateProgram();
        glAttachShader(id, v); glAttachShader(id, f); glLinkProgram(id);
        int[] ok = new int[1];
        glGetProgramiv(id, GL_LINK_STATUS, ok, 0);
        if (ok[0] == 0) throw new IllegalStateException(glGetProgramInfoLog(id));
        glDeleteShader(v); glDeleteShader(f);
        return id;
    }

    @Override public void onSurfaceCreated(GL10 unused,EGLConfig cfg) {
        String vertex = "attribute vec3 pos; attribute vec4 tangentSide; uniform vec2 screenSize; uniform float stroke;"
                + "uniform mat4 vp; uniform float m,z0,roof,cut,pointSize,fresh; "
                + "uniform vec3 tint; varying vec3 c; void main(){gl_Position=vp*vec4(pos,1.0);"
                + "if(m>1.5){vec4 d=vp*vec4(tangentSide.xyz,0.0);"
                + "vec2 v=(d.xy*gl_Position.w-gl_Position.xy*d.w)*screenSize;"
                + "vec2 n=vec2(-v.y,v.x)/max(length(v),0.000001);"
                + "gl_Position.xy+=gl_Position.w*n*tangentSide.w*stroke/screenSize;}"
                + "if(m<0.5 && cut>0.5 && pos.z>roof) gl_Position=vec4(2.0,2.0,2.0,1.0);"
                + "float h=smoothstep(0.06,2.2,pos.z-z0);"
                + "vec3 base=mix(mix(vec3(0.122,0.227,0.302),vec3(0.310,0.561,0.690),min(1.0,h/0.6)),"
                + "vec3(0.812,0.910,0.949),max(0.0,(h-0.6)/0.4));"
                + "gl_PointSize=pointSize*mix(0.76,1.10,min(1.0,h*4.0))+smoothstep(0.74,1.0,fresh);"
                + "c=m<0.5 ? mix(base,vec3(1.0,0.710,0.278),fresh) : tint;}";
        program = program(vertex, "precision mediump float; varying vec3 c; void main(){gl_FragColor=vec4(c,1.0);}");
        coord=glGetAttribLocation(program,"pos");transform=glGetUniformLocation(program,"vp");mode=glGetUniformLocation(program,"m");tint=glGetUniformLocation(program,"tint");heightRef=glGetUniformLocation(program,"z0");
        pointSize = glGetUniformLocation(program, "pointSize");
        freshness = glGetUniformLocation(program, "fresh");
        tangentSide = glGetAttribLocation(program, "tangentSide");
        screenSize = glGetUniformLocation(program, "screenSize");
        stroke = glGetUniformLocation(program, "stroke");
        roofLimit = glGetUniformLocation(program, "roof");
        cutRoof = glGetUniformLocation(program, "cut");

        int[] names = new int[1];
        glGenBuffers(1, names, 0);
        cloudVbo = names[0];
        uploaded = gpuCapacity = 0;
        glClearColor(0.067f,0.102f,0.125f,1f);
    }
    @Override public void onSurfaceChanged(GL10 unused,int w,int h){
        aspect = (float)w / Math.max(1, h);
        glViewport(0,0,w,h); Matrix.perspectiveM(proj,0,VERTICAL_FOV,aspect,0.03f,1300f);
        if (camera == Camera.OVERVIEW) fitOverview();
    }
    private void draw(FloatBuffer b,int n,int primitive,int first) {
        b.position(0);glVertexAttribPointer(coord,3,GL_FLOAT,false,0,b);glDrawArrays(primitive,first,n);
    }

    private void updateFloor() {
        if (floorMeasured || poses == 0 || count < nextFloorSample) return;
        nextFloorSample = count + Math.max(1200, count / 2);
        final float low = fixedHeight - 2.6f;
        int[] bins = new int[48];
        int used = 0;
        float originX = trail.get(0), originY = trail.get(1);
        int step = Math.max(1, count/8192);
        for (int i = 0; i < count; i += step) {
            int at = i*3;
            float x = cloud.get(at)-originX, y = cloud.get(at+1)-originY;
            if (x*x+y*y > 9) continue;
            int bin = (int)Math.floor((cloud.get(at+2)-low)/0.05f);
            if (bin >= 0 && bin < bins.length) bins[bin]++;
            used++;
        }
        for (int i = 0; i < bins.length && used >= 100; i++) {
            if (bins[i] >= Math.max(12,0.085f * used)) {
                floorZ = low+(i+0.5f)*0.05f;
                floorMeasured = true;
                return;
            }
        }
    }

    private void drawCloud(long now) {
        glBindBuffer(GL_ARRAY_BUFFER, cloudVbo);
        if (gpuCapacity < count) {
            gpuCapacity = cloud.capacity()/3;
            glBufferData(GL_ARRAY_BUFFER, gpuCapacity*12, null, GL_DYNAMIC_DRAW);
            uploaded = 0;
        }
        if (uploaded < count) {
            cloud.position(uploaded*3);
            glBufferSubData(GL_ARRAY_BUFFER, uploaded*12, (count-uploaded)*12, cloud);
            uploaded = count;
        }
        glVertexAttribPointer(coord,3,GL_FLOAT,false,0,0);
        while (!fresh.isEmpty() && now-fresh.peekFirst().at >= FADE_MS) fresh.removeFirst();
        int history = fresh.isEmpty() ? count : fresh.peekFirst().first;
        glUniform1f(freshness,0f);
        if (history > 0) glDrawArrays(GL_POINTS,0,history);
        for (Batch batch : fresh) {
            float age = (now-batch.at)/1000f;
            glUniform1f(freshness,clamp((4f-age)/3f,0,1));
            glDrawArrays(GL_POINTS,batch.first,batch.end-batch.first);
        }
        glBindBuffer(GL_ARRAY_BUFFER, 0);
    }

    @Override public void onDrawFrame(GL10 unused) {
        glClear(GL_COLOR_BUFFER_BIT|GL_DEPTH_BUFFER_BIT); glUseProgram(program);
        long now = SystemClock.elapsedRealtime();
        float dt = lastFrameMs == 0 ? 0.1f : (now-lastFrameMs)/1000f;
        lastFrameMs = now;
        updateFloor();
        boolean easing = false;
        if (camera == Camera.PLAN) {
            if (fitPlan && (count > 0 || poses > 0)) {
                if (fittedCloudCount < 0 || count - fittedCloudCount >= Math.max(32, fittedCloudCount / 5)) {
                    float roof = hideRoof && poses > 0 ? fixedHeight + ROOF_MARGIN : Float.POSITIVE_INFINITY;
                    planCloudBounds = sceneBounds(roof);
                    fittedCloudCount = count;
                }
                float left = minX, right = maxX, bottom = minY, top = maxY;
                if (planCloudBounds != null) {
                    left = Math.min(left, planCloudBounds[0]); right = Math.max(right, planCloudBounds[1]);
                    bottom = Math.min(bottom, planCloudBounds[2]); top = Math.max(top, planCloudBounds[3]);
                }
                planX = (left + right) / 2;
                planY = (bottom + top) / 2;
                halfHeight = Math.max(3, Math.max((right - left) / aspect, top - bottom) * 0.59f);
            }
            Matrix.orthoM(planProjection, 0, -halfHeight*aspect, halfHeight*aspect,
                    -halfHeight, halfHeight, -1300f, 1300f);
            Matrix.setIdentityM(view, 0);
            Matrix.translateM(view, 0, -planX, -planY, -last[2]);
            Matrix.multiplyMM(vp, 0, planProjection, 0, view, 0);
            metresPerPixel = 2f*halfHeight / Math.max(1,getHeight());
        } else {
            boolean following = camera == Camera.FOLLOW;
            if (following && !savedScene && poses > 0) {
                float gain = 1f - (float)Math.exp(-dt / .22f);
                for (int i = 0; i < 3; i++) {
                    float delta = last[i]-center[i];
                    center[i] += gain * delta;
                    if (Math.abs(delta) > .005f) easing = true;
                }
            }
            float flat = following ? followRange : distance * (float)Math.cos(pitch);
            float rise = following ? followRise : distance * (float)Math.sin(pitch);
            Matrix.setLookAtM(view,0,center[0]+flat*(float)Math.cos(yaw),center[1]+flat*(float)Math.sin(yaw),
                    center[2]+rise,center[0],center[1],center[2],0,0,1);
            Matrix.multiplyMM(vp,0,proj,0,view,0);
            float focalDistance = following ? (float)Math.hypot(flat,rise) : distance;
            metresPerPixel = 2f * focalDistance * (float)Math.tan(Math.toRadians(VERTICAL_FOV/2)) / Math.max(1,getHeight());
        }
        glUniformMatrix4fv(transform,1,false,vp,0);
        glEnableVertexAttribArray(coord);
        glEnable(GL_DEPTH_TEST);
        glUniform1f(heightRef, floorZ);
        glUniform1f(mode,0);
        glUniform1f(roofLimit, fixedHeight + ROOF_MARGIN);
        glUniform1f(cutRoof, hideRoof && poses > 0 ? 1f : 0f);
        float span = camera == Camera.PLAN ? 2 * halfHeight : camera == Camera.FOLLOW ? followRange : distance;
        glUniform1f(pointSize, clamp(0.05f * getHeight() / span, 1.8f, 4.5f));
        if (count > 0) drawCloud(now);
        if (poses > 0) drawTrack(now);
        glDisableVertexAttribArray(coord);
        boolean moving = easing || !fresh.isEmpty();
        if ((moving || (!savedScene && recentStart < poses) || now < returnUntil) && tickPending.compareAndSet(false,true)) {
            postDelayed(tick,moving ? 50 : 240);
        }
    }

    private void drawTrack(long now) {
        glDisable(GL_DEPTH_TEST);
        while (!savedScene && recentStart < poses && now-poseTimes[recentStart] > 10000) recentStart++;
        glUniform1f(mode, 2);
        glUniform2f(screenSize, getWidth(), getHeight());
        strip.position(0);
        glVertexAttribPointer(coord, 3, GL_FLOAT, false, 4 * STRIP_FLOATS, strip);
        strip.position(3);
        glEnableVertexAttribArray(tangentSide);
        glVertexAttribPointer(tangentSide, 4, GL_FLOAT, false, 4 * STRIP_FLOATS, strip);
        glUniform1f(stroke, 3.6f * density);
        glUniform3f(tint, 0.07f, 0.11f, 0.13f);
        glDrawArrays(GL_TRIANGLE_STRIP, 0, poses * 2);
        glUniform1f(stroke, 1.6f * density);
        glUniform3f(tint, 0.63f, 0.69f, 0.73f);
        glDrawArrays(GL_TRIANGLE_STRIP, 0, poses * 2);
        if (now < returnUntil && returnEnd > returnStart) {
            glUniform1f(stroke,2.4f*density);
            glUniform3f(tint,.82f,.91f,.94f);
            glDrawArrays(GL_TRIANGLE_STRIP,2*returnStart,2*(returnEnd-returnStart+1));
        }
        glUniform1f(stroke, 3.2f * density);
        glUniform3f(tint, .97f, .985f, .99f);
        if (recentStart < poses) glDrawArrays(GL_TRIANGLE_STRIP, 2 * recentStart, 2 * (poses-recentStart));
        glDisableVertexAttribArray(tangentSide);
        glUniform1f(mode, 1);

        // Project both marker directions before constructing their screen-sized silhouettes.
        glUniformMatrix4fv(transform, 1, false, identity, 0);
        if (project(trail.get(0), trail.get(1), trail.get(2), p0)) {
            diamondRing(p0, 6 * density, 3 * density);
            glUniform3f(tint, 0.05f, 0.10f, 0.14f);
            draw(marker, 10, GL_TRIANGLE_STRIP, 0);
            diamondRing(p0, 5 * density, 3.6f * density);
            glUniform3f(tint, .93f, .96f, .97f);
            draw(marker, 10, GL_TRIANGLE_STRIP, 0);
        }
        if (!project(last[0], last[1], last[2], p0)) return;
        float qx = last[3], qy = last[4], qz = last[5], qw = last[6];
        float dx = 1 - 2 * (qy * qy + qz * qz), dy = 2 * (qx * qy + qw * qz);
        boolean arrow = Math.hypot(dx, dy) > 0.05 && project(last[0]+0.1f*dx, last[1]+0.1f*dy, last[2], p1);
        float x = 0, y = 1;
        if (arrow) {
            x = (p1[0] - p0[0]) * getWidth();
            y = (p1[1] - p0[1]) * getHeight();
            float length = (float)Math.hypot(x, y);
            if (length > 0.001f) { x /= length; y /= length; }
            else { x = 0; y = 1; arrow = false; }
        }
        makeMarker(p0, x, y, 15 * density, arrow);
        glUniform3f(tint, 0.03f, 0.14f, 0.18f);
        draw(marker, 4, GL_TRIANGLE_FAN, 0);
        makeMarker(p0, x, y, 12 * density, arrow);
        glUniform3f(tint, 0.243f, .941f, 0.784f);
        draw(marker, 4, GL_TRIANGLE_FAN, 0);
    }

    private void diamondRing(float[] p, float outer, float inner) {
        marker.clear();
        for (int i=0;i<=4;i++) {
            int dx = i==1 ? 1 : i==3 ? -1 : 0;
            int dy = i==0 || i==4 ? 1 : i==2 ? -1 : 0;
            vertex(p,dx*outer,dy*outer);
            vertex(p,dx*inner,dy*inner);
        }
        marker.position(0);
    }

    private boolean project(float x, float y, float z, float[] out) {
        float w = vp[3]*x + vp[7]*y + vp[11]*z + vp[15];
        if (w <= 0.001f) return false;
        out[0] = (vp[0]*x + vp[4]*y + vp[8]*z + vp[12]) / w;
        out[1] = (vp[1]*x + vp[5]*y + vp[9]*z + vp[13]) / w;
        return true;
    }

    private void makeMarker(float[] p, float x, float y, float radius, boolean arrow) {
        marker.clear();
        vertex(p, radius*x, radius*y);
        float back = arrow ? -.64f * radius : 0;
        float side = arrow ? .70f * radius : radius;
        vertex(p, back*x-side*y, back*y+side*x);
        float tail = arrow ? -.21f*radius : -radius;
        vertex(p, tail*x, tail*y);
        vertex(p, back*x+side*y, back*y-side*x);
        marker.position(0);
    }

    private void vertex(float[] p, float dx, float dy) {
        marker.put(p[0]+2*dx/getWidth()).put(p[1]+2*dy/getHeight()).put(0);
    }
}
