package dev.t100.scan;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/** Run with java -ea dev.t100.scan.PreviewTest after compiling alongside TravelHeading, PreviewVoxels and GridFrontiers. */
public final class PreviewTest {
    public static void main(String[] args) {
        travel();
        openings();
        hints();
        displayDensity();
    }

    private static void displayDensity() {
        PreviewVoxels level = new PreviewVoxels();
        assert level.first(.01f, 0, 0);
        assert !level.first(.06f, 0, 0);
        assert level.first(-.01f, 0, 0);
        for (int i=1; i<=100000; i++) assert level.first(i, i+1, -i);
        for (int i=1; i<=100000; i++) assert !level.first(i, i+1, -i);
        level.reset();
        assert level.first(.01f, 0, 0);
    }

    private static void hints() {
        assert GridFrontiers.hint(0,899,13894).equals("地面观测少");
        assert GridFrontiers.hint(2,899,13894).equals("补扫 2 处");
        assert GridFrontiers.hint(0,5,110).equals("补扫 0 处");
        assert GridFrontiers.hint(0,39,361).equals("地面观测少");
        assert GridFrontiers.hint(0,40,360).equals("补扫 0 处");
        assert GridFrontiers.hint(0,47009,3011).equals("补扫 0 处");
    }

    private static void travel() {
        TravelHeading direction = new TravelHeading();
        TravelHeading.Chase camera = direction.new Chase();
        direction.add(0,0);
        direction.add(.02f,-.01f);
        assert !direction.known();
        direction.add(.30f,0);
        assert direction.known() && direction.x() > .99;
        float[] pose = {.30f,0,1}, target = new float[3];
        camera.advance(target, pose, .01);
        for(int i=0;i<6;i++) direction.add(.30f,.2f*(i+1));
        assert direction.y() > .99;
        pose[1] = 1.2f;
        float previous = camera.heading();
        for(int i=0;i<200;i++) {
            camera.advance(target,pose,.016);
            float yaw = camera.heading();
            assert yaw-previous <= .016*1.961;
            if(i==0) assert target[1]>0 && target[1]<.1 && yaw < .02;
            previous=yaw;
        }
        assert Math.abs(target[1]-pose[1]) < .003;
        assert Math.abs(camera.heading()-Math.PI/2)<.02;
        direction.reset();
        camera.reset();
        assert !direction.known();
        direction.add(1,0);direction.add(0,0);
        camera.advance(target,new float[]{0,0,0},.02);
        assert direction.x() < -.99 && target[1]==0;
    }

    private static void openings() {
        // Six simultaneous openings, with the farthest over six metres from the scanner.
        int w=240, h=22;
        byte[] pixels = new byte[w*h];
        Arrays.fill(pixels, GridFrontiers.UNKNOWN);
        for(int x=6; x<w; x+=40) {
            for(int y=1;y<10;y++) Arrays.fill(pixels,y*w+x,y*w+x+20,GridFrontiers.FREE);
            for(int y=0;y<10;y++) {
                pixels[y*w+x-1]=pixels[y*w+x+20]=GridFrontiers.WALL;
            }
        }
        List<float[]> paths = GridFrontiers.find(pixels,w,h,.05);
        assert paths.size()==6;
        List<GridFrontiers.Opening> state = GridFrontiers.stabilize(paths,.05,0.,1.,0.,true,Collections.emptyList());
        for (GridFrontiers.Opening p: state) assert !p.active;
        // Growing the crop to the left must preserve the world's existing suggestions.
        for(float[] path: paths) for(int i=0;i<path.length;i+=2) path[i]+=20;
        state = GridFrontiers.stabilize(paths,.05,-1.,1.,0.,true,state);
        for (GridFrontiers.Opening p:state) assert p.active;
        Arrays.fill(pixels,10*w,11*w,GridFrontiers.WALL);
        paths=GridFrontiers.find(pixels,w,h,.05);
        state=GridFrontiers.stabilize(paths,.05,0.,1.,0.,true,state);
        assert state.isEmpty();
    }
}
