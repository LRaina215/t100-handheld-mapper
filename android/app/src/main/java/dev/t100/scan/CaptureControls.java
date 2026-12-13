package dev.t100.scan;

import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.widget.ArrayAdapter;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

final class CaptureControls {
    private static final String API = "http://10.42.75.1:31882";
    private static final String AUTO_EXPORT = "auto_export";
    private static final String DOWNLOAD_FOLDER = Environment.DIRECTORY_DOWNLOADS + "/T100/";
    private final ScanActivity context;
    private final TextView action, replay;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService commands = Executors.newSingleThreadExecutor();
    private final ExecutorService transfers = Executors.newSingleThreadExecutor();
    private final ExecutorService views = Executors.newSingleThreadExecutor();
    private final SharedPreferences saved, requested;
    private String state = "offline", source = "", sessionId = "";
    private String transfer = "", transferId = "";
    private long retryAfter, nextHistoryPoll, viewRetryAfter;
    private boolean loadingView, loadingReplays, loadingHistory, choosingRecordings;
    private boolean visible, busy, downloading, commandPending;
    private final Runnable refresh = this::poll;
    private final Runnable gridRefresh = this::refreshGrid;
    private String gridTarget = "";
    private long nextGridRead;
    private boolean gridLoading;
    private String finalGridStatus;

    CaptureControls(ScanActivity context, TextView action, TextView replay, TextView history) {
        this.context = context;
        this.action = action;
        this.replay = replay;
        saved = context.getSharedPreferences("scan_downloads", Context.MODE_PRIVATE);
        requested = context.getSharedPreferences("scan_export_requests", Context.MODE_PRIVATE);
        action.setOnClickListener(v -> {
            if (active()) {
                command("/stop", "{}");
            } else if (canStart()) {
                command("/start", "{\"source\":\"live\"}");
            }
        });
        replay.setOnClickListener(v -> {
            if (canStart()) showReplays();
        });
        history.setOnClickListener(v -> showHistory());
        updateButtons();
    }

    private void showReplays() {
        if (loadingReplays) return;
        loadingReplays = true;
        commands.execute(() -> {
            try {
                JSONArray items = json("/replays", null).getJSONArray("replays");
                String[] titles = new String[items.length()];
                String[] sources = new String[items.length()];
                for (int i = 0; i < titles.length; i++) {
                    JSONObject replay = items.getJSONObject(i);
                    titles[i] = replay.getString("title") + "（" + replay.getInt("seconds") + " 秒）";
                    sources[i] = replay.getString("source");
                }
                main.post(() -> {
                    if (!visible || !canStart()) return;
                    AlertDialog.Builder menu = new AlertDialog.Builder(context).setTitle("选择回放录包");
                    menu.setNegativeButton("取消", null);
                    if (titles.length == 0) menu.setMessage("Pi 上没有可用的回放录包");
                    else menu.setItems(titles, (dialog, which) ->
                            command("/start", "{\"source\":" + JSONObject.quote(sources[which]) + "}"));
                    menu.show();
                });
            } catch (Exception e) {
                main.post(() -> {
                    if (visible) new AlertDialog.Builder(context).setMessage(displayError(e))
                            .setPositiveButton("知道了", null).show();
                });
            } finally {
                main.post(() -> loadingReplays = false);
            }
        });
    }

    private static String replayTitle(JSONObject recording) {
        return recording.optString("replay_title",
                "demo".equals(recording.optString("source")) ? "教室演示" : "");
    }

    void resume() { visible = true; poll(); }
    void pause() { visible = false; main.removeCallbacks(refresh); main.removeCallbacks(gridRefresh); }
    void destroy() { commands.shutdown(); transfers.shutdown(); views.shutdown(); }

