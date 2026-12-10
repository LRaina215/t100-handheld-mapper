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
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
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
    private String gridStatus = "等待二维栅格";
    private TextView status;
    private CaptureControls capture;
    private volatile int generation,points,poses;
    private volatile long lastPose;
    private volatile String connection="正在连接";
    private volatile String requestedSavedMap = "", displayedSavedMap = "";
    private boolean savedSyncFailed;
    private volatile Socket active;
    private Thread reader;
    private final Runnable refresh=new Runnable(){public void run(){
        if (viewingGrid()) {
            status.setText(gridStatus);
            main.postDelayed(this,400);
            return;
        }
        String text=connection;
        if (!displayedSavedMap.isEmpty() && displayedSavedMap.equals(requestedSavedMap)) {
            text = "已同步保存地图";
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
        grid.setVisibility(View.GONE);
        root.addView(grid);
        status=label("正在连接",14);
        status.setSingleLine(true);
        status.setEllipsize(android.text.TextUtils.TruncateAt.END);
        LinearLayout controls=new LinearLayout(this);
        TextView roof=label("显示顶部",14), fit=label("全图",14), plan=label("地图视图 ▾",14), follow=label("近景跟随",14);
        roof.setOnClickListener(v -> {
            boolean hidden = roof.isSelected();
            roof.setSelected(!hidden);
            roof.setText(hidden ? "显示顶部" : "隐藏顶部");
            map.setHideRoof(hidden);
        });
        plan.setOnClickListener(v -> {
            PopupMenu menu = new PopupMenu(this, plan);
            menu.getMenu().add(0, 1, 0, "三维点云");
            menu.getMenu().add(0, 2, 1, "轨迹俯视");
            menu.getMenu().add(0, 3, 2, "二维栅格");
            menu.setOnMenuItemClickListener(choice -> {
                boolean wasGrid = viewingGrid();
                boolean twoD = choice.getItemId() == 3;
                grid.setVisibility(twoD ? View.VISIBLE : View.GONE);
                roof.setVisibility(twoD ? View.GONE : View.VISIBLE);
                follow.setVisibility(twoD ? View.GONE : View.VISIBLE);
                plan.setText(twoD ? "二维栅格 ▾" : "地图视图 ▾");
                if (choice.getItemId() == 2) map.planView();
                if (choice.getItemId() == 1 && !wasGrid) map.overview();
                if (twoD) capture.refreshGrid();
                return true;
            });
            menu.show();
        });
        fit.setOnClickListener(v -> { if (viewingGrid()) grid.fit(); else map.overview(); });
        follow.setOnClickListener(v->map.followPose());
        controls.addView(roof);LinearLayout.LayoutParams item=new LinearLayout.LayoutParams(-2,-2);item.leftMargin=dp(7);controls.addView(fit,item);controls.addView(plan,item);controls.addView(follow,item);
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
        FrameLayout.LayoutParams activityCorner=new FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.LEFT);
        activity.setMaxLines(2);
        activity.setMaxWidth(dp(350));
        activityCorner.setMargins(dp(16),0,0,dp(12));
        root.addView(activity,activityCorner);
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

    boolean viewingGrid() { return grid.getVisibility() == View.VISIBLE; }

    void clearGrid() {
        grid.fit();
        grid.setBitmap(null);
    }

    void setGridStatus(String message) {
        gridStatus = message;
        if (viewingGrid()) status.setText(message);
    }

    void showGrid(Bitmap bitmap, boolean finished) {
        grid.setBitmap(bitmap);
        setGridStatus((finished ? "已保存栅格" : "实时栅格") + "　白 空闲 · 黑 障碍 · 灰 未知");
    }

    void followLiveMap() {
        if (requestedSavedMap.isEmpty() && displayedSavedMap.isEmpty()) return;
        requestedSavedMap = "";
        map.queueEvent(() -> {
            if (!requestedSavedMap.isEmpty()) return;
            map.resetMap();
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
            map.showSavedView(saved);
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
                            if(kind==1){map.resetMap();points=poses=0;lastPose=0;}
                            if(kind==2){map.points(data,n);points+=n;}
                            if(kind==3&&n>0){map.trajectory(data,n);poses+=n;lastPose=SystemClock.elapsedRealtime();}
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
