package dev.t100.scan;

import android.app.AlertDialog;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.SystemClock;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;
import java.util.Locale;

/** Landscape operator display. Camera controls act on the cloud, the inset opens the grid. */
final class ScanHud extends FrameLayout {
    private static final int BG = 0xff111a20, PANEL = 0xf51a272d, EDGE = 0xff43555c;
    private static final int WHITE = 0xffeaf2f2, MUTED = 0xffadc1c6, MINT = 0xff63e3c2, AMBER = 0xffffb547;
    private final ScanActivity host;
    private final MapView map;
    private final GridPreview grid;
    private final Typeface face;
    final TextView action, replay, history;
    private final TextView badge, clock, gridName, roof, frontier, fit, back, alert, big, prompt;
    private final LinearLayout cameras, gridPanel, center, statusRow, newPointsKey;
    private final FrameLayout viewport;
    private final SceneScale scale;
    private final View statusDot;
    private final TextView[] modes = new TextView[3];
    private MapView.Camera lastCamera;
    private boolean expanded, hasGrid, showFrontiers, hideRoof = true;
    private LayoutParams mini;
    private JSONObject info = new JSONObject();
    private String phase = "offline", transfer = "", gridStatus = "", details = "";
    private long receivedAt, lastTick, moveCueUntil;
    private boolean movementPending, actionEnabled;
    private int shownIndicator;
    private int elapsed, duration;
    private boolean warning;

    ScanHud(ScanActivity host, MapView map, GridPreview grid) {
        super(host);
        this.host = host;
        this.map = map;
        this.grid = grid;
        this.face = Typeface.createFromAsset(host.getAssets(), "hud.otf");
        setBackgroundColor(BG);
        viewport = new FrameLayout(host);
        LayoutParams window = new LayoutParams(-1, -1);
        window.bottomMargin = d(50);
        addView(viewport, window);
        viewport.addView(map, new LayoutParams(-1, -1));

        gridPanel = new LinearLayout(host);
        gridPanel.setOrientation(LinearLayout.VERTICAL);
        gridPanel.setBackground(surface(0xff17262d, EDGE, 7));
        gridPanel.setClipToOutline(true);
        gridPanel.setPadding(d(1), d(1), d(1), d(1));
        gridName = label("二维通行图　↗", 12, WHITE);
        gridName.setGravity(Gravity.CENTER_VERTICAL);
        gridName.setPadding(d(8), 0, 0, 0);
        gridPanel.addView(gridName, new LinearLayout.LayoutParams(-1,d(23)));
        gridPanel.addView(grid, new LinearLayout.LayoutParams(-1,0,1));
        mini = miniLayout(d(145),d(100));
        viewport.addView(gridPanel,mini);
        gridPanel.setVisibility(GONE);
        gridPanel.setOnClickListener(v -> expand(true));
        gridPanel.setContentDescription("放大二维小地图");

        statusRow = row();
        statusRow.setPadding(d(9),0,d(10),0);
        statusRow.setBackground(surface(PANEL,EDGE,7));
        statusDot = new View(host);
        statusDot.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        statusRow.addView(statusDot,new LinearLayout.LayoutParams(d(9),d(9)));
        badge = label("连接中", 15, WHITE);
        badge.setPadding(d(7),0,d(7),0);
        statusRow.addView(badge);
        clock = label("",14,MUTED);
        clock.setFontFeatureSettings("tnum");
        statusRow.addView(clock);
        statusRow.setOnClickListener(v -> new AlertDialog.Builder(host).setTitle("采集详情")
                .setMessage(details).setPositiveButton("关闭",null).show());
        statusRow.setContentDescription("查看采集详情");
        LayoutParams top = new LayoutParams(-2,d(39),Gravity.TOP|Gravity.LEFT);
        top.setMargins(d(12),d(9),0,0);
        viewport.addView(statusRow,top);

        newPointsKey = row();
        newPointsKey.setPadding(d(7), 0, d(8), 0);
        newPointsKey.setBackground(surface(PANEL, 0, 4));
        View swatch = new View(host);
        swatch.setBackgroundColor(AMBER);
        newPointsKey.addView(swatch, new LinearLayout.LayoutParams(d(6), d(6)));
        TextView keyLabel = label("新加入的点", 11, MUTED);
        keyLabel.setPadding(d(5), 0, 0, 0);
        newPointsKey.addView(keyLabel);
        LayoutParams keyPosition = new LayoutParams(-2, d(22), Gravity.TOP|Gravity.LEFT);
        keyPosition.setMargins(d(12), d(51), 0, 0);
        viewport.addView(newPointsKey, keyPosition);
        newPointsKey.setVisibility(GONE);

        scale = new SceneScale();
        LayoutParams ruler = new LayoutParams(d(90),d(30),Gravity.BOTTOM|Gravity.LEFT);
        ruler.setMargins(d(13),0,0,d(7)); viewport.addView(scale,ruler);

        center = new LinearLayout(host);
        center.setOrientation(LinearLayout.VERTICAL); center.setGravity(Gravity.CENTER);
        center.setPadding(d(16),d(6),d(16),d(10));
        center.setBackground(surface(0xed19262d,EDGE,12));
        big=label("",32,WHITE);prompt=label("",14,MUTED);
        center.addView(big);center.addView(prompt);center.setVisibility(GONE);
        viewport.addView(center,new LayoutParams(-2,-2,Gravity.CENTER));

        alert=label("",13,WHITE);
        alert.setPadding(d(11),d(5),d(11),d(5));alert.setMaxLines(2);
        alert.setEllipsize(TextUtils.TruncateAt.END);alert.setVisibility(GONE);
        alert.setOnClickListener(v -> statusRow.performClick());
        LayoutParams notice = new LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.LEFT);
        notice.setMargins(d(12),0,d(10),d(8));viewport.addView(alert,notice);