    private void poll() {
        if (!visible || busy || commands.isShutdown()) return;
        busy = true;
        commands.execute(() -> {
            try {
                JSONObject result = json("/status", null);
                main.post(() -> apply(result));
                long now = System.currentTimeMillis();
                String stage = result.optString("state");
                if ((autoExport() || !requested.getAll().isEmpty()) && now >= nextHistoryPoll
                        && ("ready".equals(stage) || "failed".equals(stage) || "idle".equals(stage))) {
                    nextHistoryPoll = now + 12000;
                    JSONArray scans = json("/recordings", null).getJSONArray("recordings");
                    main.post(() -> resumeExports(scans));
                }
            } catch (Exception e) {
                main.post(() -> setStatus("offline", null));
            } finally {
                main.post(this::pollAgain);
            }
        });
    }

    private void pollAgain() {
        busy = false;
        main.removeCallbacks(refresh);
        if (visible) main.postDelayed(refresh, "starting".equals(state) ? 300 : 1300);
    }

    private void command(String path, String data) {
        if (commandPending || commands.isShutdown()) return;
        commandPending = true;
        updateButtons();
        commands.execute(() -> {
            try {
                JSONObject response = json(path, data);
                main.post(() -> apply(response));
            } catch (Exception e) {
                main.post(() -> new AlertDialog.Builder(context).setMessage(displayError(e))
                        .setPositiveButton("知道了", null).show());
            } finally {
                main.post(() -> {
                    commandPending = false;
                    updateButtons();
                    pollAgain();
                });
            }
        });
    }

    private void setStatus(String value, JSONObject info) {
        state = value;
        updateButtons();
        boolean idle = "idle".equals(state) || "ready".equals(state) || "failed".equals(state);
        boolean showTransfer = idle && !transfer.isEmpty() && (downloading || sessionId.equals(transferId));
        String archive = downloading && !sessionId.equals(transferId) && transferId.length() >= 6
                ? " · " + transferId.substring(transferId.length() - 6) : "";
        context.captureStatus(value, info, showTransfer ? transfer + archive : "");
        refreshGrid();
    }

    private boolean active() {
        return "starting".equals(state) || "recording".equals(state);
    }

    private boolean canStart() {
        return !commandPending && ("idle".equals(state) || "ready".equals(state) || "failed".equals(state));
    }

    private void updateButtons() {
        if (active()) {
            action.setText("live".equals(source) ? "停止建图" : "停止回放");
        } else if ("saving".equals(state)) {
            action.setText(source.startsWith("saved-") ? "结束回放中" : "正在保存");
        } else {
            action.setText("开始实扫");
        }
        action.setEnabled(!commandPending && (active() || canStart()));
        replay.setEnabled(canStart());
        replay.setAlpha(replay.isEnabled() ? 1f : 0.55f);
    }

    private void apply(JSONObject result) {
        if (!visible) return;
        String stage = result.optString("state");
        source = result.optString("source");
        sessionId = result.optString("id");
        if ("starting".equals(stage) || "recording".equals(stage) || "idle".equals(stage)) context.followLiveMap();
        if ("ready".equals(stage)) {
            String id = result.optString("id");
            if (result.optBoolean("map")) syncSavedView(id);
            else context.followLiveMap();
            String local = saved.getString(id, "");
            if (!downloading && !local.isEmpty()) {
                transferId = id;
                transfer = "手机已保存 " + local;
            }
        }
        setStatus(stage, result);
    }

    private void syncSavedView(String id) {
        if (!id.matches("\\d{8}-\\d{6}-[0-9a-f]{6}") || !context.needsSavedMap(id)
                || loadingView || views.isShutdown() || System.currentTimeMillis() < viewRetryAfter) return;
        loadingView = true;
        views.execute(() -> {
            try {
                SavedView view = SavedView.read(connect("/view/"+id));
                main.post(() -> {
                    if (visible) context.showSavedMap(id, view);
                });
            } catch (IOException e) {
                main.post(() -> {
                    context.savedMapFailed(id);
                    viewRetryAfter = System.currentTimeMillis() + 3500;
                });
            } finally {
                main.post(() -> loadingView = false);
            }
        });
    }

