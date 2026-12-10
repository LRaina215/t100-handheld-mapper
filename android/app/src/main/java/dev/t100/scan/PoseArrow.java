package dev.t100.scan;

import android.opengl.Matrix;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;

import static android.opengl.GLES20.*;

/** A solid direction marker in the LiDAR body frame (+X forward, +Z up). */
final class PoseArrow {
    private static final float TIP = .98f, SPAN = 1.67f;
    // Both sections start at the narrow upper spine. The swept trailing edge makes
    // a deep V around the pose, so the two wings remain distinct from the rear.
    private static final float[][] MID = {
        {.02f,.035f,.235f}, {.02f,-.035f,.235f}, {.02f,-.24f,.045f},
        {.02f,-.29f,-.012f}, {.02f,-.26f,-.076f}, {.02f,0,-.158f},
        {.02f,.26f,-.076f}, {.02f,.29f,-.012f}, {.02f,.24f,.045f}
    };
    private static final float[][] TAIL = {
        {-.26f,.035f,.16f}, {-.26f,-.035f,.16f}, {-.62f,-.46f,.035f},
        {-.69f,-.52f,-.015f}, {-.64f,-.46f,-.088f}, {-.24f,0,-.12f},
        {-.64f,.46f,-.088f}, {-.69f,.52f,-.015f}, {-.62f,.46f,.035f}
    };
    private static final int STRIDE = 7 * Float.BYTES;
    private final float[] model = new float[16], mvp = new float[16], mv = new float[16];
    private int program, vbo, count, position, normal, material, transform, modelView, outline;

    void create() {
        String vertex = "attribute vec3 pos, norm; attribute float finish; uniform mat4 mvp, mv; uniform float border;"
                + "varying vec3 color; void main(){"
                + "gl_Position=mvp*vec4(pos*mix(1.0,1.075,border),1.0);"
                + "vec3 n=normalize(mat3(mv)*norm);"
                + "float light=max(dot(n,vec3(-0.45,0.65,0.61)),0.0);"
                + "vec3 teal=mix(vec3(0.055,0.50,0.55),vec3(0.24,0.96,0.77),clamp(0.32+0.68*norm.z,0.0,1.0));"
                + "vec3 face=teal*(0.67+0.43*light)+vec3(0.13)*pow(light,4.0);"
                + "if(finish>2.5) face=mix(vec3(0.26,0.76,0.67),vec3(0.54,0.94,0.79),light);"
                + "else if(finish>1.5) face=vec3(0.105,0.64,0.60)*(0.74+0.39*light);"
                + "else if(finish>0.5) face=vec3(0.76,0.98,0.86)*(0.85+0.18*light);"
                + "face=mix(face,vec3(0.73,1.0,0.88),0.22*smoothstep(0.38,0.98,pos.x));"
                + "color=mix(face,vec3(0.035,0.13,0.15),border);}";
        program = MapView.program(vertex,
                "precision mediump float; varying vec3 color; void main(){gl_FragColor=vec4(color,1.0);}");
        position = glGetAttribLocation(program, "pos");
        normal = glGetAttribLocation(program, "norm");
        material = glGetAttribLocation(program, "finish");
        transform = glGetUniformLocation(program, "mvp");
        modelView = glGetUniformLocation(program, "mv");
        outline = glGetUniformLocation(program, "border");

        FloatBuffer mesh = ByteBuffer.allocateDirect(TAIL.length * 6 * 3 * STRIDE)
                .order(ByteOrder.nativeOrder()).asFloatBuffer();
        float[] rear = {-.265f,0,.015f}, tip = {TIP,0,.015f};
        for (int i = 0; i < MID.length; i++) {
            int j = (i+1) % MID.length;
            float finish = i == 0 ? 1f : 0f;
            // The pale upper lip carries the ridge around the back of the two wings.
            float[] innerA = rearLip(TAIL[i], rear), innerB = rearLip(TAIL[j], rear);
            float rim = i == 0 ? 1f : (i == 1 || j == 0) ? 3f : 2f;
            triangle(mesh, rear, innerB, innerA, 2f);
            triangle(mesh, innerA, innerB, TAIL[j], rim);
            triangle(mesh, innerA, TAIL[j], TAIL[i], rim);
            triangle(mesh, TAIL[i], TAIL[j], MID[j], finish);
            triangle(mesh, TAIL[i], MID[j], MID[i], finish);
            triangle(mesh, MID[i], MID[j], tip, finish);
        }
        mesh.flip();
        count = mesh.remaining() / 7;
        int[] names = new int[1];
        glGenBuffers(1,names,0);
        vbo = names[0];
        glBindBuffer(GL_ARRAY_BUFFER,vbo);
        glBufferData(GL_ARRAY_BUFFER,mesh.remaining()*Float.BYTES,mesh,GL_STATIC_DRAW);
        glBindBuffer(GL_ARRAY_BUFFER,0);
    }

