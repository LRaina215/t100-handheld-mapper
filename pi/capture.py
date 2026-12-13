"""Control a single ROS scan session and publish its completed archive on the Pi hotspot."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import tempfile
import time
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_STORED

import yaml

from offline_scan import registered_replays
from radar_standby import stop_live_lidar

ROOT = Path.home() / 't100-replay'
SCANS = Path.home() / 't100-scans'
WORKSPACE = ROOT / 't100-driver/ros2_ws/install'
TOPICS = ('/livox/lidar', '/livox/imu', '/cloud_registered', '/Odometry')
ACTIVE = {'starting', 'recording', 'saving'}
ID = re.compile(r'\d{8}-\d{6}-[0-9a-f]{6}')
MIN_FREE = 1024**3
MAP_VOXEL_M = 0.05
STILL_SECONDS = 3
GRID_FILES = ('map.pgm', 'map.yaml', 'grid.json')


@dataclass(frozen=True)
class Replay:
    title: str
    bag: Path
    seconds: int
    frontend: str = 'FAST-LIO'

    def available(self):
        return (self.bag/'metadata.yaml').is_file() and any(self.bag.glob('*.db3'))


REPLAYS = {
    'demo': Replay('教室手持', ROOT/'public/Handheld-Classroom/ros2/Classroom-60s', 60),
    'nav-a-diff': Replay('平地闭环 · Nav A Diff',
                         ROOT/'public/IILABS-Nav-A-Diff/ros2-nav-a-first-210s', 175, 'KISS-ICP'),
    't100-recorded': Replay('T100 实录 · 点云与 IMU', ROOT/'public/T100-Hardware-Replay/raw', 60),
}


def fsync_directory(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def persisted_states():
    for folder in sorted(SCANS.iterdir()):
        if not ID.fullmatch(folder.name) or folder.is_symlink():
            continue
        try:
            info = json.loads((folder/'session.json').read_text())
            if info.get('id') == folder.name and info.get('state'):
                yield info
        except (OSError, ValueError, AttributeError):
            continue


def free_bytes():
    return shutil.disk_usage(SCANS).free


def child(folder, name, *cmd):
    with (folder / f'{name}.log').open('ab') as log:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                start_new_session=True)


def grid_worker(folder, mode):
    args = ['python3', str(Path(__file__).with_name('grid.py')), mode, str(folder)]
    for variable, option in [('T100_GRID_HEIGHT', '--height'), ('T100_GRID_RESOLUTION', '--resolution')]:
        if os.environ.get(variable):
            args.extend([option, os.environ[variable]])
    return child(folder, 'grid', 'nice', '-n', '5', *args)


def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGINT)
    except ProcessLookupError:
        proc.wait()
        return
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def wait_for(proc, logfile, predicate, abort, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and proc.poll() is None and not abort.is_set():
        if logfile.exists() and predicate(logfile.read_text(errors='replace')):
            return True
        abort.wait(0.2)
    return False


def topics_in(bag):
    counts = {}
    for db in bag.glob('*.db3'):
        with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            for topic, count in conn.execute('select t.name,count(m.id) from topics t left join '
                                             'messages m on m.topic_id=t.id group by t.id'):
                counts[topic] = counts.get(topic, 0) + count
    return counts


def archive_path(scan_id):
    folder = SCANS / scan_id
    return folder / 'scan.zip' if not folder.is_symlink() else None


def archive_etag(path, size):
    # mark_ready already hashes the completed ZIP. Avoid a second full read on the Pi.
    try:
        state = json.loads((path.parent/'session.json').read_bytes())
        if (isinstance(state, dict) and state.get('id') == path.parent.name
                and state.get('state') == 'ready' and state.get('size') == size
                and isinstance(state.get('sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', state['sha256'])):
            return '"' + state['sha256'] + '"'
    except (OSError, ValueError):
        pass  # Legacy archives without a recorded digest still support a full download.


def archive_byte_span(value, size):
    """Parse one byte range; return [start, stop), or None for an unsupported range type."""
    unit, _, bounds = value.partition('=')
    if unit.strip().lower() != 'bytes' or ',' in bounds:
        return None
    match = re.fullmatch(r'([0-9]*)-([0-9]*)', bounds.strip())
    if not match or not any(match.groups()) or size == 0:
        raise ValueError('Invalid byte range')
    first, last = match.groups()
    if first:
        start = int(first)
        stop = min(size, int(last) + 1) if last else size
    else:
        start, stop = max(0, size - int(last)), size
    if start >= stop:
        raise ValueError('Unsatisfiable byte range')
    return start, stop


def purge_deleted(folder):
    try:
        shutil.rmtree(folder)
        return True
    except OSError as exc:
        print(f'Unable to remove {folder.name}: {exc}', flush=True)
        return False


def restore_bag(folder):
    bag = folder/'bag'
    databases = sorted(bag.glob('*.db3'))
    if not databases:
        raise RuntimeError('录包中断时还没有写入原始数据')
    for db in databases:
        with closing(sqlite3.connect(db)) as conn:
            if conn.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('录包数据库损坏，原始文件留在树莓派')
            if conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                raise RuntimeError('录包数据库仍在使用，原始文件保留在树莓派')
    if not (bag/'metadata.yaml').is_file():
        reindex = child(folder, 'recover', 'ros2','bag','reindex','-s','sqlite3',str(bag))
        try:
            if reindex.wait(timeout=90) != 0:
                raise RuntimeError('录包索引恢复失败，原始文件留在树莓派')
        finally:
            stop(reindex)


class Capture:
    def __init__(self, health=None):
        SCANS.mkdir(mode=0o700, exist_ok=True)
        for folder in SCANS.glob('.deleted-*'):
            if ID.fullmatch(folder.name.removeprefix('.deleted-')) and not folder.is_symlink():
                purge_deleted(folder)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.worker = None
        self.session = None
        self.health = health
        self.hold_started = None
        self.playback = None
        self.replay_grid = None
        previous = list(persisted_states())
        if previous:
            self.session = previous[-1]
        interrupted = [state for state in previous if state['state'] in ACTIVE]
        if interrupted:
            self.session = interrupted[0]
            self.set(state='saving', detail='正在恢复未完成录包')
            self.worker = threading.Thread(target=self.recover, args=(interrupted, previous[-1]))
            self.worker.start()

    def recover(self, interrupted, latest):
        for state in interrupted:
            with self.lock:
                self.session = state
                self.set(state='saving', detail='正在恢复未完成录包')
            folder = SCANS/state['id']
            if state.get('source') == 'live' and not state.get('radar_standby'):
                self.standby()
            try:
                archive = folder/'scan.zip'
                report_path = folder/'scan.json'
                if archive.is_file() and report_path.is_file():
                    try:
                        report = json.loads(report_path.read_text())
                        with ZipFile(archive) as saved:
                            if saved.testzip() is not None:
                                raise BadZipFile('archive verification failed')
                        self.mark_ready(archive, report['map'], report['topics'], '已恢复上次扫描', report.get('grid', False))
                        continue
                    except (BadZipFile, KeyError, OSError, ValueError):
                        # Keep the previous archive until a new one can be written in full.
                        pass
                restore_bag(folder)
                self.finalize(folder, state['source'], '已恢复中断前已写盘的数据')
            except (RuntimeError, KeyError, OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
                print(f"Recovery failed ({state['id']}): {exc}", flush=True)
                self.set(state='failed', detail='录包未能自动恢复，原始文件保留在树莓派')
        with self.lock:
            self.session = latest

    def set(self, **values):
        with self.lock:
            self.session.update(values)
            folder = SCANS / self.session['id']
            temporary = folder / 'session.json.tmp'
            with temporary.open('w') as stream:
                json.dump(self.session, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(folder / 'session.json')
            fsync_directory(folder)

    def public(self):
        with self.lock:
            state = dict(self.playback or self.session or {'state': 'idle'})
            if state['state'] == 'starting' and self.hold_started is not None:
                seconds = max(0, math.ceil(STILL_SECONDS - self.health.quiet_seconds(self.hold_started)))
                state['still_seconds'] = seconds
                state['detail'] = f'请保持静止 · {seconds} 秒' if seconds else '请保持静止，等待首个位姿'
            if state['state'] == 'recording':
                state['elapsed'] = int(time.monotonic() - self.recording_at)
                if self.health is not None:
                    state['signals'] = self.health.status(self.recording_at)
            standby = state.get('radar_standby')
            if standby:
                state['detail'] = state.get('detail', '') + ' · ' + standby['detail']
            return state

    def standby(self, host=None):
        result = stop_live_lidar(ROOT / 't100-driver/tools/mid360_fov.py', host)
        print('T100 standby:', json.dumps(result, ensure_ascii=False), flush=True)
        try:
            self.set(radar_standby=result)
        except OSError as exc:
            print(f'Could not persist standby result: {exc}', flush=True)

    def transfer_allowed(self):
        with self.lock:
            return self.playback is None and (not self.session or self.session['state'] not in ACTIVE)

    def recordings(self):
        with self.lock:
            records = []
            for state in persisted_states():
                archive = archive_path(state['id'])
                if (state['state'] == 'ready' and archive is not None
                        and not archive.is_symlink() and archive.is_file()):
                    records.append(state)
            return records[::-1]

    def saved_replays(self):
        choices = {}
        for state in self.recordings():
            if state.get('source') != 'live':
                continue
            scan_id = state['id']
            bag = SCANS / scan_id / 'bag'
            if bag.is_symlink() or not any(p.is_file() and not p.is_symlink() for p in bag.glob('*.db3')):
                continue
            try:
                info = yaml.safe_load((bag/'metadata.yaml').read_text())['rosbag2_bagfile_information']
                seconds = math.ceil(info['duration']['nanoseconds'] / 1e9)
                counts = {t['topic_metadata']['name']: t['message_count'] for t in info['topics_with_message_count']}
                if seconds <= 0 or not all(counts.get(t) for t in TOPICS[:2]):
                    continue
                label = datetime.strptime(scan_id[:15], '%Y%m%d-%H%M%S').strftime('%m-%d %H:%M:%S')
            except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
                continue
            replay = Replay(f'实扫 {label} · {scan_id[-6:]}', bag, seconds)
            choices['saved-' + scan_id] = (replay, state, all(counts.get(t) for t in TOPICS[2:]))
        return choices

    def replay_menu(self):
        choices = {key: item[0] for key, item in self.saved_replays().items()}
        choices.update({key: Replay(*args) for key, args in registered_replays().items()})
        choices.update({key: item for key, item in REPLAYS.items() if item.available()})
        return [{'source': key, 'title': item.title, 'seconds': item.seconds} for key, item in choices.items()]

    def play_saved(self, replay, record, has_poses):
        player = mapper = grid = None
        issue = ''
        try:
            with tempfile.TemporaryDirectory(prefix='t100-replay-') as temp:
                folder = Path(temp)
                try:
                    grid = grid_worker(folder, '--live')
                    with self.lock:
                        self.replay_grid = folder
                    if not has_poses:
                        mapper = self.fast_lio(folder, True)
                    topics = TOPICS if has_poses else TOPICS[:2]
                    player = child(folder, 'player', 'ros2', 'bag', 'play', str(replay.bag),
                                   '--disable-keyboard-controls', '--clock', '100', '--delay', '1',
                                   '--read-ahead-queue-size', '100', '--topics', *topics)
                    with self.lock:
                        if not self.cancel.is_set():
                            self.recording_at = time.monotonic()
                            self.playback.update(state='recording', detail='正在回放')
                    while not self.cancel.wait(.2):
                        if mapper is not None and mapper.poll() is not None:
                            raise RuntimeError('回放里程计提前退出')
                        if player.poll() is not None:
                            if player.returncode:
                                raise RuntimeError('录包播放失败')
                            break
                finally:
                    stop(player)
                    stop(mapper)
                    stop(grid)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            issue = str(exc)
        finally:
            with self.lock:
                self.playback = None
                self.replay_grid = None
                self.session = dict(record, detail=issue or '实扫录包回放已结束')

    def grid_path(self, scan_id):
        with self.lock:
            if self.playback and self.playback['id'] == scan_id:
                return self.replay_grid / 'live-grid.png' if self.replay_grid else None
        folder = SCANS / scan_id
        if folder.is_symlink():
            return None
        return folder / 'live-grid.png'

    @staticmethod
    def fast_lio(folder, simulated):
        cfg = WORKSPACE/'mid360_agras_ros/share/mid360_agras_ros/config/fastlio_mid360_agras.yaml'
        return child(folder, 'slam', str(WORKSPACE/'fast_lio/lib/fast_lio/fastlio_mapping'),
                     '--ros-args', '--params-file', str(cfg), '-p', 'use_sim_time:=' + ('true' if simulated else 'false'))

    def delete_recordings(self, ids):
        if not isinstance(ids, list) or not ids or any(
                not isinstance(scan_id, str) or not ID.fullmatch(scan_id) for scan_id in ids):
            raise ValueError('请选择有效的录包')
        detached, missing, failed = {}, [], []
        with self.lock:
            if not self.transfer_allowed() or (self.worker and self.worker.is_alive()):
                raise BlockingIOError('请等本次扫描和保存结束后再删除')
            available = {record['id'] for record in self.recordings()}
            for scan_id in dict.fromkeys(ids):
                if scan_id not in available:
                    missing.append(scan_id)
                    continue
                target = SCANS / ('.deleted-' + scan_id)
                try:
                    (SCANS / scan_id).rename(target)
                    detached[scan_id] = target
                except OSError as exc:
                    print(f'Unable to detach recording {scan_id}: {exc}', flush=True)
                    failed.append(scan_id)
            if self.session and self.session['id'] in detached:
                remaining = list(persisted_states())
                self.session = remaining[-1] if remaining else None
        return {'deleted': list(detached), 'missing': missing, 'failed': failed,
                'cleanup_pending': [scan_id for scan_id, folder in detached.items()
                                    if not purge_deleted(folder)]}

    def start(self, source):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return self.public()
            if isinstance(source, str) and source.startswith('saved-'):
                choice = self.saved_replays().get(source)
                if choice is None:
                    raise ValueError('这份实扫录包已删除或不可用')
                replay, record, _ = choice
                self.cancel.clear()
                self.playback = dict(id=record['id'], state='starting', source=source,
                                     replay_title=replay.title, replay_duration_s=replay.seconds, detail='正在打开实扫录包')
                self.worker = threading.Thread(target=self.play_saved, args=choice)
                self.worker.start()
                return self.public()
            if free_bytes() < 2 * MIN_FREE:
                raise ValueError('树莓派可用空间不足 2 GiB')
            if not isinstance(source, str):
                raise ValueError('未知的扫描来源')
            replay = REPLAYS.get(source)
            if source.startswith('external-'):
                args = registered_replays().get(source)
                if not args:
                    raise ValueError('该录包已移除或内容已更改，请在 Pi 上重新登记')
                replay = Replay(*args)
            if replay is None and source != 'live':
                raise ValueError('未知的扫描来源')
            host = None
            if replay is not None:
                if not replay.available():
                    raise ValueError('树莓派上的所选录包不可用')
            else:
                route = subprocess.run(['ip','-4','route','get','192.168.1.10'],
                                       capture_output=True, text=True).stdout.split()
                if 'src' not in route or 'eth0' not in route:
                    raise ValueError('实扫需要将 T100 网线接到 Pi 的有线网口')
                host = route[route.index('src')+1]
            name = datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid4().hex[:6]
            (SCANS / name).mkdir(mode=0o700)
            self.cancel.clear()
            self.session = {'id': name, 'source': source, 'started': time.time()}
            if replay is not None:
                self.session.update(replay_title=replay.title, replay_duration_s=replay.seconds,
                                    frontend=replay.frontend)
            self.set(state='starting', detail='正在连接雷达，请保持设备静止' if source == 'live'
                     else '正在准备回放')
            self.worker = threading.Thread(target=self.run, args=(SCANS/name, source, host, replay))
            self.worker.start()
            return self.public()

    def end(self):
        with self.lock:
            if self.playback is not None:
                self.playback.update(state='saving', detail='正在停止回放')
                self.cancel.set()
            elif self.session and self.session['state'] in ('starting', 'recording'):
                self.set(state='saving', detail='正在结束录包')
                self.cancel.set()
            return self.public()

    def run(self, folder, source, host, replay):
        recorder = mapper = input_proc = grid = None
        reason = ''
        interruptions = set()
        try:
            if source == 'live':
                with (folder/'lidar-setup.log').open('w') as log:
                    try:
                        setup = subprocess.run(['python3', str(ROOT/'t100-driver/tools/mid360_fov.py'),
                                                '--unlock', '--host', host], stdout=log, stderr=log, timeout=18)
                    except subprocess.TimeoutExpired as exc:
                        raise RuntimeError('连接 T100 超时，请检查雷达电源和网线') from exc
                if setup.returncode == 2:
                    raise RuntimeError('未收到 T100 响应，请检查雷达电源和 Pi 有线网口')
                if setup.returncode != 0:
                    raise RuntimeError('T100 全周扫描初始化失败，请检查 Pi 的雷达日志')
                if self.cancel.is_set():
                    raise RuntimeError('扫描已在启动阶段取消')
            if source == 'live' or source.startswith('external-'):
                grid = grid_worker(folder, '--live')
            if replay is not None and replay.frontend == 'KISS-ICP':
                mapper = child(folder, 'slam', str(ROOT/'public/tools/venv/bin/python'),
                               str(Path(__file__).with_name('kiss_ros_preview.py')), '--voxel', '1.0')
            elif replay is not None:
                mapper = self.fast_lio(folder, True)
            recorder = child(folder, 'record', 'ros2','bag','record','--disable-keyboard-controls',
                             '-s','sqlite3','--storage-preset-profile','resilient',
                             '--max-cache-size','16777216','-o',str(folder/'bag'),
                             '--topics', *TOPICS)
            if replay is not None:
                input_proc = child(folder, 'input', 'ros2', 'bag', 'play', str(replay.bag),
                                   '--start-paused', '--disable-keyboard-controls', '--clock', '100',
                                   '--playback-duration', str(replay.seconds),
                                   '--read-ahead-queue-size', '1000', '--topics', *TOPICS[:2])
            else:
                input_proc = child(folder, 'input',
                                   str(WORKSPACE/'mid360_agras_ros/lib/mid360_agras_ros/mid360_agras_node'))
                if self.health is None:
                    raise RuntimeError('无法接收启动静止检测数据')
                with self.lock:
                    self.hold_started = time.monotonic()
                while self.health.quiet_seconds(self.hold_started) < STILL_SECONDS:
                    if self.cancel.wait(.1):
                        raise RuntimeError('扫描已在启动阶段取消')
                    imu_lost = (time.monotonic() - self.hold_started > 15
                                and self.health.status(self.hold_started)['imu'] == 'stale')
                    if input_proc.poll() is not None or recorder.poll() is not None or imu_lost:
                        raise RuntimeError('启动时未持续收到 IMU 数据，请检查雷达连接')
                    if free_bytes() < MIN_FREE + sum(p.stat().st_size for p in (folder/'bag').glob('*.db3*')):
                        raise RuntimeError('存储空间不足，已结束等待')
                with self.lock:
                    self.hold_started = None
                    self.set(detail='请保持静止，正在等待首个位姿')
                pose_start = time.monotonic()
                mapper = self.fast_lio(folder, False)
            ready = wait_for(recorder, folder/'record.log',
                             lambda log: all(f"Subscribed to topic '{t}'" in log for t in TOPICS),
                             self.cancel, 20)
            if self.cancel.is_set():
                raise RuntimeError('扫描已在启动阶段取消')
            if not ready:
                raise RuntimeError('未能订阅全部录包话题，请检查 Pi 日志')
            if replay is not None:
                with (folder/'play-resume.log').open('wb') as log:
                    subprocess.run(['ros2','service','call','/rosbag2_player/resume',
                                    'rosbag2_interfaces/srv/Resume','{}'], stdout=log,
                                   stderr=log, check=True, timeout=12)
            else:
                def sensor_ready(log):
                    return any(float(frames) > 0 and float(imu) > 0 for frames, imu in
                               re.findall(r'([\d.]+) frames/s, [\d.]+ points/frame, IMU ([\d.]+) Hz', log))

                if not wait_for(input_proc, folder/'input.log', sensor_ready, self.cancel, 15):
                    raise RuntimeError('T100 未同时收到点云和 IMU 数据，检查雷达供电与网线')
                while self.health.status(pose_start)['odom'] != 'live':
                    if self.cancel.wait(.1):
                        raise RuntimeError('扫描已在启动阶段取消')
                    if mapper.poll() is not None or time.monotonic() - pose_start > 20:
                        raise RuntimeError('未收到首个有效位姿，请保持静止后重新开始')
            with self.lock:
                if not self.cancel.is_set():
                    self.recording_at = time.monotonic()
                    self.set(state='recording', detail='可以移动，正在建图' if source == 'live' else '正在扫描和录包')
            while not self.cancel.wait(0.5):
                if mapper.poll() is not None or recorder.poll() is not None:
                    raise RuntimeError('里程计或录包进程提前退出')
                if input_proc.poll() is not None:
                    if replay is not None and input_proc.returncode == 0:
                        break
                    raise RuntimeError('雷达输入提前退出')
                bag_bytes = sum(path.stat().st_size for path in (folder/'bag').glob('*.db3*')
                                if path.is_file())
                if free_bytes() < MIN_FREE + bag_bytes:
                    reason = '存储空间不足，已经提前结束'
                    break
                if self.health is not None:
                    stale = {name for name, state in self.health.status(self.recording_at).items() if state == 'stale'}
                    if stale - interruptions:
                        interruptions.update(stale)
                        self.set(interrupted_signals=sorted(interruptions))
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, RuntimeError) else '无法启动扫描，请检查 Pi 日志'
        finally:
            with self.lock:
                self.hold_started = None
            try:
                self.set(state='saving', detail=reason or '正在保存 ROS 2 录包')
            except OSError as exc:
                print(f'Could not persist the saving state for {folder.name}: {exc}', flush=True)
            stop(input_proc)
            if source == 'live':
                self.standby(host)
            # Flush messages already queued before closing the recorder.
            time.sleep(0.8)
            stop(mapper)
            stop(recorder)
            stop(grid)
        self.finalize(folder, source, reason)

    def mark_ready(self, archive, has_map, counts, reason, has_grid=False):
        with archive.open('rb') as stream:
            checksum = file_digest(stream, 'sha256').hexdigest()
        detail = '录包和 PCD 已保存' if has_map else '已保存原始录包，未生成 PCD'
        if has_grid:
            detail = '录包、PCD 和二维地图已保存'
        self.set(state='ready', size=archive.stat().st_size, sha256=checksum, map=has_map,
                 grid=has_grid, topics=counts, detail=reason or detail)

    def finalize(self, folder, source, reason):
        stage = folder/'scan.zip.part'
        external = source == 'offline' or source.startswith('external-')
        level = source == 'live' or external
        try:
            bag = folder/'bag'
            counts = topics_in(bag)
            if not all(counts.get(t) for t in TOPICS[:2]):
                raise RuntimeError(reason or '没有可保存的点云和 IMU，请检查雷达数据')
            if not (bag/'metadata.yaml').is_file():
                self.set(detail=reason or '正在重建录包索引')
                restore_bag(folder)
            has_map = False
            bag_bytes = sum(path.stat().st_size for path in bag.glob('*.db3*') if path.is_file())
            if free_bytes() < MIN_FREE // 4 + bag_bytes:
                raise RuntimeError('空间不足以打包，原始录包保留在树莓派')
            if counts.get('/cloud_registered') and counts.get('/Odometry'):
                self.set(detail=reason or '正在重建 PCD')
                script = Path(__file__).with_name('bag_to_pcd.py')
                if not external or not script.is_file():
                    script = ROOT/'bag_to_pcd.py'
                exporter = child(folder, 'export', 'python3', str(script),
                                 str(bag), str(folder/'map.pcd'), '--traj', str(folder/'trajectory.csv'),
                                 '--voxel', str(MAP_VOXEL_M), '--max-map-points','1200000','--stats',str(folder/'map-stats.json'),
                                 *(['--level-to-gravity'] if level else []))
                has_map = exporter.wait() == 0 and all((folder/name).is_file() for name in
                                                       ('map.pcd','map-stats.json','trajectory.csv'))
                if level and not has_map:
                    reason = ' · '.join(filter(None, [reason, '已保留原始录包，重力对齐地图未生成']))
            has_grid = False
            if level and has_map:
                self.set(detail='正在按最终调平方向保存二维图')
                grid = grid_worker(folder, '--finalize')
                has_grid = grid.wait() == 0 and all((folder/name).is_file() for name in GRID_FILES)
                if not has_grid:
                    reason = ' · '.join(filter(None, [reason, '二维图未生成，PCD 和录包已保留']))
            if not has_grid:
                (folder/'live-grid.png').unlink(missing_ok=True)
            self.set(detail=reason or ('正在保存离线建图 ZIP' if source == 'offline'
                                       else '正在打包，完成后手机会自动下载'))
            report = {'id': folder.name, 'source': source, 'topics': counts,
                      'frontend': self.session.get('frontend', 'FAST-LIO'),
                      'map': has_map, 'grid': has_grid, 'note': reason}
            if self.session.get('replay_title'):
                report.update(replay_title=self.session['replay_title'],
                              replay_duration_s=self.session['replay_duration_s'])
            if self.session.get('radar_standby'):
                report['radar_standby'] = self.session['radar_standby']
            if self.session.get('interrupted_signals'):
                report['interrupted_signals'] = self.session['interrupted_signals']
            if has_map:
                report['map_preview'] = json.loads((folder/'map-stats.json').read_text())
            (folder/'scan.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
            archive = folder/'scan.zip'
            databases = sorted(bag.glob('*.db3'))
            for db in databases:
                with closing(sqlite3.connect(db)) as conn:
                    if conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                        raise RuntimeError('录包数据库仍在使用，原始文件保留在树莓派')
            package_files = [(path, 'bag/'+path.name) for path in [*databases, bag/'metadata.yaml']]
            package_files.append((folder/'scan.json', 'scan.json'))
            if has_map:
                package_files.extend((folder/name, name) for name in ('map.pcd', 'trajectory.csv'))
            if has_grid:
                package_files.extend((folder/name, name) for name in GRID_FILES)
            if free_bytes() < MIN_FREE // 4 + sum(path.stat().st_size for path, _ in package_files):
                raise RuntimeError('空间不足以打包，原始录包保留在树莓派')
            with ZipFile(stage, 'w', ZIP_STORED, allowZip64=True) as z:
                for path, name in package_files:
                    z.write(path, name)
            with stage.open('rb') as stream:
                os.fsync(stream.fileno())
            stage.replace(archive)
            fsync_directory(folder)
            self.mark_ready(archive, has_map, counts, reason, has_grid)
        except (RuntimeError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
            try:
                stage.unlink(missing_ok=True)
            except OSError as cleanup_error:
                print(f'Could not remove partial ZIP for {folder.name}: {cleanup_error}', flush=True)
            self.set(state='failed', detail=str(exc) if isinstance(exc, RuntimeError)
                     else '打包失败，原始文件保留在树莓派')


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        if code == 206:
            size = self.download_range
        if self.path != '/status' or str(code) != '200':
            super().log_request(code, size)

    def reply(self, value, code=200):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        try:
            if self.headers.get('X-T100-App') != 'scan':
                self.reply({'error':'请从 T100 App 发起操作'}, 403)
                return
            if self.path == '/start':
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 128:
                    raise ValueError('无效请求')
                source = json.loads(self.rfile.read(size)).get('source')
                self.reply(self.server.capture.start(source))
            elif self.path == '/stop':
                self.reply(self.server.capture.end())
            elif self.path == '/recordings/delete':
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 65536:
                    raise ValueError('无效请求')
                self.reply(self.server.capture.delete_recordings(json.loads(self.rfile.read(size)).get('ids')))
            else:
                self.reply({'error':'未知操作'}, 404)
        except BlockingIOError as exc:
            self.reply({'error':str(exc)}, 409)
        except (ValueError, AttributeError) as exc:
            self.reply({'error':str(exc)}, 400)

    def do_GET(self):
        if self.path == '/status':
            self.reply(self.server.capture.public())
            return
        if self.path == '/replays':
            self.reply({'replays': self.server.capture.replay_menu()})
            return
        if self.path == '/recordings':
            self.reply({'recordings': self.server.capture.recordings()})
            return
        grid = re.fullmatch(r'/grid/(' + ID.pattern + r')\.png', self.path)
        if grid:
            path = self.server.capture.grid_path(grid.group(1))
            try:
                if not path or path.is_symlink():
                    raise FileNotFoundError()
                data = path.read_bytes()
            except FileNotFoundError:
                self.reply({'error':'本次扫描暂无二维图'}, 404)
                return
            geometry = self.grid_geometry(grid.group(1), path, data)
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            if geometry is not None:
                self.send_header('X-T100-Grid-Geometry', geometry)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        view = re.fullmatch(r'/view/(' + ID.pattern + ')', self.path)
        if view:
            self.do_saved_view(view.group(1))
            return
        match = re.fullmatch(r'/download/(' + ID.pattern + ')', self.path)
        file = archive_path(match.group(1)) if match else None
        if not file or file.is_symlink():
            self.reply({'error':'录包尚未就绪'}, 404)
            return
        if self.headers.get('X-T100-App') != 'scan':
            self.reply({'error':'请从 T100 App 下载'}, 403)
            return
        if not self.server.capture.transfer_allowed():
            self.reply({'error':'正在扫描或保存，录包会在完成后继续下载'}, 409)
            return
        try:
            stream = file.open('rb')
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            self.reply({'error':'录包尚未就绪'}, 404)
            return
        with stream:
            size = os.fstat(stream.fileno()).st_size
            etag = archive_etag(file, size)
            requested = self.headers.get('Range')
            validator = self.headers.get('If-Range')
            span = None
            if requested and (validator is None or validator == etag):
                try:
                    span = archive_byte_span(requested, size)
                except ValueError:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
            start, stop = span if span is not None else (0, size)
            stream.seek(start)
            remaining = stop - start
            self.download_range = f'bytes {start}-{stop-1}/{size}' if span is not None else None
            self.send_response(206 if span is not None else 200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Accept-Ranges', 'bytes')
            if etag is not None:
                self.send_header('ETag', etag)
            if self.download_range is not None:
                self.send_header('Content-Range', self.download_range)
            self.send_header('Content-Length', str(remaining))
            self.end_headers()
            try:
                while remaining and self.server.capture.transfer_allowed():
                    chunk = stream.read(min(remaining, 128*1024))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def grid_geometry(self, scan_id, path, png):
        # The live renderer embeds the extent of each cropped PNG immediately after IHDR.
        # Reading a separate sidecar here could pair consecutive frames with different origins.
        try:
            if png[37:41] == b'tEXt':
                length = int.from_bytes(png[33:37], 'big')
                if length > 0 and length <= 1024:
                    key, _, value = png[41:41 + length].partition(b'\0')
                    if key == b'T100-Grid':
                        report = json.loads(value)
                        if report.get('frame') == 'live-z-up':
                            return self.grid_header(scan_id, report)
            if path.parent == SCANS / scan_id:
                state = self.server.capture.public()
                if state.get('id') == scan_id and state['state'] == 'ready':
                    report = json.loads((path.parent / 'grid.json').read_text())
                    if report['frame'] == 'map' and report['scan_id'] == scan_id:
                        return self.grid_header(scan_id, report)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # Older recordings can still display their standalone PNG.

    @staticmethod
    def grid_header(scan_id, report):
        geometry = {key: report[key] for key in ('frame', 'grid_origin', 'shape_rows_cols', 'resolution_m')}
        geometry['scan_id'] = scan_id
        return json.dumps(geometry, allow_nan=False, separators=(',', ':'))

    def do_saved_view(self, scan_id):
        if self.headers.get('X-T100-App') != 'scan':
            self.reply({'error':'请从 T100 App 查看'}, 403)
            return
        state = self.server.capture.public()
        if state.get('id') != scan_id or state['state'] != 'ready' or not state.get('map'):
            self.reply({'error':'保存地图尚未就绪'}, 404)
            return
        from saved_view import saved_view

        try:
            buffers = saved_view(SCANS/scan_id/'scan.zip', state['sha256'],
                                 intensity=self.headers.get('X-T100-Preview') == 'xyzi')
        except (OSError, BadZipFile, ValueError, KeyError) as exc:
            print(f'Unable to read saved view for {scan_id}: {exc}', flush=True)
            self.reply({'error':'无法读取保存地图'}, 500)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Length', str(sum(map(len,buffers))))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            for part in buffers:
                data = memoryview(part)
                for offset in range(0, len(data), 128*1024):
                    if not self.server.capture.transfer_allowed():
                        return
                    self.wfile.write(data[offset:offset+128*1024])
        except (BrokenPipeError, ConnectionResetError):
            pass


def serve():
    from stream_health import StreamHealth

    with ThreadingHTTPServer(('10.42.75.1',31882), Handler) as server:
        with StreamHealth((TOPICS[0], TOPICS[1], TOPICS[3])) as health:
            server.daemon_threads = True
            server.capture = Capture(health)

            def shutdown(_signal, _frame):
                raise KeyboardInterrupt

            signal.signal(signal.SIGTERM, shutdown)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                server.capture.end()
                if server.capture.worker:
                    server.capture.worker.join()


if __name__ == '__main__':
    serve()