    void refreshGrid() {
        main.removeCallbacks(gridRefresh);
        boolean savedReplay = source.startsWith("saved-");
        String id = "live".equals(source) || savedReplay || source.startsWith("external-") ? sessionId : "";
        String target = id.isEmpty() ? "" : source + "/" + id;
        if (!target.equals(gridTarget)) {
            gridTarget = target;
            nextGridRead = 0;
            finalGridStatus = null;
            context.clearGrid();
            context.setGridStatus("正在等待本次扫描的二维栅格");
        }
        if (!visible) return;
        if ("offline".equals(state)) {
            context.setGridStatus("二维栅格 · 等待连接树莓派");
            return;
        }
        if (id.isEmpty()) {
            context.setGridStatus(active() ? "此回放没有二维栅格" : "开始实扫后显示二维栅格");
            return;
        }
        if (finalGridStatus != null) {
            context.setGridStatus(finalGridStatus);
            return;
        }
        boolean finished = "ready".equals(state);
        if (gridLoading || views.isShutdown()) return;
        long delay = nextGridRead - SystemClock.elapsedRealtime();
        if (delay > 0) {
            if (!finished) main.postDelayed(gridRefresh, delay);
            return;
        }
        long nextLive = SystemClock.elapsedRealtime() + 500;
        gridLoading = true;
        views.execute(() -> {
            GridPreview.Frame frame = null;
            String message = null;
            boolean missing = false;
            try {
                HttpURLConnection c = connect("/grid/" + Uri.encode(id) + ".png");
                try {
                    c.setUseCaches(false);
                    int code = c.getResponseCode();
                    if (code == 404) {
                        missing = true;
                        message = finished ? "此录包没有二维栅格" : "等待 Pi 生成二维栅格";
                    } else if (code == 200) {
                        try (InputStream in = c.getInputStream()) {
                            BitmapFactory.Options options = new BitmapFactory.Options();
                            options.inPreferredConfig = Bitmap.Config.RGB_565;
                            Bitmap bitmap = BitmapFactory.decodeStream(in, null, options);
                            if (bitmap == null) throw new IOException("Invalid grid image");
                            GridGeometry geometry = GridGeometry.read(c.getHeaderField("X-T100-Grid-Geometry"),
                                    id, finished, bitmap.getWidth(), bitmap.getHeight());
                            if (geometry != null || finished) frame = GridPreview.prepare(bitmap, geometry);
                            else message = "等待本次扫描的栅格坐标";
                        }
                    } else {
                        throw new IOException("Grid HTTP " + code);
                    }
                } finally { c.disconnect(); }
            } catch (IOException e) {
                message = "二维栅格暂时未更新";
            }
            final GridPreview.Frame image = frame;
            final String info = message;
            final boolean finalMissing = finished && missing;
            main.post(() -> {
                gridLoading = false;
                if (!visible || !gridTarget.equals(target) || "offline".equals(state)) return;
                if (!finished && "ready".equals(state)) {
                    nextGridRead = 0;
                    refreshGrid();
                    return;
                }
                if (image != null) {
                    context.showGrid(image, finished);
                    if (finished) finalGridStatus = "已保存二维栅格";
                } else {
                    if (finalMissing) {
                        context.clearGrid();
                        finalGridStatus = info;
                    }
                    context.setGridStatus(info);
                }
                nextGridRead = finished ? SystemClock.elapsedRealtime() + 10000 : nextLive;
                if (!finished) main.postDelayed(gridRefresh, Math.max(50, nextLive - SystemClock.elapsedRealtime()));
            });
        });
    }

    private boolean autoExport() {
        return saved.getBoolean(AUTO_EXPORT, true);
    }

    private void resumeExports(JSONArray scans) {
        if (!visible || downloading || choosingRecordings || loadingHistory || !canStart()
                || System.currentTimeMillis() < retryAfter) return;
        boolean auto = autoExport();
        JSONObject next = null;
        int best = 3;
        for (int i = scans.length() - 1; i >= 0; i--) {
            JSONObject scan = scans.optJSONObject(i);
            if (scan == null) continue;
            String id = scan.optString("id");
            int priority;
            if (requested.contains(id)) priority = 0;
            else if (!auto) continue;
            else if (saved.contains(ArchiveDownload.PARTIAL + id)) priority = 1;
            else if (!saved.contains(id)) priority = 2;
            else continue;
            if (priority < best) {
                next = scan;
                best = priority;
            }
        }
        if (next != null) exportScans(Collections.singletonList(next), false);
    }

