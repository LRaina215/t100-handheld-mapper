package dev.t100.scan;

import android.app.Activity;
import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.view.WindowManager;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public final class ScanActivity extends Activity {
    private static final String HOST="10.42.75.1";
    private static final int PORT=31881;
    private final Handler main=new Handler(Looper.getMainLooper());
    private MapView map;
    private GridPreview grid;
    private ScanHud hud;
    private CaptureControls capture;
    private volatile int generation, points, poses;
    private volatile long lastPose;
    private volatile String connection = "正在连接";
    private volatile String requestedSavedMap = "", displayedSavedMap = "";
    private String liveScanId = "";
    private volatile boolean holdScene;
    private boolean savedSyncFailed;
    private volatile Socket active;
    private Thread reader;
    private final Runnable refresh = new Runnable() {
        public void run() {
            hud.render(connection, displayedSavedMap, requestedSavedMap, savedSyncFailed, points, poses, lastPose);
            main.postDelayed(this, 300);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().getDecorView().setSystemUiVisibility(5894);
        map = new MapView(this);
        grid = new GridPreview(this);
        hud = new ScanHud(this, map, grid);
        capture = new CaptureControls(this, hud.action, hud.replay, hud.history);
        setContentView(hud);
    }

    @Override protected void onResume(){
        super.onResume();map.onResume();final int id=++generation;
        reader=new Thread(()->connectLoop(id),"t100-map-stream");reader.start();refresh.run();capture.resume();
    }
    @Override protected void onPause(){
        capture.pause();
        ++generation;main.removeCallbacks(refresh);Socket s=active;
        if(s!=null)try{s.close();}catch(IOException ignored){}
        if(reader!=null)reader.interrupt();
        map.onPause();super.onPause();
    }
    @Override protected void onDestroy(){ capture.destroy(); super.onDestroy(); }

    @Override public void onBackPressed() {
        if (hud.closePicker()) return;
        if (hud.isExpanded()) hud.expand(false);
        else super.onBackPressed();
    }

    void clearGrid() { hud.clearGrid(); }
    void setGridStatus(String message) { hud.gridStatus(message); }
    void showGrid(GridPreview.Frame frame, boolean finished) {
        hud.showGrid(frame);
        hud.gridStatus((finished ? "已保存栅格" : "实时栅格") + "　蓝灰 空地 · 亮色 障碍 · 暗色 未知");
    }

    void captureStatus(String stage, JSONObject info, String transfer) {
        String id = info == null ? "" : info.optString("id");
        if ("recording".equals(stage) || "starting".equals(stage)) {
            if (!id.equals(liveScanId)) map.chasePose();
            liveScanId = id;
        }
        if ("idle".equals(stage)) liveScanId = "";
        if (!"offline".equals(stage)) {
            holdScene = "saving".equals(stage) || ("ready".equals(stage)
                    && !id.isEmpty() && id.equals(liveScanId) && info.optBoolean("map"));
        }
        hud.capture(stage, info, transfer);
    }

    void followLiveMap() {
        if (requestedSavedMap.isEmpty() && displayedSavedMap.isEmpty()) return;
        requestedSavedMap = "";
        map.queueEvent(() -> {
            if (!requestedSavedMap.isEmpty()) return;
            map.beginLiveView();
            main.post(() -> grid.resetTrack(""));
            points = poses = 0;
            lastPose = 0;
            displayedSavedMap = "";
            Socket socket = active;
            if (socket != null) try { socket.close(); } catch (IOException ignored) {}
        });
        map.requestRender();
    }

    boolean needsSavedMap(String id) {
        if (!id.equals(requestedSavedMap)) savedSyncFailed = false;
        requestedSavedMap = id;
        return !id.equals(displayedSavedMap);
    }

    void savedMapFailed(String id) {
        if (id.equals(requestedSavedMap)) savedSyncFailed = true;
    }

    void showSavedMap(String id, SavedView saved) {
        if (!id.equals(requestedSavedMap)) return;
        savedSyncFailed = false;
        final boolean sameScan = id.equals(liveScanId);
        map.queueEvent(() -> {
            if (!id.equals(requestedSavedMap)) return;
            FloatBuffer gridPoses = saved.poses.asReadOnlyBuffer();
            map.showSavedView(saved, sameScan && poses > 0 && displayedSavedMap.isEmpty());
            float forwardX = map.travelHeading.x(), forwardY = map.travelHeading.y();
            main.post(() -> {
                grid.resetTrack(id);
                grid.appendTrack(gridPoses, saved.poseCount, false, forwardX, forwardY);
            });
            points = saved.pointCount;
            poses = saved.poseCount;
            displayedSavedMap = id;
            Log.i("T100SavedView", id + " " + points + " points " + poses + " poses " + saved.digest);
        });
        map.requestRender();
    }

    private Socket wifiSocket() throws IOException{
        ConnectivityManager cm=(ConnectivityManager)getSystemService(Context.CONNECTIVITY_SERVICE);
        for(Network n:cm.getAllNetworks()){
            NetworkCapabilities c=cm.getNetworkCapabilities(n);
            if(c!=null && c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return n.getSocketFactory().createSocket();
        }
        return new Socket();
    }
    private void connectLoop(int id){
        while(id==generation && !Thread.currentThread().isInterrupted()){
            try(Socket s=wifiSocket()){
                if(id!=generation) return;
                active=s; s.connect(new InetSocketAddress(HOST,PORT),2500);s.setSoTimeout(8000);
                if(id!=generation)return;
                // A legacy Pi ignores the opt-in and continues to send the original XYZ layout.
                s.getOutputStream().write(new byte[]{'T','1','I','1'});
                connection="已连接";
                final Socket streamSocket = s;
                DataInputStream in=new DataInputStream(new BufferedInputStream(s.getInputStream(),65536));
                byte[] h=new byte[12];
                boolean pastSnapshot = false;
                while(id==generation){
                    in.readFully(h);
                    ByteBuffer header=ByteBuffer.wrap(h).order(ByteOrder.LITTLE_ENDIAN);
                    if(header.getInt()!=0x314d3154)throw new IOException("bad map signature");
                    int kind=header.getInt(), n=header.getInt();
                    if(n<0||kind<1||kind>6||(kind==5&&n>1200000)||(kind==2&&n>300000)||(kind==3&&n>24000)||((kind==1||kind==4)&&n!=0))throw new IOException("bad map packet");
                    if(kind==4)continue;
                    if (kind == 1) pastSnapshot = false;
                    if (kind == 2 && n == 0) pastSnapshot = true;
                    final boolean liveIncrement = pastSnapshot;
                    byte[] body=new byte[kind==6 ? 0 : n*(kind==2?12:kind==5?16:28)];in.readFully(body);
                    FloatBuffer data=ByteBuffer.wrap(body).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
                    CountDownLatch done=new CountDownLatch(1);
                    map.queueEvent(()->{
                        try {
                            if(id!=generation || streamSocket.isClosed() || holdScene || !displayedSavedMap.isEmpty())return;
                            if(kind==1){
                                map.resetMap();
                                main.post(() -> grid.resetTrack(""));
                                points=poses=0;lastPose=0;
                            }
                            if(kind==6) map.setSourceSpacing(n);
                            if(kind==2 || kind==5){
                                if (n == 0) map.endSnapshot();
                                else { map.points(data,n,kind==5); points+=n; }
                            }
                            if(kind==3&&n>0){
                                FloatBuffer gridPoses = data.asReadOnlyBuffer();
                                map.trajectory(data,n);
                                float forwardX = map.travelHeading.x(), forwardY = map.travelHeading.y();
                                main.post(() -> grid.appendTrack(gridPoses, n, liveIncrement, forwardX, forwardY));
                                poses+=n;lastPose=SystemClock.elapsedRealtime();
                            }
                        } finally {done.countDown();}
                    });
                    map.requestRender();
                    if(!done.await(5,TimeUnit.SECONDS))throw new IOException("renderer unavailable");
                }
            } catch(InterruptedException e){return;}
              catch(IOException | RuntimeException e){if(id==generation)connection="等待树莓派热点";}
            if(id!=generation)return;
            try{Thread.sleep(900);}catch(InterruptedException e){return;}
        }
    }
}
