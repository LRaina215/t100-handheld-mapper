package dev.t100.scan;

import android.app.Activity;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.*;
import java.net.*;
import java.nio.*;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public final class ScanActivity extends Activity {
    private static final String HOST="10.42.75.1";
    private static final int PORT=31881;
    private final Handler main=new Handler(Looper.getMainLooper());
    private MapView map;
    private GridPreview grid;
    private LinearLayout gridPanel;
    private TextView gridCaption, roof, follow, overview, plan, fitGrid, closeGrid, frontierToggle;
    private LinearLayout cameraBar;
    private MapView.Camera selectedCamera;
    private boolean gridExpanded, hasGrid, showFrontiers;
    private FrameLayout.LayoutParams miniLayout;
    private String gridStatus = "等待二维栅格";
    private TextView status, trackKey;
    private CaptureControls capture;
    private volatile int generation,points,poses;
    private volatile long lastPose;
    private volatile String connection="正在连接";
    private volatile String requestedSavedMap = "", displayedSavedMap = "";
    private boolean savedSyncFailed;
    private volatile Socket active;
    private Thread reader;
    private final Runnable refresh=new Runnable(){public void run(){
        trackKey.setVisibility(!gridExpanded && poses > 0 ? View.VISIBLE : View.GONE);
        if (gridExpanded) {
            status.setText(gridStatus);
            main.postDelayed(this,400);
            return;
        }
        setCameraHighlight(map.camera());
        String text=connection;
        if (!displayedSavedMap.isEmpty() && displayedSavedMap.equals(requestedSavedMap)) {
            text = "已保存地图";
        } else if (!requestedSavedMap.isEmpty()) {
            text = savedSyncFailed ? "实时预览 · 保存地图待同步" : "正在同步保存地图";
        } else if("已连接".equals(text)) {
            if(capture.playingReplay())text=poses==0 ? "等待回放数据" : "录包回放";
            else if(poses==0)text="等待建图数据";
            else if(SystemClock.elapsedRealtime()-lastPose<2000)text="实时建图";
            else text="实时预览 · 等待新数据";
        }
        String offset = poses > 0 ? String.format(Locale.CHINA, "   ·   距起点 %.1f m", map.horizontalOffset()) : "";
        status.setText(String.format(Locale.CHINA,"%s   ·   %,d 点   ·   %,d 个位姿%s",text,points,poses,offset));
        main.postDelayed(this,400);
    }};
    private int dp(int x){return Math.round(getResources().getDisplayMetrics().density*x);}
    private GradientDrawable panel(){GradientDrawable d=new GradientDrawable();d.setColor(Color.argb(215,18,32,42));d.setCornerRadius(dp(12));return d;}
    private TextView label(String value,int size){
        TextView t=new TextView(this);t.setText(value);t.setTextSize(size);t.setTextColor(0xffe9f6f5);t.setTypeface(Typeface.create("sans-serif-medium",0));
        t.setPadding(dp(14),dp(9),dp(14),dp(9));t.setBackground(panel());return t;
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().getDecorView().setSystemUiVisibility(5894);
        FrameLayout root=new FrameLayout(this); map=new MapView(this);root.addView(map);
        grid = new GridPreview(this);
        gridPanel = new LinearLayout(this);
        gridPanel.setOrientation(LinearLayout.VERTICAL);
        gridPanel.setBackground(panel());
        gridPanel.setClipToOutline(true);
        gridPanel.setElevation(dp(2));
        gridCaption = new TextView(this);
        gridCaption.setGravity(Gravity.CENTER_VERTICAL);
        gridCaption.setSingleLine(true);
        gridCaption.setTextSize(12);
        gridCaption.setTextColor(0xffe9f6f5);
        gridCaption.setPadding(dp(8), 0, dp(8), 0);
        gridPanel.addView(gridCaption, new LinearLayout.LayoutParams(-1, dp(24)));
        gridPanel.addView(grid, new LinearLayout.LayoutParams(-1, 0, 1));
        gridPanel.setContentDescription("放大二维小地图");
        gridPanel.setOnClickListener(v -> setGridExpanded(true));
        gridPanel.setVisibility(View.GONE);
        miniLayout = new FrameLayout.LayoutParams(dp(158), dp(124), Gravity.TOP | Gravity.RIGHT);
        root.addView(gridPanel, miniLayout);
        status=label("正在连接",14);
        status.setSingleLine(true);
        status.setEllipsize(android.text.TextUtils.TruncateAt.END);
        LinearLayout controls=new LinearLayout(this);
        roof=label("顶部 隐藏",14);
        fitGrid=label("适应全图",14);
        closeGrid=label("收起小地图",14);
        follow=label("跟随",14);
        overview=label("全图",14);
        plan=label("俯视",14);
        frontierToggle = label("", 14);
        showFrontiers = getPreferences(MODE_PRIVATE).getBoolean("showFrontiers", true);
        updateFrontierControls();
        frontierToggle.setVisibility(View.GONE);
        frontierToggle.setOnClickListener(v -> {
            showFrontiers = !showFrontiers;
            getPreferences(MODE_PRIVATE).edit().putBoolean("showFrontiers", showFrontiers).apply();
            updateFrontierControls();
        });
        roof.setOnClickListener(v -> {
            boolean showRoof = !roof.isSelected();
            roof.setSelected(showRoof);
            roof.setText(showRoof ? "顶部 显示" : "顶部 隐藏");
            map.setHideRoof(!showRoof);
        });
        follow.setOnClickListener(v -> selectCamera(MapView.Camera.FOLLOW));
        overview.setOnClickListener(v -> selectCamera(MapView.Camera.OVERVIEW));
        overview.setContentDescription("全图，长按显示全部回波");
        overview.setOnLongClickListener(v -> {
            map.overview(true);
            setCameraHighlight(MapView.Camera.OVERVIEW);
            return true;
        });
        plan.setContentDescription("俯视点云");
        plan.setOnClickListener(v -> selectCamera(MapView.Camera.PLAN));
        fitGrid.setOnClickListener(v -> grid.fit());
        closeGrid.setOnClickListener(v -> setGridExpanded(false));
        cameraBar = new LinearLayout(this);
        cameraBar.setBackground(panel());
        cameraBar.setPadding(dp(2),dp(2),dp(2),dp(2));
        for (TextView button : new TextView[]{follow, overview, plan}) {
            button.setPadding(dp(12),dp(7),dp(12),dp(7));
            cameraBar.addView(button);
        }
        setCameraHighlight(MapView.Camera.FOLLOW);
        fitGrid.setVisibility(View.GONE);
        closeGrid.setVisibility(View.GONE);
        controls.addView(roof);
        for (View button : new View[]{cameraBar, frontierToggle, fitGrid, closeGrid}) {
            LinearLayout.LayoutParams slot = new LinearLayout.LayoutParams(-2,-2);
            slot.leftMargin=dp(7);
            controls.addView(button,slot);
        }
        FrameLayout.LayoutParams bottom=new FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.RIGHT);
        bottom.setMargins(0,0,dp(16),dp(12));root.addView(controls,bottom);
        TextView scan=label("开始实扫",14), replay=label("回放",14), history=label("录包",14);
        TextView activity=label("正在连接树莓派",12);
        LinearLayout topBar=new LinearLayout(this);
        topBar.setGravity(Gravity.CENTER_VERTICAL);
        topBar.addView(status,new LinearLayout.LayoutParams(-2,-2));
        status.setMaxWidth(Math.max(dp(120), getResources().getDisplayMetrics().widthPixels - dp(296)));
        topBar.addView(new View(this),new LinearLayout.LayoutParams(0,0,1));
        for (TextView button : new TextView[]{history,replay,scan}) {
            LinearLayout.LayoutParams buttonLayout=new LinearLayout.LayoutParams(-2,-2);
            buttonLayout.leftMargin=dp(7);
            topBar.addView(button,buttonLayout);
        }
        FrameLayout.LayoutParams top=new FrameLayout.LayoutParams(-1,-2,Gravity.TOP);
        top.setMargins(dp(16),dp(12),dp(16),0);
        root.addView(topBar,top);
        trackKey=label("",12);
        updateTrackKey(selectedCamera);
        trackKey.setPadding(dp(8),dp(3),dp(8),dp(3));
        trackKey.setVisibility(View.GONE);
        root.addView(trackKey,new FrameLayout.LayoutParams(-2,-2,Gravity.TOP | Gravity.LEFT));
        FrameLayout.LayoutParams activityCorner=new FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.LEFT);
        activity.setMaxLines(2);
        activity.setMaxWidth(dp(350));
        activityCorner.setMargins(dp(16),0,0,dp(12));
        root.addView(activity,activityCorner);
        root.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            int width = Math.min(dp(180), root.getWidth() / 4);
            int topMargin = topBar.getBottom() + dp(8);
            trackKey.setTranslationX(dp(16));
            trackKey.setTranslationY(topMargin);
            int height = Math.max(1, Math.min(width * 4 / 5, controls.getTop() - dp(8) - topMargin));
            if (miniLayout.width == width && miniLayout.height == height && miniLayout.topMargin == topMargin) return;
            miniLayout = new FrameLayout.LayoutParams(width, height, Gravity.TOP | Gravity.RIGHT);
            miniLayout.setMargins(0,topMargin,dp(16),0);
            if (!gridExpanded) gridPanel.setLayoutParams(miniLayout);
        });
        capture=new CaptureControls(this,scan,replay,history,activity);
        setContentView(root);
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

    private void updateTrackKey(MapView.Camera camera) {
        SpannableString markers = new SpannableString(camera == MapView.Camera.OVERVIEW
                ? "◆ 起点　➤ 设备朝向　·　长按全图看全部回波" : "◆ 起点　➤ 设备朝向");
        markers.setSpan(new ForegroundColorSpan(0xffffd152), 0, 4, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        markers.setSpan(new ForegroundColorSpan(0xff51ffce), 5, 11, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        trackKey.setText(markers);
    }

    private void selectCamera(MapView.Camera camera) {
        if (camera == MapView.Camera.FOLLOW) map.followPose();
        else if (camera == MapView.Camera.PLAN) map.planView();
        else map.overview(false);
        setCameraHighlight(camera);
    }

    private void setCameraHighlight(MapView.Camera camera) {
        if (selectedCamera == camera) return;
        selectedCamera = camera;
        if (trackKey != null) updateTrackKey(camera);
        styleMode(follow, camera == MapView.Camera.FOLLOW);
        styleMode(overview, camera == MapView.Camera.OVERVIEW);
        styleMode(plan, camera == MapView.Camera.PLAN);
        roof.setVisibility(gridExpanded ? View.GONE : View.VISIBLE);
    }

    private void styleMode(TextView button, boolean selected) {
        button.setSelected(selected);
        GradientDrawable background = panel();
        background.setColor(selected ? 0xffb4efda : Color.TRANSPARENT);
        button.setBackground(background);
        button.setTextColor(selected ? 0xff163b37 : 0xffc2d3d4);
    }

    private void updateFrontierControls() {
        grid.setShowFrontiers(showFrontiers);
        frontierToggle.setText(showFrontiers ? "补扫提示 开" : "补扫提示 关");
        frontierToggle.setTextColor(showFrontiers ? 0xffffb16f : 0xffe9f6f5);
        gridCaption.setText(showFrontiers && grid.hasFrontiers() ? "二维地图 · 橙线可补扫 ↗" : "二维地图　放大 ↗");
    }

    private void setGridExpanded(boolean expanded) {
        if (gridExpanded == expanded) return;
        gridExpanded = expanded;
        grid.fit();
        grid.setExpanded(expanded);
        gridPanel.setElevation(expanded ? 0 : dp(2));
        gridPanel.setClickable(!expanded);
        gridPanel.setContentDescription(expanded ? null : "放大二维小地图");
        gridPanel.setLayoutParams(expanded ? new FrameLayout.LayoutParams(-1, -1) : miniLayout);
        gridCaption.setVisibility(expanded ? View.GONE : View.VISIBLE);
        gridPanel.setVisibility(expanded || hasGrid ? View.VISIBLE : View.GONE);
        frontierToggle.setVisibility(expanded ? View.VISIBLE : View.GONE);
        roof.setVisibility(expanded ? View.GONE : View.VISIBLE);
        cameraBar.setVisibility(expanded ? View.GONE : View.VISIBLE);
        fitGrid.setVisibility(expanded ? View.VISIBLE : View.GONE);
        closeGrid.setVisibility(expanded ? View.VISIBLE : View.GONE);
        trackKey.setVisibility(!expanded && poses > 0 ? View.VISIBLE : View.GONE);
        if (expanded) status.setText(gridStatus);
    }

    @Override public void onBackPressed() {
        if (gridExpanded) setGridExpanded(false);
        else super.onBackPressed();
    }

    void clearGrid() {
        hasGrid = false;
        grid.fit();
        grid.setFrame(null, GridFrontiers.NONE, null);
        if (!gridExpanded) gridPanel.setVisibility(View.GONE);
    }

    void setGridStatus(String message) {
        gridStatus = message;
        if (gridExpanded) status.setText(message);
    }

    void showGrid(Bitmap bitmap, float[] openings, boolean finished, GridGeometry geometry) {
        hasGrid = true;
        grid.setFrame(bitmap, openings, geometry);
        updateFrontierControls();
        gridPanel.setVisibility(View.VISIBLE);
        setGridStatus((finished ? "已保存栅格" : "实时栅格") + "　白 空闲 · 黑 障碍 · 灰 未知");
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
        map.queueEvent(() -> {
            if (!id.equals(requestedSavedMap)) return;
            FloatBuffer gridPoses = saved.poses.asReadOnlyBuffer();
            map.showSavedView(saved);
            main.post(() -> {
                grid.resetTrack(id);
                grid.appendTrack(gridPoses, saved.poseCount);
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
                connection="已连接";
                final Socket streamSocket = s;
                DataInputStream in=new DataInputStream(new BufferedInputStream(s.getInputStream(),65536));
                byte[] h=new byte[12];
                while(id==generation){
                    in.readFully(h);
                    ByteBuffer header=ByteBuffer.wrap(h).order(ByteOrder.LITTLE_ENDIAN);
                    if(header.getInt()!=0x314d3154)throw new IOException("bad map signature");
                    int kind=header.getInt(), n=header.getInt();
                    if(n<0||kind<1||kind>4||(kind==2&&n>300000)||(kind==3&&n>24000)||((kind==1||kind==4)&&n!=0))throw new IOException("bad map packet");
                    if(kind==4)continue;
                    byte[] body=new byte[n*(kind==2?12:28)];in.readFully(body);
                    FloatBuffer data=ByteBuffer.wrap(body).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
                    CountDownLatch done=new CountDownLatch(1);
                    map.queueEvent(()->{
                        try {
                            if(id!=generation || streamSocket.isClosed() || !displayedSavedMap.isEmpty())return;
                            if(kind==1){
                                map.resetMap();
                                main.post(() -> grid.resetTrack(""));
                                points=poses=0;lastPose=0;
                            }
                            if(kind==2){map.points(data,n);points+=n;}
                            if(kind==3&&n>0){
                                FloatBuffer gridPoses = data.asReadOnlyBuffer();
                                map.trajectory(data,n);
                                main.post(() -> grid.appendTrack(gridPoses, n));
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
