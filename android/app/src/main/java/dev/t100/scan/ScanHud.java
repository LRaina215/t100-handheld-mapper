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
    private static final int BG = 0xff09151f, PANEL = 0xf010242f, EDGE = 0xff304953;
    private static final int WHITE = 0xffeaf2f2, MUTED = 0xffadc1c6, MINT = 0xff69ecc2, AMBER = 0xffff965f;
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
    private final TextView[] modes = new TextView[4];
    private final String[] colorNames = {"高度","远近","素色","反射强度"};
    private final float[] arrowWidths = {1.45f,2.35f,3.05f};
    private final TextView[] arrowOptions = new TextView[3];
    private final TextView[] densities = new TextView[2];
    private final TextView gridClock, sourceNote;
    private final LinearLayout gridLegend;
    private boolean dense, hasIntensity;
    private int arrowSize, sourceSpacing;
    private String gridScale = "";
    private final int[][] colors = {{0xff315c8f,0xff30a6eb,0xff42e8c2,0xffffdb7d},
            {0xff305e82,0xff68adae,0xffa8ffef},{0xff47647a,0xffa6ccd9},{0xff40548a,0xffa380e6,0xffffc273}};
    private final TextView palette, gridHint, keyTitle, low, high, fresh;
    private final TextView[] options = new TextView[colorNames.length];
    private final LinearLayout toolBar, library, legend, picker;
    private final View swatchBar, dismiss;
    private boolean showFresh;
    private int colorIndex;
    private final boolean compact;
    private MapView.Camera lastCamera;
    private boolean expanded, hasGrid, showFrontiers, hideRoof = true;
    private LayoutParams mini;
    private JSONObject info = new JSONObject();
    private String phase = "offline", transfer = "", gridStatus = "", details = "";
    private long receivedAt, lastTick, moveCueUntil;
    private boolean movementPending, actionEnabled;
    private int shownIndicator;
    private int elapsed, duration;
    private boolean warning=true;

    ScanHud(ScanActivity host, MapView map, GridPreview grid) {
        super(host);
        this.host = host;
        this.map = map;
        this.grid = grid;
        compact = getResources().getConfiguration().screenWidthDp < 730;
        this.face = Typeface.createFromAsset(host.getAssets(), "hud.otf");
        setBackgroundColor(BG);
        viewport = new FrameLayout(host);
        LayoutParams window = new LayoutParams(-1, -1);

        addView(viewport, window);
        viewport.addView(map, new LayoutParams(-1, -1));

        gridPanel = new LinearLayout(host);
        gridPanel.setOrientation(LinearLayout.VERTICAL);
        gridPanel.setBackground(surface(0xf211242e, EDGE, 10));
        gridPanel.setClipToOutline(true);
        gridPanel.setPadding(d(1), d(1), d(1), d(1));
        gridName = label("二维通行图　↗", 12, WHITE);
        gridName.setGravity(Gravity.CENTER_VERTICAL);
        gridName.setPadding(d(8), 0, 0, 0);
        gridPanel.addView(gridName, new LinearLayout.LayoutParams(-1,d(23)));
        gridPanel.addView(grid, new LinearLayout.LayoutParams(-1,0,1));
        gridHint = label("",10,0xffff9dc6);
        gridPanel.addView(gridHint,new LinearLayout.LayoutParams(-1,d(18)));
        mini = miniLayout(d(145),d(100));
        viewport.addView(gridPanel,mini);
        gridPanel.setVisibility(GONE);
        gridPanel.setOnClickListener(v -> expand(true));
        gridPanel.setContentDescription("放大二维小地图");

        statusRow = row();
        statusRow.setPadding(d(9),0,d(10),0);
        statusRow.setBackground(surface(PANEL,EDGE,22));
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

        library = row();
        library.setBackground(surface(PANEL,EDGE,18));
        history=button("录包");replay=button("回放");
        library.addView(history,slot());library.addView(replay,slot());
        LayoutParams libraryPos = new LayoutParams(-2,d(39),Gravity.TOP|Gravity.CENTER_HORIZONTAL);
        libraryPos.topMargin=d(9);viewport.addView(library,libraryPos);

        newPointsKey = row();
        newPointsKey.setPadding(d(7), 0, d(8), 0);
        newPointsKey.setBackground(surface(PANEL, 0, 4));
        View swatch = new View(host);
        swatch.setBackgroundColor(AMBER);
        newPointsKey.addView(swatch, new LinearLayout.LayoutParams(d(6), d(6)));
        TextView keyLabel = label("新增观测", 11, MUTED);
        keyLabel.setPadding(d(5), 0, 0, 0);
        newPointsKey.addView(keyLabel);
        LayoutParams keyPosition = new LayoutParams(-2, d(22), Gravity.TOP|Gravity.LEFT);
        keyPosition.setMargins(d(12), d(51), 0, 0);
        viewport.addView(newPointsKey, keyPosition);
        newPointsKey.setVisibility(GONE);

        scale = new SceneScale();
        LayoutParams ruler = new LayoutParams(d(90),d(30),Gravity.BOTTOM|Gravity.LEFT);
        ruler.setMargins(d(16),0,0,d(61)); viewport.addView(scale,ruler);
        legend = new LinearLayout(host);
        legend.setOrientation(LinearLayout.VERTICAL);
        legend.setBackground(surface(0xb509151f,0,8));
        legend.setPadding(d(5),0,d(5),0);
        keyTitle=label("",11,WHITE); keyTitle.setGravity(Gravity.LEFT|Gravity.CENTER_VERTICAL);
        legend.addView(keyTitle,new LinearLayout.LayoutParams(-1,d(20)));
        swatchBar=new View(host);
        legend.addView(swatchBar,new LinearLayout.LayoutParams(-1,d(4)));
        low=label("",10,MUTED);high=label("",10,MUTED);
        LinearLayout range=row();
        range.addView(low);range.addView(new View(host),new LinearLayout.LayoutParams(0,1,1));range.addView(high);
        legend.addView(range,new LinearLayout.LayoutParams(-1,d(18)));
        LayoutParams legendPos=new LayoutParams(d(compact?80:102),d(44),Gravity.LEFT|Gravity.BOTTOM);
        legendPos.setMargins(d(11),0,0,d(12));viewport.addView(legend,legendPos);

        gridLegend = row();
        gridLegend.setBackground(surface(PANEL,0,7));
        gridLegend.setPadding(d(8),0,d(4),0);
        String[] cellNames = {"占据","空闲","未知"};
        int[] cellColors = {GridPreview.OBSTACLE,GridPreview.FREE,GridPreview.DARK};
        for (int i=0; i<cellNames.length; i++) {
            View chip = new View(host);
            chip.setBackground(surface(cellColors[i],0x7780a7b5,2));
            gridLegend.addView(chip, new LinearLayout.LayoutParams(d(10),d(10)));
            TextView name = label(cellNames[i],11,WHITE);
            name.setPadding(d(4),0,d(7),0);
            gridLegend.addView(name);
        }
        LayoutParams gridKey = new LayoutParams(-2,d(29),Gravity.LEFT|Gravity.BOTTOM);
        gridKey.setMargins(d(12),0,0,d(14)); viewport.addView(gridLegend,gridKey);
        gridClock = label("",12,WHITE);
        gridClock.setPadding(d(9),0,d(9),0);
        gridClock.setBackground(surface(PANEL,0,7));
        LayoutParams gridTime = new LayoutParams(-2,d(32),Gravity.TOP|Gravity.RIGHT);
        gridTime.setMargins(0,d(10),d(10),0); viewport.addView(gridClock,gridTime);
        gridLegend.setVisibility(GONE); gridClock.setVisibility(GONE);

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
        notice.setMargins(d(12),0,d(10),d(68));viewport.addView(alert,notice);

        toolBar = row();
        toolBar.setBackground(surface(PANEL,EDGE,13));
        toolBar.setPadding(d(4),0,d(4),0);
        LayoutParams dock=new LayoutParams(-2,d(46),Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL);
        dock.bottomMargin=d(11);viewport.addView(toolBar,dock);
        cameras=row();toolBar.addView(cameras);
        String[] names={"第三人称","跟随","全图","俯视"};
        MapView.Camera[] targets=MapView.Camera.values();
        for(int i=0;i<names.length;i++){
            TextView b=button(names[i]);modes[i]=b;MapView.Camera target=targets[i];
            cameras.addView(b,slot());
            b.setOnClickListener(v -> {
                if(target==MapView.Camera.CHASE)map.chasePose();
                else if(target==MapView.Camera.FOLLOW)map.followPose();
                else if(target==MapView.Camera.PLAN)map.planView();
                else map.overview(false);
                select(target);
            });
        }
        modes[2].setContentDescription("全图，长按显示全部回波");
        modes[2].setOnLongClickListener(v -> {map.overview(true);select(MapView.Camera.OVERVIEW);return true;});
        View line=new View(host);line.setBackgroundColor(EDGE);
        cameras.addView(line,new LinearLayout.LayoutParams(d(1),d(18)));
        palette=button("");icon(palette,HudGlyph.COLOR,WHITE);cameras.addView(palette,slot());
        roof=button("");cameras.addView(roof,slot());
        roof.setOnClickListener(v -> {hideRoof=!hideRoof;map.setHideRoof(hideRoof);setRoof();});
        setRoof();
        frontier=button("");fit=button("适应全图");back=button("返回点云");
        toolBar.addView(frontier,slot());toolBar.addView(fit,slot());toolBar.addView(back,slot());
        showFrontiers=host.getPreferences(0).getBoolean("showFrontiers",true);
        setFrontiers();
        frontier.setOnClickListener(v -> {showFrontiers=!showFrontiers;
            host.getPreferences(0).edit().putBoolean("showFrontiers",showFrontiers).apply();setFrontiers();});
        fit.setOnClickListener(v -> grid.fit());back.setOnClickListener(v -> expand(false));
        action=button("开始实扫");
        action.setPadding(d(12),0,d(12),0);
        LayoutParams actionPos=new LayoutParams(-2,d(46),Gravity.BOTTOM|Gravity.RIGHT);
        actionPos.setMargins(0,0,d(11),d(11));viewport.addView(action,actionPos);
        back.setContentDescription("收起小地图");
        frontier.setVisibility(GONE);fit.setVisibility(GONE);back.setVisibility(GONE);
        select(MapView.Camera.CHASE);

        dismiss = new View(host);dismiss.setVisibility(GONE);
        viewport.addView(dismiss,new LayoutParams(-1,-1));
        picker = new LinearLayout(host);picker.setOrientation(LinearLayout.VERTICAL);
        picker.setBackground(surface(PANEL,EDGE,13));picker.setPadding(d(8),d(6),d(8),d(6));
        LinearLayout shades = row();
        for(int k:new int[]{0,1,3,2}){
            TextView choice=options[k]=button(colorNames[k]);
            choice.setOnClickListener(v->{colorIndex=k;applyColors();closePicker();});
            GradientDrawable sample = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,colors[k]);
            sample.setCornerRadius(d(2));
            sample.setBounds(0,0,d(16),d(7));
            choice.setCompoundDrawables(sample,null,null,null);choice.setCompoundDrawablePadding(d(4));
            shades.addView(choice,slot());
        }
        picker.addView(shades);
        fresh=button("");fresh.setOnClickListener(v->{showFresh=!showFresh;applyColors();});
        LinearLayout distances = row();
        distances.addView(label("预览间距",12,MUTED),new LinearLayout.LayoutParams(d(70),d(38)));
        for(int i=0; i<2; i++) {
            final int option=i;
            TextView spacing=densities[i]=button(i==0?"5 cm":"10 cm");
            distances.addView(spacing,new LinearLayout.LayoutParams(0,d(34),1));
            spacing.setOnClickListener(v -> {dense=option==0;applyColors();});
        }
        picker.addView(distances,new LinearLayout.LayoutParams(-1,d(43)));
        LinearLayout sizes = row();
        sizes.addView(label("箭头大小",12,MUTED),new LinearLayout.LayoutParams(d(70),d(38)));
        for(int i=0; i<3; i++){
            final int option=i;
            TextView size=arrowOptions[i]=button(new String[]{"小","中","大"}[i]);
            sizes.addView(size,new LinearLayout.LayoutParams(0,d(34),1));
            size.setOnClickListener(v -> {arrowSize=option;applyColors();});
        }
        picker.addView(sizes,new LinearLayout.LayoutParams(-1,d(43)));
        LinearLayout footer=row();
        footer.addView(fresh,new LinearLayout.LayoutParams(0,d(39),1));
        TextView reset=button("复位视角");
        reset.setOnClickListener(v -> {map.resetView();closePicker();});
        footer.addView(reset,new LinearLayout.LayoutParams(0,d(39),1));picker.addView(footer,new LinearLayout.LayoutParams(-1,d(39)));
        sourceNote=label("",11,MUTED); picker.addView(sourceNote);
        LayoutParams popup=new LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL);
        popup.bottomMargin=d(64);popup.leftMargin=d(compact?20:55);
        viewport.addView(picker,popup);closePicker();
        dismiss.setOnClickListener(v->closePicker());
        palette.setOnClickListener(v->{picker.setVisibility(VISIBLE);dismiss.setVisibility(VISIBLE);});
        showFresh=host.getPreferences(0).getBoolean("highlightNew",true);
        colorIndex=host.getPreferences(0).getInt("palette",0);
        dense=host.getPreferences(0).getBoolean("dense",true);
        arrowSize=host.getPreferences(0).getInt("arrowSize",1);
        applyColors();
        viewport.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) -> {
            int width=Math.max(d(100),Math.min(d(173),(r-l)/5));
            int height=Math.max(d(86),Math.min(d(138),(b-t)*37/100));
            if(mini.width!=width||mini.height!=height){
                mini=miniLayout(width,height);if(!expanded)gridPanel.setLayoutParams(mini);
            }
            alert.setMaxWidth(Math.max(d(150),(r-l)-d(28)));
        });
    }

    boolean closePicker(){
        boolean shown=picker.getVisibility()==VISIBLE;
        picker.setVisibility(GONE);dismiss.setVisibility(GONE);
        return shown;
    }
    private void icon(TextView b,int shape,int color){
        b.setCompoundDrawables(new HudGlyph(shape,color,d(compact?14:16)),null,null,null);
        b.setCompoundDrawablePadding(d(4));
    }
    private void setRoof(){
        icon(roof,hideRoof?HudGlyph.CUT:HudGlyph.ROOF,hideRoof?MINT:WHITE);
        roof.setContentDescription(hideRoof?"显示顶部":"隐藏顶部");
        roof.setSelected(hideRoof);
    }
    private void applyColors(){
        host.getPreferences(0).edit().putBoolean("highlightNew",showFresh).putInt("palette",colorIndex)
                .putInt("arrowSize",arrowSize).putBoolean("dense",dense).apply();
        map.setColors(colorIndex,showFresh,dense,arrowWidths[arrowSize]);
        updateLabels();
    }
    private void highlight(TextView b, boolean active){
        b.setTextColor(active?BG:WHITE);
        b.setBackground(active?surface(MINT,0,8):null);
    }
    private void updateLabels(){
        hasIntensity=map.hasIntensity();
        sourceSpacing=map.sourceSpacing();
        boolean unavailable=colorIndex==3 && !hasIntensity;
        int index=unavailable?0:colorIndex;
        palette.setText(colorNames[index]);
        palette.setContentDescription("点云着色，当前"+colorNames[index]);
        for(int i=0;i<options.length;i++) highlight(options[i],i==index);
        options[3].setEnabled(hasIntensity);
        options[3].setAlpha(hasIntensity?1:.5f);
        for(int i=0;i<arrowOptions.length;i++) highlight(arrowOptions[i],i==arrowSize);
        for(int i=0;i<densities.length;i++) {
            boolean possible=sourceSpacing<=(i==0?5:10);
            densities[i].setEnabled(possible);
            densities[i].setAlpha(possible?1:.5f);
            highlight(densities[i],possible && (i==0)==(dense && sourceSpacing<=5));
        }
        String note=hasIntensity?"":"当前点云未提供强度";
        if(sourceSpacing>5) note+=(note.isEmpty()?"":"　")+"源预览 "+sourceSpacing+" cm";
        sourceNote.setVisibility(note.isEmpty()?GONE:VISIBLE);sourceNote.setText(note);
        fresh.setText("新增高亮　"+(showFresh?"开":"关"));
        fresh.setTextColor(showFresh?AMBER:MUTED);
        keyTitle.setText(colorNames[index]);
        low.setText(new String[]{"地面","远","暗","弱"}[index]);
        high.setText(new String[]{"2.5 m","近","亮","强"}[index]);
        GradientDrawable shade=new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,colors[index]);
        shade.setCornerRadius(d(2));swatchBar.setBackground(shade);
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
        TextView b=label(name,compact?12:13,WHITE);b.setSingleLine();b.setPadding(d(compact?6:9),0,d(compact?6:9),0);
        b.setMinWidth(d(43));return b;
    }
    private LinearLayout.LayoutParams slot(){return new LinearLayout.LayoutParams(-2,d(38));}
    private LayoutParams miniLayout(int w,int h){
        LayoutParams p=new LayoutParams(w,h,Gravity.TOP|Gravity.RIGHT);p.setMargins(0,d(8),d(10),0);return p;
    }
    private void select(MapView.Camera active){
        if(lastCamera==active)return;lastCamera=active;
        for(int i=0;i<modes.length;i++){
            boolean on=i==active.ordinal();modes[i].setSelected(on);
            modes[i].setBackground(on?surface(MINT,0,8):null);
            modes[i].setTextColor(on?BG:WHITE);
            if(!compact)icon(modes[i],i,on?BG:WHITE);
        }
    }
    private void setFrontiers(){
        gridHint.setText(showFrontiers?grid.frontierHint():"补扫提示关");
        grid.setShowFrontiers(showFrontiers);frontier.setText(showFrontiers?"补扫提示 开":"补扫提示 关");
        frontier.setTextColor(showFrontiers?0xffffa2c6:MUTED);
    }
    boolean isExpanded(){return expanded;}
    void expand(boolean value){
        if(expanded==value||value&&!hasGrid)return;
        expanded=value;grid.setExpanded(value);grid.fit();gridPanel.setClickable(!value);
        gridPanel.setContentDescription(value?null:"放大二维小地图");
        gridPanel.setLayoutParams(value?new LayoutParams(-1,-1):mini);gridName.setVisibility(value?GONE:VISIBLE);gridHint.setVisibility(value?GONE:VISIBLE);
        frontier.setVisibility(value?VISIBLE:GONE);fit.setVisibility(value?VISIBLE:GONE);back.setVisibility(value?VISIBLE:GONE);
        gridLegend.setVisibility(value?VISIBLE:GONE);gridClock.setVisibility(value?VISIBLE:GONE);
        setControlVisibility();
    }
    private void setControlVisibility(){
        boolean busy="starting".equals(phase)||"recording".equals(phase)||"saving".equals(phase);
        boolean camera=!expanded&&!"starting".equals(phase);
        cameras.setVisibility(camera?VISIBLE:GONE);toolBar.setVisibility(camera||expanded?VISIBLE:GONE);
        if(!camera)closePicker();
        library.setVisibility(!busy&&!expanded?VISIBLE:GONE);
        if(!camera)legend.setVisibility(GONE);
        history.setVisibility(!busy&&!expanded?VISIBLE:GONE);replay.setVisibility(!busy&&!expanded?VISIBLE:GONE);
        action.setVisibility(expanded&&!busy?GONE:VISIBLE);
    }
    void showGrid(GridPreview.Frame frame){
        gridScale=frame.geometry==null?"":Math.round(frame.geometry.resolution*100)+" cm / 格";
        grid.setFrame(frame);hasGrid=true;gridPanel.setVisibility(VISIBLE);
        gridName.setText(frame.geometry==null?"二维通行图　↗":"二维通行图　"+Math.round(frame.geometry.resolution*100)+" cm　↗");
        setFrontiers();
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
        String oldId=info.optString("id");
        info=sample==null?new JSONObject():sample;transfer=message;
        duration=info.optInt("replay_duration_s");
        elapsed=info.optInt("elapsed",oldId.equals(info.optString("id"))?elapsed:0);
        if("ready".equals(stage) && elapsed==0 && duration>0) elapsed=duration;
        receivedAt=SystemClock.elapsedRealtime();
        warning="offline".equals(stage)||"failed".equals(stage);
        boolean busy="recording".equals(stage)||"starting".equals(stage);
        if(changed || action.getBackground()==null || actionEnabled != action.isEnabled()) {
            actionEnabled = action.isEnabled();
            action.setBackground(surface(busy?0xffdb5148:MINT,0,11));
            action.setTextColor(busy?0xffffffff:BG);
            action.setAlpha(actionEnabled?1f:.6f);
            if(busy)icon(action,HudGlyph.STOP,0xffffffff);
            else action.setCompoundDrawables(null,null,null,null);
        }
        if(changed)setControlVisibility();
    }
    private static String time(int s){return String.format(Locale.ROOT,"%02d:%02d",s/60,s%60);}
    private static String signal(String key){return "lidar".equals(key)?"雷达":"imu".equals(key)?"IMU":"位姿";}
    private static String health(String value){return "live".equals(value)?"正常":"stale".equals(value)?"中断":"等待数据";}

    void render(String link,String saved,String requested,boolean syncFailed,int points,int poses,long lastPose){
        select(map.camera());
        if (sourceSpacing!=map.sourceSpacing() || hasIntensity!=map.hasIntensity()) updateLabels();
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
        }else if(saving){title=live||info.optString("source").startsWith("external-")?"正在保存":"正在结束回放";hint=info.optString("detail",title);}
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
        if(expanded) {
            if (showFrontiers) elapsedText=grid.frontierHint();
            int sec=elapsed+(run?(int)Math.min(2,(now-receivedAt)/1000):0);
            gridClock.setText((sec>0 || run?time(sec)+"　":"")+gridScale);
        }
        if(run&&!expanded){
            int sec=elapsed+(int)Math.min(2,(now-receivedAt)/1000);
            elapsedText=duration>0? time(Math.min(duration,sec))+" / "+time(duration):time(sec);
        }
        legend.setVisibility(!expanded && !starting && points>0 && getWidth()>=d(560) ? VISIBLE:GONE);
        if(hasGrid&&!grid.hasFrame())gridHint.setText("等待新帧");
        newPointsKey.setVisibility(showFresh && run && !expanded && points>0 ? VISIBLE : GONE);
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
                +"\n\n白线　最近轨迹　　黄绿箭头　行进方向\n橙色　刚加入预览的点　　◇　起点";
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
