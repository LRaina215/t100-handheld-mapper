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
    // Interleaved XYZ, measured intensity (-1 when absent), coarse-level membership.
    private static final int STRIDE = 5, BYTES = STRIDE * Float.BYTES;
    private FloatBuffer cloud = buffer(300000 * STRIDE);
    private final PreviewVoxels voxels = new PreviewVoxels();
    private int sampleData, sparseMode;
    private volatile boolean measuredIntensity;
    private volatile int sourceSpacing = 10;
    private boolean dense = true;
    private float arrowWidth = 2.35f;
    boolean hasIntensity() { return measuredIntensity; }
    int sourceSpacing() { return sourceSpacing; }
    void setSourceSpacing(int cm) { sourceSpacing = cm; }
    private FloatBuffer trail = buffer(24000 * 3);
    // Two strip vertices per pose: xyz, tangent xyz, and side. The vertex shader applies the pixel width.
    private static final int STRIP_FLOATS = 7;
    private FloatBuffer strip = buffer(24000 * 2 * STRIP_FLOATS);
    final TravelHeading travelHeading = new TravelHeading();
    private final TravelHeading.Chase chase = travelHeading.new Chase();
    private final PoseArrow poseArrow = new PoseArrow();
    private final FloatBuffer marker = buffer(12 * 3);
    private final float[] identity = new float[16], p0 = new float[4];
    private final float density, recentTrackPixels;
    private float fixedHeight, floorZ;
    private boolean floorMeasured;
    private int nextFloorSample = 500;
    private int pointSize, palette, chaseCenter, chaseDirection, chaseMode, cameraDistance;
    private int colorMode;
    private boolean highlightNew = true;
    private float chaseOffset, chasePitch = .805f, chaseRange = 10f;
    private final float[] chaseProjection = new float[16];
    private int freshness, cloudVbo, gpuCapacity, uploaded;
    private static final long FADE_MS = 3200;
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
    enum Camera { CHASE, FOLLOW, OVERVIEW, PLAN }
    private volatile Camera camera = Camera.CHASE;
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
        recentTrackPixels = 3.2f * density;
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
                    } else if (camera == Camera.CHASE) {
                        chaseRange = clamp(chaseRange / factor, 2f, 80f);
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
        travelHeading.reset();
        chase.reset();
        minX = minY = Float.POSITIVE_INFINITY;
        maxX = maxY = Float.NEGATIVE_INFINITY;
        horizontalOffset = 0;
        fitPlan = true;
        fittedCloudCount = -1;
        planCloudBounds = null;
        count = poses = 0; cloud.clear(); trail.clear();
        sourceSpacing = 10;
        measuredIntensity = false;
        voxels.reset();
        fixedHeight = 0; floorZ = -1.2f; floorMeasured = false; nextFloorSample = 500;
        fresh.clear(); uploaded = recentStart = 0;
        liveTail = savedScene = nearOldRoute = false;
        returnUntil = lastReturnCue = nextReturnCheck = lastFrameMs = 0;
    }
    void points(FloatBuffer data, int n, boolean intensity) {
        if (n <= 0 || count+n > 1200000) return;
        if (count+n > cloud.capacity()/STRIDE) {
            int size = Math.min(1200000, Math.max(count+n, 2*cloud.capacity()/STRIDE));
            FloatBuffer larger = buffer(size*STRIDE);
            cloud.position(0); cloud.limit(count*STRIDE);
            larger.put(cloud);
            cloud = larger;
        }
        if (liveTail) {
            long now = SystemClock.elapsedRealtime();
            Batch tail = fresh.peekLast();
            if (tail != null && now - tail.at < 100) tail.end = count+n;
            else fresh.addLast(new Batch(count, count+n, now));
        }
        cloud.position(count*STRIDE);
        boolean measured = false;
        for (int i=0; i<n; i++) {
            float x=data.get(), y=data.get(), z=data.get();
            float reflectivity = intensity ? data.get() : -1;
            if (!Float.isFinite(reflectivity) || reflectivity < 0) reflectivity = -1;
            else measured = true;
            boolean coarse = sourceSpacing >= 10 || voxels.first(x,y,z);
            cloud.put(x).put(y).put(z).put(reflectivity).put(coarse ? 1 : 0);
        }
        if (measured) measuredIntensity = true;
        count+=n;
    }
    void trajectory(FloatBuffer data, int n) {
        if (n <= 0 || poses+n > trail.capacity()/3) return;
        long now = SystemClock.elapsedRealtime();
        trail.position(poses*3);
        for (int i = 0; i < n; i++) {
            data.get(last);
            travelHeading.add(last[0], last[1]);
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
        if (saved.poseCount > trail.capacity()/3) {
            trail = buffer(saved.poseCount*3);
            strip = buffer(saved.poseCount * 2 * STRIP_FLOATS);
            poseTimes = new long[saved.poseCount];
        }
        resetMap();
        sourceSpacing = 5;
        points(saved.points, saved.pointCount, saved.hasIntensity);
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
    void resetView() {
        queueEvent(() -> {
            yaw = -2.12f; pitch = .53f;
            if (camera == Camera.CHASE) resetChase();
            else if (camera == Camera.PLAN) { fitPlan = true; fittedCloudCount = -1; }
            else if (camera == Camera.OVERVIEW) fitOverview();
            else {
                followRange = DEFAULT_RANGE; followRise = DEFAULT_RISE;
                if (poses > 0) System.arraycopy(last,0,center,0,3);
            }
        });
        requestRender();
    }
    void beginLiveView() {
        resetMap();
        resetChase();
        followRange = DEFAULT_RANGE;
        followRise = DEFAULT_RISE;
    }

    private void resetChase() {
        camera = Camera.CHASE;
        chaseOffset = 0; chasePitch = .805f; chaseRange = 10;
        chase.reset();
    }
    void chasePose() {
        queueEvent(this::resetChase);
        requestRender();
    }
    void setColors(int palette, boolean freshPoints, boolean highDensity, float size) {
        queueEvent(() -> {
            colorMode = palette; highlightNew = freshPoints;
            dense = highDensity; arrowWidth = size;
        });
        requestRender();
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

    private float displayRoof() {
        return floorMeasured ? floorZ + 2.03f : fixedHeight + ROOF_MARGIN;
    }

    private float[] sceneBounds(float roof) {
        // A small deterministic sample is sufficient to locate the occupied scene. Bounds only
        // affect camera framing. The full input and the complete trajectory are still drawn.
        int step = Math.max(1, (count + 4095) / 4096);
        int size = (count + step - 1) / step;
        float[][] sample = new float[3][size];
        int used = 0;
        for (int i = 0; i < count; i += step) {
            int pos = STRIDE * i;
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

    // Reserve space for the floating controls in both automatically framed views.
    private float fitFraction() {
        return clamp(1f - 124f * density / Math.max(1, getHeight()), .52f, OVERVIEW_FILL);
    }

    private void fitOverview() {
        if (count == 0 && poses == 0) return;

        // The three basis vectors are camera right, up, and toward the eye.
        float cosYaw = (float)Math.cos(yaw), sinYaw = (float)Math.sin(yaw);
        float cosPitch = (float)Math.cos(pitch), sinPitch = (float)Math.sin(pitch);
        float backX = cosYaw * cosPitch, backY = sinYaw * cosPitch;
        float upX = -cosYaw * sinPitch, upY = -sinYaw * sinPitch;
        float vertical = fitFraction() * (float)Math.tan(Math.toRadians(VERTICAL_FOV / 2));
        float horizontal = vertical * aspect;
        float roof = hideRoof && poses > 0 ? displayRoof() : Float.POSITIVE_INFINITY;
        float[] bounds = frameAllReturns ? null : sceneBounds(roof);

        float minRight = Float.POSITIVE_INFINITY, minUp = Float.POSITIVE_INFINITY;
        float minBack = Float.POSITIVE_INFINITY;
        float maxRight = Float.NEGATIVE_INFINITY, maxUp = Float.NEGATIVE_INFINITY;
        float maxBack = Float.NEGATIVE_INFINITY;
        float rightEdge = Float.NEGATIVE_INFINITY, leftEdge = Float.NEGATIVE_INFINITY;
        float topEdge = Float.NEGATIVE_INFINITY, bottomEdge = Float.NEGATIVE_INFINITY;
        for (int layer = 0; layer < 2; layer++) {
            FloatBuffer points = layer == 0 ? cloud : trail;
            int stride = layer == 0 ? STRIDE : 3;
            int length = (layer == 0 ? count : poses) * stride;
            for (int i = 0; i < length; i += stride) {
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
                } else if (camera == Camera.CHASE) {
                    chaseOffset -= dx * .006f;
                    chasePitch = clamp(chasePitch + dy * .006f, .13f, 1.54f);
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
    static int program(String vertex, String fragment) {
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
        String vertex = "attribute vec3 pos; attribute vec2 sampleData; uniform float sparseMode; attribute vec4 tangentSide; uniform vec2 screenSize; uniform float stroke;"
                + "uniform mat4 vp; uniform float m,z0,roof,cut,pointSize,fresh; "
                + "uniform float palette,chase,eyeDistance; uniform vec3 focus; uniform vec2 forward;"
                + "uniform vec3 tint; varying vec3 c; void main(){gl_Position=vp*vec4(pos,1.0);"
                + "if(m>1.5){vec4 d=vp*vec4(tangentSide.xyz,0.0);"
                + "vec2 v=(d.xy*gl_Position.w-gl_Position.xy*d.w)*screenSize;"
                + "vec2 n=vec2(-v.y,v.x)/max(length(v),0.000001);"
                + "gl_Position.xy+=gl_Position.w*n*tangentSide.w*stroke/screenSize;}"
                + "if(m>.5){c=tint;return;}"
                + "if(sparseMode>.5 && sampleData.y<.5){gl_Position=vec4(2.,2.,2.,1.);gl_PointSize=1.;c=vec3(0.);return;}"
                + "float z=pos.z-z0; float h=clamp(z/2.5,0.,1.);"
                + "float depth=eyeDistance>0.0 ? gl_Position.w-eyeDistance : 5.0-4.0*z;"
                + "float mask=cut>.5 ? 1.-smoothstep(roof-.20,roof,pos.z) : 1.;"
                + "if(chase>.5){vec2 offset=pos.xy-focus.xy;"
                + "float along=dot(offset,forward); float across=abs(dot(offset,vec2(forward.y,-forward.x)));"
                + "float behind=smoothstep(-5.5,-2.45,along);"
                + "float low=1.-smoothstep(.04,1.14,pos.z-focus.z-.12);"
                + "mask*=mix(1.,max(behind,low*.52),1.-smoothstep(.6,4.6,across));"
                + "mask*=1.-smoothstep(9.,19.,length(offset));}"
                + "float stable=fract(dot(mod(pos*200.,128.),vec3(.1261,.3302,.0995)));"
                + "if(mask<.001||stable>mask){gl_Position=vec4(2.,2.,2.,1.);gl_PointSize=1.;c=vec3(0.);return;}"
                + "vec3 base=mix(vec3(.19,.36,.56),vec3(.19,.65,.92),smoothstep(0.,.29,h));"
                + "base=mix(base,vec3(.26,.91,.76),smoothstep(.29,.58,h));"
                + "base=mix(base,vec3(1.,.86,.49),smoothstep(.58,1.,h));"
                + "if(palette>.5)base=mix(vec3(.19,.37,.51),vec3(.66,1.,.94),1.-smoothstep(-6.,11.,depth));"
                + "if(palette>1.5)base=vec3(.65,.8,.85);"
                + "if(palette>2.5 && sampleData.x>=0.){"
                + "float i=sqrt(clamp(sampleData.x/153.,0.,1.));"
                + "base=mix(vec3(.25,.33,.54),vec3(.64,.50,.90),smoothstep(0.,.7,i));"
                + "base=mix(base,vec3(1.,.76,.45),smoothstep(.7,1.,i));}"
                + "float fade=mix(.46,1.,smoothstep(.01,.30,z))*clamp(1.-(depth+2.)*.038,.34,1.);"
                + "base=mix(vec3(.045,.089,.126),base,fade);"
                + "gl_PointSize=pointSize*(.84+.2*smoothstep(.0,.25,z)+.28*fresh);"
                + "c=mix(base,vec3(1.,.49,.22),fresh*.96);}";
        program = program(vertex, "precision mediump float; varying vec3 c; void main(){gl_FragColor=vec4(c,1.0);}");
        coord=glGetAttribLocation(program,"pos");transform=glGetUniformLocation(program,"vp");mode=glGetUniformLocation(program,"m");tint=glGetUniformLocation(program,"tint");heightRef=glGetUniformLocation(program,"z0");
        pointSize = glGetUniformLocation(program, "pointSize");
        sampleData = glGetAttribLocation(program, "sampleData");
        sparseMode = glGetUniformLocation(program, "sparseMode");
        palette = glGetUniformLocation(program, "palette");
        chaseCenter = glGetUniformLocation(program, "focus");
        chaseDirection = glGetUniformLocation(program, "forward");
        chaseMode = glGetUniformLocation(program, "chase");
        cameraDistance = glGetUniformLocation(program, "eyeDistance");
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
        poseArrow.create();
        glClearColor(.0353f,.08235f,.12157f,1f);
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
            int at = i*STRIDE;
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
            gpuCapacity = cloud.capacity()/STRIDE;
            glBufferData(GL_ARRAY_BUFFER, gpuCapacity*BYTES, null, GL_DYNAMIC_DRAW);
            uploaded = 0;
        }
        if (uploaded < count) {
            cloud.position(uploaded*STRIDE);
            glBufferSubData(GL_ARRAY_BUFFER, uploaded*BYTES, (count-uploaded)*BYTES, cloud);
            uploaded = count;
        }
        glVertexAttribPointer(coord,3,GL_FLOAT,false,BYTES,0);
        glEnableVertexAttribArray(sampleData);
        glVertexAttribPointer(sampleData,2,GL_FLOAT,false,BYTES,12);
        glUniform1f(sparseMode,dense ? 0 : 1);
        while (!fresh.isEmpty() && now-fresh.peekFirst().at >= FADE_MS) fresh.removeFirst();
        int history = !highlightNew || fresh.isEmpty() ? count : fresh.peekFirst().first;
        glUniform1f(freshness,0f);
        if (history > 0) glDrawArrays(GL_POINTS,0,history);
        if (highlightNew) for (Batch batch : fresh) {
            float age = (now-batch.at)/1000f;
            glUniform1f(freshness,clamp((3.2f-age)/3.1f,0,1));
            glDrawArrays(GL_POINTS,batch.first,batch.end-batch.first);
        }
        glDisableVertexAttribArray(sampleData);
        glBindBuffer(GL_ARRAY_BUFFER, 0);
    }

    @Override public void onDrawFrame(GL10 unused) {
        glClear(GL_COLOR_BUFFER_BIT|GL_DEPTH_BUFFER_BIT); glUseProgram(program);
        long now = SystemClock.elapsedRealtime();
        float dt = lastFrameMs == 0 ? 0.1f : (now-lastFrameMs)/1000f;
        lastFrameMs = now;
        updateFloor();
        boolean easing = false;
        boolean chasing = camera == Camera.CHASE;
        float eyeDistance = 0;
        glUniform1f(chaseMode, chasing ? 1 : 0);
        glUniform1f(palette, colorMode == 3 && !measuredIntensity ? 0 : colorMode);
        if (camera == Camera.PLAN) {
            if (fitPlan && (count > 0 || poses > 0)) {
                if (fittedCloudCount < 0 || count - fittedCloudCount >= Math.max(32, fittedCloudCount / 5)) {
                    float roof = hideRoof && poses > 0 ? displayRoof() : Float.POSITIVE_INFINITY;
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
                halfHeight = Math.max(3, Math.max((right - left) / aspect, top - bottom) / (2f * fitFraction()));
            }
            Matrix.orthoM(planProjection, 0, -halfHeight*aspect, halfHeight*aspect,
                    -halfHeight, halfHeight, -1300f, 1300f);
            Matrix.setIdentityM(view, 0);
            Matrix.translateM(view, 0, -planX, -planY, -last[2]);
            Matrix.multiplyMM(vp, 0, planProjection, 0, view, 0);
            metresPerPixel = 2f*halfHeight / Math.max(1,getHeight());
        } else if (chasing) {
            if (poses > 0) easing = chase.advance(center, last, dt);
            float angle = chase.heading() + chaseOffset;
            float fx = (float)Math.cos(angle), fy = (float)Math.sin(angle);
            float span = chaseRange * Math.max(1f, 1.97f / aspect);
            eyeDistance = span / (2f * (float)Math.tan(Math.toRadians(13)));
            float flat = eyeDistance * (float)Math.cos(chasePitch);
            float rise = eyeDistance * (float)Math.sin(chasePitch);
            Matrix.setLookAtM(view,0,center[0]-fx*flat,center[1]-fy*flat,center[2]+rise,
                    center[0],center[1],center[2],0,0,1);
            Matrix.perspectiveM(chaseProjection,0,26,aspect,.05f,1300f);
            chaseProjection[9] = .225f;
            Matrix.multiplyMM(vp,0,chaseProjection,0,view,0);
            metresPerPixel = span / Math.max(1,getHeight());
            glUniform3fv(chaseCenter,1,center,0);
            glUniform2f(chaseDirection,fx,fy);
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
            eyeDistance = focalDistance;
            metresPerPixel = 2f * focalDistance * (float)Math.tan(Math.toRadians(VERTICAL_FOV/2)) / Math.max(1,getHeight());
        }
        glUniformMatrix4fv(transform,1,false,vp,0);
        glEnableVertexAttribArray(coord);
        glEnable(GL_DEPTH_TEST);
        glUniform1f(heightRef, floorZ);
        glUniform1f(cameraDistance, eyeDistance);
        glUniform1f(mode,0);
        glUniform1f(roofLimit, displayRoof());
        glUniform1f(cutRoof, hideRoof && poses > 0 ? 1f : 0f);
        glUniform1f(pointSize, clamp(.039f / metresPerPixel, 1.14f*density, 2.05f*density));
        if (count > 0) drawCloud(now);
        if (poses > 0) drawTrack(now);
        glDisableVertexAttribArray(coord);
        if (poses > 0 && travelHeading.known()) {
            poseArrow.draw(last, travelHeading, vp, getWidth(), getHeight(), recentTrackPixels, arrowWidth);
        }
        boolean moving = easing || (highlightNew && !fresh.isEmpty());
        if ((moving || (!savedScene && recentStart < poses) || now < returnUntil) && tickPending.compareAndSet(false,true)) {
            postDelayed(tick,easing ? 16 : moving ? 50 : 240);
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
        glUniform1f(stroke, recentTrackPixels);
        glUniform3f(tint, .97f, .985f, .99f);
        if (recentStart < poses) glDrawArrays(GL_TRIANGLE_STRIP, 2 * recentStart, 2 * (poses-recentStart));
        glDisableVertexAttribArray(tangentSide);
        glUniform1f(mode, 1);

        // The hollow start marker stays legible at every zoom.
        glUniformMatrix4fv(transform, 1, false, identity, 0);
        if (project(trail.get(0), trail.get(1), trail.get(2), p0)) {
            diamondRing(p0, 1.12f * recentTrackPixels, .55f * recentTrackPixels);
            glUniform3f(tint, 0.05f, 0.10f, 0.14f);
            draw(marker, 10, GL_TRIANGLE_STRIP, 0);
            diamondRing(p0, recentTrackPixels, .66f * recentTrackPixels);
            glUniform3f(tint, .93f, .96f, .97f);
            draw(marker, 10, GL_TRIANGLE_STRIP, 0);
        }
        if (!travelHeading.known() && project(last[0], last[1], last[2], p0)) {
            // The scan has a position but has not moved far enough for a heading.
            marker.clear();
            float radius = .75f * recentTrackPixels;
            for (int i = 0; i < 12; i++) {
                double angle = 2 * Math.PI * i / 12;
                vertex(p0, radius * (float)Math.cos(angle), radius * (float)Math.sin(angle));
            }
            marker.position(0);
            glUniform3f(tint,.725f,1f,.333f);
            draw(marker, 12, GL_TRIANGLE_FAN, 0);
        }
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

    private void vertex(float[] p, float dx, float dy) {
        marker.put(p[0]+2*dx/getWidth()).put(p[1]+2*dy/getHeight()).put(0);
    }
}