    private void showHistory() {
        if (loadingHistory || choosingRecordings || commands.isShutdown()) return;
        loadingHistory = true;
        commands.execute(() -> {
            try {
                JSONArray records = json("/recordings", null).getJSONArray("recordings");
                List<JSONObject> scans = new ArrayList<>();
                String[] names = new String[records.length()];
                for (int i = 0; i < names.length; i++) {
                    JSONObject scan = records.getJSONObject(i);
                    scans.add(scan);
                    String title = replayTitle(scan);
                    String id = scan.getString("id");
                    names[i] = (title.isEmpty() ? "实扫" : title)
                            + "  ·  " + String.format(Locale.US, "%.1f MiB", scan.optLong("size") / 1048576.0)
                            + "\n" + id;
                    if (!recordedCopy(scan).isEmpty()) names[i] += "  ·  已导出";
                }
                main.post(() -> {
                    if (visible) showHistoryChoices(scans, names);
                });
            } catch (Exception e) {
                main.post(() -> notice(displayError(e)));
            } finally {
                main.post(() -> loadingHistory = false);
            }
        });
    }

    private void showHistoryChoices(List<JSONObject> scans, String[] names) {
        CheckBox auto = new CheckBox(context);
        auto.setText("自动导出录包到手机");
        auto.setChecked(autoExport());
        auto.setOnCheckedChangeListener((button, checked) -> saved.edit().putBoolean(AUTO_EXPORT, checked).apply());
        LinearLayout settings = new LinearLayout(context);
        int padding = (int)(20 * context.getResources().getDisplayMetrics().density);
        settings.setOrientation(LinearLayout.VERTICAL);
        settings.setPadding(padding, 0, padding, 0);
        settings.addView(auto);

        boolean[] selected = new boolean[names.length];
        AlertDialog.Builder builder = new AlertDialog.Builder(context).setTitle("Pi 上的录包")
                .setView(settings).setNegativeButton("关闭", null);
        if (names.length == 0) {
            builder.setMessage("还没有已保存的录包");
        } else {
            builder.setPositiveButton("导出所选", null).setNeutralButton("从 Pi 删除", null);
        }
        AlertDialog dialog = builder.create();
        if (names.length > 0) {
            ListView list = new ListView(context);
            list.setChoiceMode(ListView.CHOICE_MODE_MULTIPLE);
            list.setAdapter(new ArrayAdapter<>(context, android.R.layout.simple_list_item_multiple_choice, names));
            int maxHeight = context.getResources().getDisplayMetrics().heightPixels * 48 / 100;
            int rowHeight = (int)(64 * context.getResources().getDisplayMetrics().density);
            settings.addView(list, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
                    Math.min(maxHeight, names.length * rowHeight)));
            list.setOnItemClickListener((parent, view, position, id) -> {
                selected[position] = list.isItemChecked(position);
                updateHistoryButtons(dialog, selected);
            });
        }
        dialog.setOnDismissListener(d -> choosingRecordings = false);
        dialog.setOnShowListener(d -> {
            if (names.length == 0) return;
            updateHistoryButtons(dialog, selected);
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
                if (!archiveActionAvailable()) return;
                dialog.dismiss();
                exportScans(selectedScans(scans, selected), true);
            });
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v -> {
                if (!archiveActionAvailable()) return;
                List<JSONObject> chosen = selectedScans(scans, selected);
                AlertDialog confirmation = new AlertDialog.Builder(context)
                        .setTitle("删除 " + chosen.size() + " 份录包？")
                        .setMessage("将永久删除 Pi 上选中的 ZIP、PCD 和原始录包。手机已导出的文件会保留。")
                        .setNegativeButton("取消", null)
                        .setPositiveButton("确认删除", (confirm, which) -> {
                            if (!archiveActionAvailable()) return;
                            dialog.dismiss();
                            deleteScans(chosen);
                        }).create();
                confirmation.show();
                confirmation.getButton(AlertDialog.BUTTON_POSITIVE).setTextColor(0xffff9d78);
            });
        });
        choosingRecordings = true;
        dialog.show();
    }

    private static void updateHistoryButtons(AlertDialog dialog, boolean[] selected) {
        boolean any = false;
        for (boolean checked : selected) any |= checked;
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(any);
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setEnabled(any);
    }

    private static List<JSONObject> selectedScans(List<JSONObject> scans, boolean[] selected) {
        List<JSONObject> result = new ArrayList<>();
        for (int i = 0; i < selected.length; i++) {
            if (selected[i]) result.add(scans.get(i));
        }
        return result;
    }

    private boolean archiveActionAvailable() {
        if (downloading) {
            notice("正在导出录包，请稍等");
            return false;
        }
        if (!canStart()) {
            notice("请等 Pi 完成扫描和保存后再操作录包");
            return false;
        }
        return true;
    }

    private void deleteScans(List<JSONObject> scans) {
        JSONArray ids = new JSONArray();
        for (JSONObject scan : scans) ids.put(scan.optString("id"));
        commandPending = true;
        updateButtons();
        commands.execute(() -> {
            try {
                JSONObject result = json("/recordings/delete", "{\"ids\":" + ids + "}");
                JSONArray removed = result.getJSONArray("deleted"), absent = result.getJSONArray("missing");
                for (JSONArray idsRemoved : new JSONArray[]{removed, absent}) {
                    for (int i = 0; i < idsRemoved.length(); i++) {
                        String id = idsRemoved.getString(i);
                        requested.edit().remove(id).apply();
                        ArchiveDownload.discard(context, saved, id);
                    }
                }
                int deleted = removed.length();
                int missing = absent.length();
                int failed = result.getJSONArray("failed").length();
                int pending = result.getJSONArray("cleanup_pending").length();
                String message = "已从 Pi 删除 " + deleted + " 份录包";
                if (missing > 0) message += "\n" + missing + " 份已不在列表中";
                if (failed > 0) message += "\n" + failed + " 份删除失败，可重新选择后重试";
                if (pending > 0) message += "\n" + pending + " 份将在 Pi 服务重启时继续清理";
                String summary = message;
                main.post(() -> notice(summary));
            } catch (Exception e) {
                main.post(() -> notice(displayError(e)));
            } finally {
                main.post(() -> {
                    commandPending = false;
                    updateButtons();
                    if (!busy) pollAgain();
                });
            }
        });
    }

    private void exportScans(List<JSONObject> scans, boolean manual) {
        if (downloading || scans.isEmpty() || transfers.isShutdown()) return;
        if (manual) {
            SharedPreferences.Editor queue = requested.edit();
            for (JSONObject scan : scans) queue.putBoolean(scan.optString("id"), true);
            queue.apply();
        }
        downloading = true;
        transferId = scans.get(0).optString("id");
        transfer = "正在导出录包";
        updateButtons();
        transfers.execute(() -> {
            int exported = 0, existing = 0, failed = 0;
            for (JSONObject scan : scans) {
                String id = scan.optString("id");
                int number = exported + existing + failed + 1;
                String progress = manual ? "导出 " + number + "/" + scans.size() : "正在导出录包";
                main.post(() -> {
                    transferId = id;
                    transfer = progress;
                });
                try {
                    if (!id.matches("\\d{8}-\\d{6}-[0-9a-f]{6}")) throw new IOException("Invalid archive ID");
                    String location;
                    synchronized (ArchiveDownload.class) {
                        if (!saved.contains(ArchiveDownload.PARTIAL + id) && !recordedCopy(scan).isEmpty()) {
                            requested.edit().remove(id).apply();
                            existing++;
                            continue;
                        }
                        location = ArchiveDownload.save(context, saved, id, scan.getLong("size"),
                                scan.optString("sha256"), this::connect, (received, total, resumed) -> {
                                    String label = resumed ? "正在续传录包" : progress;
                                    int percent = (int)(100.0 * received / total);
                                    main.post(() -> transfer = label + "  " + percent + "%");
                                });
                        requested.edit().remove(id).apply();
                    }
                    exported++;
                    main.post(() -> transfer = "手机已保存 " + location);
                } catch (Exception e) {
                    failed++;
                    main.post(() -> {
                        transfer = "导出未完成 · 连接恢复且 Pi 空闲时重试";
                        retryAfter = System.currentTimeMillis() + 10000;
                    });
                }
            }
            String message = "已导出 " + exported + " 份录包到手机 Download/T100";
            if (existing > 0) message += "\n" + existing + " 份已在手机中";
            if (failed > 0) message += "\n" + failed + " 份未完成，连接恢复且 Pi 空闲时自动重试";
            String summary = message;
            main.post(() -> {
                downloading = false;
                updateButtons();
                if (manual && !active() && !"saving".equals(state)) notice(summary);
            });
        });
    }

    private String recordedCopy(JSONObject scan) {
        String id = scan.optString("id");
        String location = saved.getString(id, "");
        if (location.isEmpty()) return "";
        long expected = scan.optLong("size");
        if (Build.VERSION.SDK_INT < 29) {
            File file = new File(location);
            return file.isFile() && file.length() == expected ? location : "";
        }
        try (Cursor cursor = context.getContentResolver().query(MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                new String[]{MediaStore.MediaColumns._ID},
                MediaStore.MediaColumns.DISPLAY_NAME + " = ? AND " + MediaStore.MediaColumns.RELATIVE_PATH
                        + " = ? AND " + MediaStore.MediaColumns.IS_PENDING + " = 0 AND "
                        + MediaStore.MediaColumns.SIZE + " = ?",
                new String[]{new File(location).getName(), DOWNLOAD_FOLDER, Long.toString(expected)}, null)) {
            return cursor != null && cursor.moveToFirst() ? location : "";
        } catch (RuntimeException e) {
            return "";
        }
    }

    private void notice(String message) {
        if (visible) new AlertDialog.Builder(context).setMessage(message)
                .setPositiveButton("知道了", null).show();
    }

    private HttpURLConnection connect(String path) throws IOException {
        ConnectivityManager cm = (ConnectivityManager)context.getSystemService(Context.CONNECTIVITY_SERVICE);
        URL url = new URL(API+path);
        for (Network network : cm.getAllNetworks()) {
            NetworkCapabilities cap = cm.getNetworkCapabilities(network);
            if (cap == null || !cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) continue;
            HttpURLConnection c = (HttpURLConnection)network.openConnection(url);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("X-T100-App", "scan");
            c.setConnectTimeout(2500);
            c.setReadTimeout(8000);
            return c;
        }
        throw new IOException("手机尚未连上树莓派热点");
    }

    private JSONObject json(String path, String request) throws Exception {
        HttpURLConnection c = connect(path);
        try {
            if (request != null) {
                c.setRequestMethod("POST");
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                try (OutputStream out = c.getOutputStream()) {
                    out.write(request.getBytes(StandardCharsets.UTF_8));
                }
            }
            int status = c.getResponseCode();
            try (InputStream in = status < 400 ? c.getInputStream() : c.getErrorStream()) {
                if (in == null) throw new IOException("No response");
                ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                byte[] buffer = new byte[4096];
                for (int n; (n=in.read(buffer)) != -1; ) bytes.write(buffer, 0, n);
                JSONObject response = new JSONObject(bytes.toString("UTF-8"));
                if (status >= 400) throw new IllegalStateException(response.optString("error"));
                return response;
            }
        } finally { c.disconnect(); }
    }

    private static String displayError(Exception e) {
        return e instanceof IllegalStateException ? e.getMessage()
                : "连接 Pi 的录包服务失败，请检查热点";
    }
}
