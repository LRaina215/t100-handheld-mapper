package dev.t100.scan;

import android.app.AlertDialog;
import android.content.ContentValues;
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
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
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
    private final TextView action, replay, label;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService commands = Executors.newSingleThreadExecutor();
    private final ExecutorService transfers = Executors.newSingleThreadExecutor();
    private final ExecutorService views = Executors.newSingleThreadExecutor();
    private final SharedPreferences saved;
    private String state = "offline", source = "", sessionId = "";
    private String transfer = "", transferId = "";
    private long retryAfter, nextHistoryPoll, viewRetryAfter;
    private boolean loadingView, loadingReplays, loadingHistory, choosingRecordings, manualExport;
    private boolean visible, busy, downloading, commandPending;
    private final Runnable refresh = this::poll;
    private String gridTarget = "";
    private long nextGridRead;
    private boolean gridLoading;
    private String finalGridStatus;

    CaptureControls(ScanActivity context, TextView action, TextView replay, TextView history, TextView label) {
        this.context = context;
        this.action = action;
        this.replay = replay;
        this.label = label;
        saved = context.getSharedPreferences("scan_downloads", Context.MODE_PRIVATE);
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
    void pause() { visible = false; main.removeCallbacks(refresh); }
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
                if (autoExport() && ("ready".equals(stage) || "failed".equals(stage)) && now >= nextHistoryPoll) {
                    nextHistoryPoll = now + 12000;
                    JSONArray scans = json("/recordings", null).getJSONArray("recordings");
                    main.post(() -> {
                        if (!visible || !canAutoExport()) return;
                        for (int i = scans.length() - 1; i >= 0; i--) {
                            JSONObject scan = scans.optJSONObject(i);
                            if (scan != null && !saved.contains(scan.optString("id"))) {
                                download(scan);
                                break;
                            }
                        }
                    });
                }
            } catch (Exception e) {
                main.post(() -> setStatus("offline", "未连接树莓派，请检查热点 T100-Pi5-Test"));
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

    private void setStatus(String value, String title) {
        setStatus(value, title, false);
    }

    private void setStatus(String value, String title, boolean warning) {
        state = value;
        updateButtons();
        label.setTextColor(warning ? 0xffffba92 : 0xffe9f6f5);
        boolean showTransfer = manualExport || ("ready".equals(state) && sessionId.equals(transferId) && !transfer.isEmpty());
        label.setText(title + (showTransfer ? "\n" + transfer : ""));
        refreshGrid();
    }

    private boolean active() {
        return "starting".equals(state) || "recording".equals(state);
    }

    boolean playingReplay() {
        return active() && !"live".equals(source);
    }

    private boolean canStart() {
        return !commandPending && !manualExport && ("idle".equals(state) || "ready".equals(state) || "failed".equals(state));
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
        action.setTextColor(active() ? 0xffff9d78 : action.isEnabled() ? 0xff8ff0d2 : 0xffa2b7b6);
        replay.setEnabled(canStart());
        replay.setAlpha(replay.isEnabled() ? 1f : 0.55f);
    }

    private static String signalLabel(String signal, String value) {
        if ("live".equals(value)) return signal + "正常";
        if ("stale".equals(value)) return signal + "中断";
        return signal + "待更新";
    }

    private void apply(JSONObject result) {
        if (!visible) return;
        String stage = result.optString("state");
        source = result.optString("source");
        sessionId = result.optString("id");
        String detail = result.optString("detail", "可开始实扫或回放");
        boolean countdown = "starting".equals(stage) && result.has("still_seconds");
        label.setTextSize(countdown ? 18 : 14);
        if (countdown && result.optInt("still_seconds") > 0) {
            detail = "保持静止   " + result.optInt("still_seconds") + " 秒";
        }
        JSONArray interrupted = result.optJSONArray("interrupted_signals");
        boolean hadInterruption = interrupted != null && interrupted.length() > 0;
        boolean warning = hadInterruption;
        String title = "live".equals(source) ? "T100 实扫" : replayTitle(result);
        if (!title.isEmpty()) detail = title + " · " + detail;
        if ("recording".equals(stage)) {
            int seconds = result.optInt("elapsed");
            int duration = result.optInt("replay_duration_s");
            if (duration > 0 && !"live".equals(source)) {
                int elapsed = Math.min(seconds, duration);
                detail += String.format(Locale.US, "  %02d:%02d / %02d:%02d", elapsed / 60, elapsed % 60,
                        duration / 60, duration % 60);
            } else {
                detail += String.format(Locale.US, "  %02d:%02d", seconds / 60, seconds % 60);
            }
            JSONObject signals = result.optJSONObject("signals");
            if (signals != null) {
                String lidar = signals.optString("lidar");
                String imu = signals.optString("imu");
                String odom = signals.optString("odom");
                boolean stale = "stale".equals(lidar) || "stale".equals(imu) || "stale".equals(odom);
                warning |= stale;
                if (hadInterruption && !stale) {
                    detail += "\n数据已恢复 · 本次曾中断";
                } else {
                    detail += "\n" + signalLabel("雷达", lidar) + " · " + signalLabel("IMU ", imu)
                            + " · " + signalLabel("位姿", odom);
                }
            }
        }
        if (hadInterruption && ("ready".equals(stage) || "saving".equals(stage))) {
            detail += " · 本次曾中断";
        }
        if ("starting".equals(stage) || "recording".equals(stage) || "idle".equals(stage)) context.followLiveMap();
        if ("ready".equals(stage)) {
            String id = result.optString("id");
            if (result.optBoolean("map")) syncSavedView(id);
            else context.followLiveMap();
            String local = saved.getString(id, "");
            if (!downloading && !local.isEmpty()) {
                transferId = id;
                transfer = "手机已保存 " + local;
            } else if (local.isEmpty() && canAutoExport()) {
                download(result);
            }
        }
        setStatus(stage, detail, warning);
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
        boolean savedReplay = source.startsWith("saved-");
        String id = "live".equals(source) || savedReplay ? sessionId : "";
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
        if (gridLoading || views.isShutdown() || SystemClock.elapsedRealtime() < nextGridRead) return;
        gridLoading = true;
        views.execute(() -> {
            Bitmap bitmap = null;
            float[] frontiers = GridFrontiers.NONE;
            GridGeometry geometry = null;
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
                            bitmap = BitmapFactory.decodeStream(in, null, options);
                            if (bitmap == null) throw new IOException("Invalid grid image");
                            frontiers = GridPreview.findFrontiers(bitmap);
                            geometry = GridGeometry.read(c.getHeaderField("X-T100-Grid-Geometry"),
                                    id, finished, bitmap.getWidth(), bitmap.getHeight());
                        }
                    } else {
                        throw new IOException("Grid HTTP " + code);
                    }
                } finally { c.disconnect(); }
            } catch (IOException e) {
                message = "二维栅格暂时未更新";
            }
            final Bitmap image = bitmap;
            final float[] openings = frontiers;
            final GridGeometry registration = geometry;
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
                    context.showGrid(image, openings, finished, registration);
                    if (finished) finalGridStatus = "已保存栅格　白 空闲 · 黑 障碍 · 灰 未知";
                } else {
                    if (finalMissing) {
                        context.clearGrid();
                        finalGridStatus = info;
                    }
                    context.setGridStatus(info);
                }
                nextGridRead = SystemClock.elapsedRealtime() + (finished ? 10000 : 1800);
            });
        });
    }

    private boolean autoExport() {
        return saved.getBoolean(AUTO_EXPORT, true);
    }

    private boolean canAutoExport() {
        return autoExport() && !downloading && !choosingRecordings && !loadingHistory
                && !commandPending && System.currentTimeMillis() >= retryAfter;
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
                int deleted = result.getJSONArray("deleted").length();
                int missing = result.getJSONArray("missing").length();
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

    private void download(JSONObject scan) {
        exportScans(Collections.singletonList(scan), false);
    }

    private void exportScans(List<JSONObject> scans, boolean manual) {
        if (downloading || scans.isEmpty() || transfers.isShutdown()) return;
        downloading = true;
        manualExport = manual;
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
                    if (manual && !recordedCopy(scan).isEmpty()) {
                        existing++;
                        continue;
                    }
                    String location = copyArchive(id, scan.getLong("size"), scan.optString("sha256"), progress);
                    saved.edit().putString(id, location).apply();
                    exported++;
                    main.post(() -> transfer = "手机已保存 " + location);
                } catch (Exception e) {
                    failed++;
                    main.post(() -> {
                        transfer = "导出未完成 · Pi 上仍有录包";
                        retryAfter = System.currentTimeMillis() + 10000;
                    });
                }
            }
            String message = "已导出 " + exported + " 份录包到手机 Download/T100";
            if (existing > 0) message += "\n" + existing + " 份已在手机中";
            if (failed > 0) message += "\n" + failed + " 份导出失败，可重新勾选后重试";
            String summary = message;
            main.post(() -> {
                downloading = false;
                manualExport = false;
                updateButtons();
                if (manual) notice(summary);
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
                new String[]{"T100-" + id + ".zip", DOWNLOAD_FOLDER, Long.toString(expected)}, null)) {
            return cursor != null && cursor.moveToFirst() ? location : "";
        } catch (RuntimeException e) {
            return "";
        }
    }

    private void notice(String message) {
        if (visible) new AlertDialog.Builder(context).setMessage(message)
                .setPositiveButton("知道了", null).show();
    }

    private String copyArchive(String id, long expected, String checksum, String progress) throws IOException {
        String name = "T100-" + id + ".zip";
        HttpURLConnection c = connect("/download/"+id);
        Uri pending = null;
        File partial = null;
        try {
            if (c.getResponseCode() != 200 || c.getContentLengthLong() != expected || expected <= 0)
                throw new IOException("Archive unavailable");
            if (Build.VERSION.SDK_INT >= 29) {
                ContentValues row = new ContentValues();
                row.put(MediaStore.Downloads.DISPLAY_NAME, name);
                row.put(MediaStore.Downloads.MIME_TYPE, "application/zip");
                row.put(MediaStore.Downloads.RELATIVE_PATH, DOWNLOAD_FOLDER);
                row.put(MediaStore.Downloads.IS_PENDING, 1);
                pending = context.getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, row);
                if (pending == null) throw new IOException("Cannot open Downloads");
                try (OutputStream out = context.getContentResolver().openOutputStream(pending)) {
                    if (out == null) throw new IOException("Cannot write Downloads");
                    copy(c, out, expected, checksum, progress);
                }
                ContentValues complete = new ContentValues();
                complete.put(MediaStore.Downloads.IS_PENDING, 0);
                if (context.getContentResolver().update(pending, complete, null, null) != 1)
                    throw new IOException("Cannot publish download");
                pending = null;
                return "Download/T100/" + name;
            }
            File dir = context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
            if (dir == null) throw new IOException("Downloads not available");
            partial = new File(dir, name+".part");
            try (OutputStream out = new FileOutputStream(partial)) { copy(c, out, expected, checksum, progress); }
            File done = new File(dir, name);
            if (!partial.renameTo(done)) throw new IOException("Cannot publish download");
            partial = null;
            return done.getAbsolutePath();
        } finally {
            c.disconnect();
            if (pending != null) context.getContentResolver().delete(pending, null, null);
            if (partial != null) partial.delete();
        }
    }

    private void copy(HttpURLConnection connection, OutputStream out, long expected, String checksum, String progress) throws IOException {
        MessageDigest digest = null;
        if (!checksum.isEmpty()) {
            try {
                digest = MessageDigest.getInstance("SHA-256");
            } catch (NoSuchAlgorithmException e) {
                throw new IOException("SHA-256 unavailable", e);
            }
        }
        long received = 0;
        int lastPercent = -1;
        try (InputStream in = connection.getInputStream()) {
            byte[] buffer = new byte[128*1024];
            for (int n; (n = in.read(buffer)) != -1; ) {
                out.write(buffer, 0, n);
                if (digest != null) digest.update(buffer,0,n);
                received += n;
                int percent = (int)(100.0 * received / expected);
                if (percent != lastPercent && percent % 5 == 0) {
                    main.post(() -> transfer = progress + "  " + percent + "%");
                    lastPercent = percent;
                }
            }
        }
        if (received != expected) throw new IOException("Incomplete download");
        if (digest != null) {
            StringBuilder hex = new StringBuilder(64);
            for (byte b : digest.digest()) {
                hex.append(Character.forDigit((b & 0xff) >>> 4,16));
                hex.append(Character.forDigit(b & 0xf,16));
            }
            if (!checksum.contentEquals(hex)) throw new IOException("Archive checksum mismatch");
        }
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
