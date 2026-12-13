"""Map a ROS 2 Livox recording without enabling the physical LiDAR."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import tempfile
from zipfile import ZipFile

import yaml


REGISTRY = Path.home() / 't100-replay' / 'external-replays'
REQUIRED = {'/livox/lidar': 'livox_ros_driver2/msg/CustomMsg', '/livox/imu': 'sensor_msgs/msg/Imu'}


def identifier(bag):
    return 'external-' + sha256(os.fsencode(bag)).hexdigest()[:16]


def fingerprint(bag, names):
    version = {}
    for name in names:
        path = bag / name
        if Path(name).name != name or path.is_symlink() or not path.is_file():
            raise ValueError('录包分片缺失或不在录包目录内')
        info = path.stat()
        version[name] = [info.st_size, info.st_mtime_ns]
    return version


def inspect_bag(bag, seconds=None, title=None):
    """Validate once at registration. The phone menu only checks for changes."""
    try:
        data = yaml.safe_load((bag/'metadata.yaml').read_text())['rosbag2_bagfile_information']
        duration = math.ceil(int(data['duration']['nanoseconds']) / 1e9)
        names = data['relative_file_paths']
        topics = {item['topic_metadata']['name']: item for item in data['topics_with_message_count']}
        if (data['storage_identifier'] != 'sqlite3' or duration <= 0 or not names
                or not all(name.endswith('.db3') for name in names) or len(set(names)) != len(names)):
            raise ValueError('需要 ROS 2 SQLite3 格式的未压缩录包')
        for topic, kind in REQUIRED.items():
            if (topic not in topics or topics[topic]['topic_metadata']['type'] != kind
                    or topics[topic]['message_count'] <= 0):
                raise ValueError(f'录包需要包含 {topic}，消息类型为 {kind}')
    except (KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
        raise ValueError('无法读取录包 metadata.yaml') from exc
    files = fingerprint(bag, ['metadata.yaml', *names])
    counts = dict.fromkeys(REQUIRED, 0)
    for name in names:
        with closing(sqlite3.connect((bag/name).as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            for key, topic, kind, fmt in db.execute('SELECT id, name, type, serialization_format FROM topics'):
                if topic in REQUIRED:
                    if kind != REQUIRED[topic] or fmt != 'cdr':
                        raise ValueError(f'分片中的 {topic} 类型或序列化方式不匹配')
                    counts[topic] += db.execute('SELECT COUNT(*) FROM messages WHERE topic_id=?',
                                                (key,)).fetchone()[0]
    if any(counts[t] != topics[t]['message_count'] for t in REQUIRED):
        raise ValueError('分片消息数与 metadata.yaml 不符，请检查录包是否完整')
    if seconds is not None and seconds < 1:
        raise ValueError('回放时长必须为正数')
    return dict(bag=str(bag), title=title or bag.name, seconds=min(seconds or duration, duration),
                files=files)


def register(entry):
    REGISTRY.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = identifier(entry['bag'])
    with tempfile.NamedTemporaryFile(mode='w', dir=REGISTRY, delete=False) as f:
        json.dump(entry, f, ensure_ascii=False)
    Path(f.name).replace(REGISTRY / (key + '.json'))
    return key


def registered_replays():
    """Only metadata registered locally on the Pi is eligible for /start."""
    choices = {}
    for path in sorted(REGISTRY.glob('external-*.json')):
        try:
            item = json.loads(path.read_text())
            bag = Path(item['bag'])
            if (identifier(bag) == path.stem and item['files']
                    and fingerprint(bag, item['files']) == item['files']):
                choices[path.stem] = (item['title'], bag, item['seconds'])
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return choices


def run_offline(entry, output):
    # This command runs in its own process. Point Capture at an empty private
    # directory before construction, so even its recovery code cannot touch live scans.
    import capture
    output = output.resolve()
    if (output == capture.SCANS.resolve() or capture.SCANS.resolve() in output.parents
            or output == Path(entry['bag']) or Path(entry['bag']) in output.parents):
        raise ValueError('请另选独立的输出目录，不能写入服务扫描目录或原始录包')
    output.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError('离线输出目录必须为空')
    os.environ.update(ROS_DOMAIN_ID='76', ROS_LOCALHOST_ONLY='1')
    capture.SCANS = output
    capture.REPLAYS['offline'] = capture.Replay(entry['title'], Path(entry['bag']), entry['seconds'])
    session = capture.Capture()
    state = session.start('offline')
    folder = output / state['id']
    print(f'FAST-LIO 运行目录 {folder}', flush=True)
    last = None
    try:
        while session.worker.is_alive():
            state = session.public()
            if state['detail'] != last:
                last = state['detail']
                print(last, flush=True)
            session.worker.join(1)
    except KeyboardInterrupt:
        session.end()
        session.worker.join()
        raise
    state = session.public()
    if state['state'] != 'ready' or not state.get('map') or not state.get('grid'):
        raise RuntimeError(state['detail'] + f'，请查看 {folder} 中的日志')
    archive = folder / 'scan.zip'
    with ZipFile(archive) as z:
        report = json.loads(z.read('scan.json'))
        if report.get('note') or report['map_preview']['frame']['z_axis'] != 'up':
            raise RuntimeError(report.get('note') or '地图未完成重力对齐')
    return archive


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('bag', type=Path, help='包含 metadata.yaml 和 .db3 分片的目录')
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--output', type=Path, help='在独立域 76 运行，指定一个空目录')
    mode.add_argument('--register', action='store_true', help='添加到手机回放菜单')
    mode.add_argument('--unregister', action='store_true', help='从手机回放菜单移除')
    ap.add_argument('--title', help='手机回放菜单标题')
    ap.add_argument('--seconds', type=int, help='只处理开头若干秒，默认整包')
    args = ap.parse_args()
    bag = args.bag.expanduser().resolve()
    try:
        if args.unregister:
            (REGISTRY / (identifier(bag) + '.json')).unlink(missing_ok=True)
            return
        entry = inspect_bag(bag, args.seconds, args.title)
        if args.register:
            print(register(entry))
        else:
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            print(run_offline(entry, args.output.expanduser().resolve()))
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        ap.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