    private static float[] rearLip(float[] edge, float[] center) {
        return new float[]{.82f*edge[0]+.18f*center[0], .82f*edge[1]+.18f*center[1],
                           .82f*edge[2]+.18f*center[2]};
    }

    private static void triangle(FloatBuffer mesh,float[] a,float[] b,float[] c,float finish) {
        float ux=b[0]-a[0], uy=b[1]-a[1], uz=b[2]-a[2];
        float vx=c[0]-a[0], vy=c[1]-a[1], vz=c[2]-a[2];
        float nx=uy*vz-uz*vy, ny=uz*vx-ux*vz, nz=ux*vy-uy*vx;
        float length=(float)Math.sqrt(nx*nx+ny*ny+nz*nz);
        for(float[] p:new float[][]{a,b,c}) mesh.put(p).put(nx/length).put(ny/length).put(nz/length).put(finish);
    }

    void draw(float[] pose, float[] vp, float[] view, float projectionY, int height, float density) {
        float clipW = vp[3]*pose[0] + vp[7]*pose[1] + vp[11]*pose[2] + vp[15];
        if (height <= 0 || projectionY <= 0 || clipW <= .001f) return;
        float x=pose[3], y=pose[4], z=pose[5], w=pose[6];
        float normSquared=x*x+y*y+z*z+w*w;
        if (!(normSquared > .0001f)) return;
        float k=2f/normSquared;
        // Android matrices are column-major. The first column is the measured forward axis.
        Matrix.setIdentityM(model,0);
        model[0]=1-k*(y*y+z*z); model[1]=k*(x*y+w*z); model[2]=k*(x*z-w*y);
        model[4]=k*(x*y-w*z); model[5]=1-k*(x*x+z*z); model[6]=k*(y*z+w*x);
        model[8]=k*(x*z+w*y); model[9]=k*(y*z-w*x); model[10]=1-k*(x*x+y*y);
        model[12]=pose[0]; model[13]=pose[1]; model[14]=pose[2];
        float targetPixels=Math.min(48*density,.17f*height);
        float scale=targetPixels * (2*clipW/(projectionY*height)) / SPAN;
        Matrix.scaleM(model,0,scale,scale,scale);
        Matrix.multiplyMM(mvp,0,vp,0,model,0);
        Matrix.multiplyMM(mv,0,view,0,model,0);

        glUseProgram(program);
        glUniformMatrix4fv(transform,1,false,mvp,0);
        glUniformMatrix4fv(modelView,1,false,mv,0);
        glBindBuffer(GL_ARRAY_BUFFER,vbo);
        glEnableVertexAttribArray(position);
        glEnableVertexAttribArray(normal);
        glEnableVertexAttribArray(material);
        glVertexAttribPointer(material,1,GL_FLOAT,false,STRIDE,6*Float.BYTES);
        glVertexAttribPointer(position,3,GL_FLOAT,false,STRIDE,0);
        glVertexAttribPointer(normal,3,GL_FLOAT,false,STRIDE,3*Float.BYTES);

        // Draw last as a pose annotation. Its faces self-occlude even against a dense wall.
        glDepthMask(true);
        glClear(GL_DEPTH_BUFFER_BIT);
        glEnable(GL_DEPTH_TEST);
        glEnable(GL_CULL_FACE);
        glCullFace(GL_FRONT);
        glDepthMask(false);
        glUniform1f(outline,1);
        glDrawArrays(GL_TRIANGLES,0,count);
        glCullFace(GL_BACK);
        glDepthMask(true);
        glUniform1f(outline,0);
        glDrawArrays(GL_TRIANGLES,0,count);
        glDisable(GL_CULL_FACE);
        glDisableVertexAttribArray(position);
        glDisableVertexAttribArray(normal);
        glDisableVertexAttribArray(material);
        glBindBuffer(GL_ARRAY_BUFFER,0);
    }
}