        LinearLayout bar = row();bar.setBackgroundColor(0xff1a272d);
        bar.setPadding(d(9),0,d(10),0);
        addView(bar,new LayoutParams(-1,d(50),Gravity.BOTTOM));
        View rule = new View(host); rule.setBackgroundColor(0xff3b4c52);
        LayoutParams edge = new LayoutParams(-1,d(1),Gravity.BOTTOM);
        edge.bottomMargin=d(49);addView(rule,edge);
        cameras=row();bar.addView(cameras);
        String[] names={"跟随","全图","俯视点云"};
        MapView.Camera[] targets={MapView.Camera.FOLLOW,MapView.Camera.OVERVIEW,MapView.Camera.PLAN};
        for(int i=0;i<names.length;i++){
            TextView b=button(names[i]);modes[i]=b;MapView.Camera target=targets[i];
            cameras.addView(b,slot());
            b.setOnClickListener(v -> {
                if(target==MapView.Camera.FOLLOW)map.followPose();
                else if(target==MapView.Camera.PLAN)map.planView();
                else map.overview(false);
                select(target);
            });
        }
        modes[1].setContentDescription("全图，长按显示全部回波");
        modes[1].setOnLongClickListener(v -> {map.overview(true);select(MapView.Camera.OVERVIEW);return true;});
        roof=button("顶部 已隐藏");bar.addView(roof,slot());
        roof.setOnClickListener(v -> {hideRoof=!hideRoof;map.setHideRoof(hideRoof);
            roof.setText(hideRoof?"顶部 已隐藏":"顶部 已显示");roof.setSelected(hideRoof);});
        frontier=button("");fit=button("适应全图");back=button("返回点云");
        bar.addView(frontier,slot());bar.addView(fit,slot());
        showFrontiers=host.getPreferences(0).getBoolean("showFrontiers",true);
        setFrontiers();
        frontier.setOnClickListener(v -> {showFrontiers=!showFrontiers;
            host.getPreferences(0).edit().putBoolean("showFrontiers",showFrontiers).apply();setFrontiers();});
        fit.setOnClickListener(v -> grid.fit());back.setOnClickListener(v -> expand(false));
        bar.addView(new View(host),new LinearLayout.LayoutParams(0,1,1));
        history=button("录包");replay=button("回放");action=button("开始实扫");
        for(TextView b:new TextView[]{history,replay,action,back})bar.addView(b,slot());
        back.setContentDescription("收起小地图");
        frontier.setVisibility(GONE);fit.setVisibility(GONE);back.setVisibility(GONE);
        select(MapView.Camera.FOLLOW);
        viewport.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) -> {
            int width=Math.max(d(100),Math.min(d(173),(r-l)/5));
            int height=Math.max(d(56),Math.min(d(110),(b-t)/3));
            if(mini.width!=width||mini.height!=height){
                mini=miniLayout(width,height);if(!expanded)gridPanel.setLayoutParams(mini);
            }
            alert.setMaxWidth(Math.max(d(150),(r-l)-d(28)));
        });
    }

    private int d(float dp){return Math.round(dp*getResources().getDisplayMetrics().density);}
    private GradientDrawable surface(int color,int border,int radius){
        GradientDrawable g=new GradientDrawable();g.setColor(color);g.setCornerRadius(d(radius));
        if(border!=0)g.setStroke(d(1),border);return g;
    }
    private LinearLayout row(){LinearLayout r=new LinearLayout(host);r.setGravity(Gravity.CENTER_VERTICAL);return r;}
    private TextView label(String s,int size,int color){
        TextView v=new TextView(host);v.setText(s);v.setTextSize(size);v.setTextColor(color);v.setTypeface(face);
        v.setGravity(Gravity.CENTER);v.setIncludeFontPadding(false);return v;
    }
    private TextView button(String name){
        TextView b=label(name,14,MUTED);b.setSingleLine();b.setPadding(d(9),0,d(9),0);
        b.setMinWidth(d(43));return b;
    }
    private LinearLayout.LayoutParams slot(){return new LinearLayout.LayoutParams(-2,d(42));}
    private LayoutParams miniLayout(int w,int h){
        LayoutParams p=new LayoutParams(w,h,Gravity.TOP|Gravity.RIGHT);p.setMargins(0,d(8),d(10),0);return p;
    }
    private void select(MapView.Camera active){
        if(lastCamera==active)return;lastCamera=active;
        MapView.Camera[] targets={MapView.Camera.FOLLOW,MapView.Camera.OVERVIEW,MapView.Camera.PLAN};
        for(int i=0;i<3;i++){boolean on=targets[i]==active;modes[i].setSelected(on);
            modes[i].setBackground(on?surface(0xff384b53,0xff637b84,6):null);
            modes[i].setTextColor(on?WHITE:MUTED);}
    }
    private void setFrontiers(){
        grid.setShowFrontiers(showFrontiers);frontier.setText(showFrontiers?"补扫提示 开":"补扫提示 关");
        frontier.setTextColor(showFrontiers?0xffffa2c6:MUTED);
    }
    boolean isExpanded(){return expanded;}
    void expand(boolean value){
        if(expanded==value||value&&!hasGrid)return;
        expanded=value;grid.setExpanded(value);grid.fit();gridPanel.setClickable(!value);
        gridPanel.setContentDescription(value?null:"放大二维小地图");
        gridPanel.setLayoutParams(value?new LayoutParams(-1,-1):mini);gridName.setVisibility(value?GONE:VISIBLE);
        frontier.setVisibility(value?VISIBLE:GONE);fit.setVisibility(value?VISIBLE:GONE);back.setVisibility(value?VISIBLE:GONE);
        setControlVisibility();
    }
    private void setControlVisibility(){
        boolean busy="starting".equals(phase)||"recording".equals(phase)||"saving".equals(phase);
        boolean camera=!expanded&&!"starting".equals(phase);
        cameras.setVisibility(camera?VISIBLE:GONE);roof.setVisibility(camera?VISIBLE:GONE);
        history.setVisibility(!busy&&!expanded?VISIBLE:GONE);replay.setVisibility(!busy&&!expanded?VISIBLE:GONE);
        action.setVisibility(expanded?GONE:VISIBLE);
    }
    void showGrid(GridPreview.Frame frame){
        grid.setFrame(frame);hasGrid=true;gridPanel.setVisibility(VISIBLE);
    }
    void clearGrid(){
        if(expanded)expand(false);
        hasGrid=false;grid.fit();grid.setFrame(null);gridPanel.setVisibility(GONE);
    }
    void gridStatus(String text){gridStatus=text;}

    void capture(String stage,JSONObject sample,String message){
        boolean changed=!phase.equals(stage);
        if ("starting".equals(phase) && "recording".equals(stage) && sample != null
                && "live".equals(sample.optString("source"))) movementPending = true;
        if (!"recording".equals(stage)) {movementPending = false; moveCueUntil = 0;}
        phase=stage;
        info=sample==null?new JSONObject():sample;transfer=message;
        elapsed=info.optInt("elapsed");duration=info.optInt("replay_duration_s");
        receivedAt=SystemClock.elapsedRealtime();
        warning="offline".equals(stage)||"failed".equals(stage);
        boolean busy="recording".equals(stage)||"starting".equals(stage);
        if(changed || shownIndicator == 0 || actionEnabled != action.isEnabled()) {
            actionEnabled = action.isEnabled();
            action.setBackground(surface(busy?0xff3c302e:0xffdceae2,busy?0xff855f50:0,7));
        action.setTextColor(!action.isEnabled()?0xff899c99:busy?0xfff7c5b1:0xff203633);
        }
        if(changed)setControlVisibility();
    }
    private static String time(int s){return String.format(Locale.ROOT,"%02d:%02d",s/60,s%60);}
    private static String signal(String key){return "lidar".equals(key)?"雷达":"imu".equals(key)?"IMU":"位姿";}
    private static String health(String value){return "live".equals(value)?"正常":"stale".equals(value)?"中断":"等待数据";}

    void render(String link,String saved,String requested,boolean syncFailed,int points,int poses,long lastPose){
        select(map.camera());
        long now=SystemClock.elapsedRealtime();
        boolean live="live".equals(info.optString("source")),run="recording".equals(phase);
        boolean starting="starting".equals(phase),saving="saving".equals(phase),ready="ready".equals(phase);
        boolean synced=!saved.isEmpty()&&saved.equals(requested);
        String title="准备建图",hint="",headline="",sub="";
        if("offline".equals(phase)){title="等待连接";hint="连接树莓派热点 T100-Pi5-Test";}
        else if("failed".equals(phase)){title="采集未完成";hint=info.optString("detail","请查看采集详情");}
        else if(starting){
            title=live?"正在初始化":"准备回放";
            int remain=info.optInt("still_seconds",-1);
            headline=remain>0?String.valueOf(remain):live?"拿稳设备":"准备回放";
            sub=remain>0?"保持静止":live?(remain==0?"等待首个位姿":"正在连接雷达"):"正在读取录包";
        }else if(run){
            title=live?"扫描中":"录包回放";
            if (live && movementPending && poses > 0) {
                movementPending = false;
                moveCueUntil = now + 2500;
            }
            if(poses==0)hint="等待首个位姿";
            else if(now<moveCueUntil)hint="可以移动";
        }else if(saving){title=live?"正在保存":"正在结束回放";hint=info.optString("detail",title);}
        else if(ready){title=synced?"已保存地图":syncFailed?"成图待同步":!requested.isEmpty()?"载入已保存地图":"录包已保存";}
        else if("idle".equals(phase)&&poses==0){headline="准备建图";sub="树莓派已连接";}
        StringBuilder streams=new StringBuilder(),stale=new StringBuilder();
        JSONObject signals=info.optJSONObject("signals");
        if(signals!=null)for(String key:new String[]{"lidar","imu","odom"}){
            String value=signals.optString(key);
            if(streams.length()>0)streams.append("　");
            streams.append(signal(key)).append(' ').append(health(value));
            if("stale".equals(value)){if(stale.length()>0)stale.append("、");stale.append(signal(key));}
        }
        if(run&&stale.length()>0)hint=stale+"数据中断";
        boolean trouble=warning||run&&stale.length()>0;
        if(run&&!trouble&&!"已连接".equals(link))hint="点云预览等待重连";
        else if(run&&!trouble&&poses>0&&lastPose>0&&now-lastPose>3000)hint="等待新的预览位姿";
        if(run&&hint.isEmpty()&&map.revisiting())hint="回到走过的区域，可检查墙面重影";
        if(!transfer.isEmpty()&&!run&&!starting&&!saving)
            hint=transfer.startsWith("手机已保存 ")?"录包已存到手机":transfer;
        if(expanded){title="二维通行图";hint="";headline="";}
        String elapsedText="";
        if(run&&!expanded){
            int sec=elapsed+(int)Math.min(2,(now-receivedAt)/1000);
            elapsedText=duration>0? time(Math.min(duration,sec))+" / "+time(duration):time(sec);
        }
        newPointsKey.setVisibility(run && !expanded && points>0 ? VISIBLE : GONE);
        badge.setText(title);clock.setText(elapsedText);clock.setVisibility(elapsedText.isEmpty()?GONE:VISIBLE);
        int indicator=trouble?AMBER:run||synced?MINT:MUTED;
        if(indicator!=shownIndicator){statusDot.setBackground(surface(indicator,0,8));shownIndicator=indicator;}
        String detail=info.optString("detail","");
        JSONArray interruptions=info.optJSONArray("interrupted_signals");
        String previous="";
        if(interruptions!=null&&interruptions.length()>0){
            StringBuilder s=new StringBuilder();for(int i=0;i<interruptions.length();i++){if(i>0)s.append("、");s.append(signal(interruptions.optString(i)));}
            previous="\n本次曾中断　"+s;
        }
        details=title+(elapsedText.isEmpty()?"":"　"+elapsedText)+(detail.isEmpty()?"":"\n"+detail)
                +(streams.length()==0?"":"\n"+streams)+previous
                +String.format(Locale.CHINA,"\n%,d 点　%,d 个位姿",points,poses)
                +"\n点云预览　"+link+(info.optString("id").isEmpty()?"":"\n录包　"+info.optString("id"))
                +(hasGrid?"\n"+gridStatus:"")+(transfer.isEmpty()?"":"\n"+transfer)
                +"\n\n白线　最近轨迹　　青绿箭头　行进方向\n琥珀色　刚加入预览的点　　◇　起点";
        if(headline.isEmpty()){center.setVisibility(GONE);}else{
            big.setText(headline);big.setTextSize(starting&&info.optInt("still_seconds",-1)>0?50:27);
            prompt.setText(sub);center.setVisibility(VISIBLE);
        }
        if(hint.isEmpty()||!headline.isEmpty())alert.setVisibility(GONE);
        else{alert.setText(hint);alert.setTextColor(trouble?0xffffc7a3:WHITE);
            alert.setBackground(surface(PANEL,trouble?0xff886449:EDGE,6));alert.setVisibility(VISIBLE);}
        scale.setVisibility(!expanded&&poses>0&&alert.getVisibility()!=VISIBLE?VISIBLE:GONE);
        if(scale.getVisibility()==VISIBLE&&now-lastTick>220){scale.invalidate();lastTick=now;}
    }

    private final class SceneScale extends View{
        private final Paint ink=new Paint(Paint.ANTI_ALIAS_FLAG);
        SceneScale(){super(host);ink.setTypeface(face);ink.setTextSize(d(10));ink.setStrokeWidth(d(1));}
        @Override protected void onDraw(Canvas c){
            float mpp=map.metresPerPixel();if(!(mpp>0)||!Float.isFinite(mpp))return;
            double target=mpp*d(60),base=Math.pow(10,Math.floor(Math.log10(target)));
            double u=target/base,metres=(u>=5?5:u>=2?2:1)*base;
            float end=d(1)+(float)(metres/mpp),y=getHeight()-d(3);ink.setColor(0xffc0d1d8);
            c.drawLine(d(1),y,end,y,ink);c.drawLine(d(1),y,d(1),y-d(4),ink);c.drawLine(end,y,end,y-d(4),ink);
            String label=metres>=1?Math.round(metres)+" m":Math.round(metres*100)+" cm";
            c.drawText(label,d(2),y-d(7),ink);
        }
    }
}
