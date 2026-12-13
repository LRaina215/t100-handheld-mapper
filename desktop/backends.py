"""Build a new, editable map from an immutable T100 recording.

The private child ZIP contains corrected poses and returns so every 2D
algorithm reads the same geometry as the PCD, even after loop closure.
"""
from contextlib import closing
from itertools import chain
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from rosbags.rosbag2 import Writer
from scipy.spatial.transform import Rotation

if __package__:
    from . import scan_bag, scanio
else:
    import scan_bag
    import scanio

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT / 'tools/loop', ROOT / 'tools/offline'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
import refine
from bag_to_pcd import voxel_unique, write_pcd
from ground import GroundEstimator, from_cloud
from scan_input import CLOUD, ODOM, LIDAR_IN_BODY, map_frame, sensor_origin


def _state(work):
    meta = scanio._json(work / scanio.REPORT)
    if not meta.get('can_rebuild'):
        raise ValueError('需要包含原始录包的扫描 ZIP')
    return meta, map_frame({'frame': meta['alignment']})


def _track(work, level):
    stamps, rows = scan_bag.poses(work)
    if len(stamps) < 2 or not np.isfinite(rows).all():
        raise ValueError('录包缺少有效位姿')
    xyz = rows[:, 1:4] @ level[:3, :3].T + level[:3, 3]
    rot = Rotation.from_matrix(level[:3, :3]) * Rotation.from_quat(rows[:, 4:])
    time = (np.asarray(stamps) - stamps[0]) * 1e-9
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(xyz, axis=0), axis=1))]
    return stamps, time, xyz, rot, arc


def candidates(work):
    """Suggest pairs in seconds from the first pose, without reading point data."""
    work = Path(work)
    _, level = _state(work)
    _, time, xyz, _, arc = _track(work, level)
    return [dict(first=round(float(time[i]), 2), revisit=round(float(time[j]), 2),
                 distance=round(float(d), 2))
            for i, j, d in refine.candidate_pairs(time, arc, xyz)]


def _clouds(work, level, index, selected=None):
    previous = -1
    for msg in scan_bag.messages(work, CLOUD):
        i = index.get(msg.stamp)
        if i is None or i <= previous:
            raise ValueError('点云与位姿未逐帧配对或时间戳不递增')
        previous = i
        if selected is not None and i not in selected:
            continue
        data = msg.cloud()
        data[:, :3] = data[:, :3] @ level[:3, :3].T + level[:3, 3]
        yield i, data


def _loop(work, level, track, pairs, report, progress):
    stamps, time, xyz, rot, arc = track
    # The picker offers eight suggestions plus one manually entered pair.
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 9:
        raise ValueError('请选择重访位置或手动填写一组时间')
    chosen = []
    for pair in pairs:
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2
                or any(type(t) not in (int, float) for t in pair)):
            raise ValueError('每组回访需要两个时间，单位为秒')
        a, b = pair
        if not (0 <= a < b <= time[-1] + .006 and b - a > 2):
            raise ValueError('回访时间须在轨迹范围内，前后相隔超过 2 秒')
        i, j = (int(np.argmin(abs(time - t))) for t in pair)
        if i == j or arc[j] - arc[i] < .5:
            raise ValueError('两次观测之间没有足够的移动，保留原图')
        if (i, j) not in chosen:
            chosen.append((i, j))
    progress('用两组独立激光帧核对回访位置')
    index = {stamp: i for i, stamp in enumerate(stamps)}
    loops, fits = refine.measure_pairs(work, level, index, time, xyz, chosen, read_frames=_clouds)
    if not loops:
        reasons = '，'.join(dict.fromkeys(f['reason'] for f in fits))
        raise ValueError(f'回环未通过配准核对，保留原图。{reasons}')
    progress('根据回环约束优化整段轨迹')
    shifts = refine.graph(time, arc, xyz, loops)
    delta = Rotation.from_rotvec(shifts[:, 3:] * [0., 0., 1.])
    positions = xyz + shifts[:, :3]
    orientations = (delta * rot).as_quat()
    report.update(pairs=fits, accepted_loops=len(loops),
                  max_trajectory_shift_m=float(np.linalg.norm(shifts[:, :3], axis=1).max()))
    matrices = delta.as_matrix()
    for i, data in _clouds(work, level, index):
        data[:, :3] = (data[:, :3] - xyz[i]) @ matrices[i].T + positions[i]
        yield stamps[i], positions[i], orientations[i], data


def _raw_lidar(work):
    # Never let archive metadata choose a ROS storage plugin or an input path.
    for db in sorted((work / 'bag').glob('*.db3')):
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro&immutable=1', uri=True)) as con:
            con.execute('PRAGMA trusted_schema=OFF')
            for key, kind, fmt in con.execute(
                    "SELECT id,type,serialization_format FROM topics WHERE name='/livox/lidar'"):
                if (kind, fmt) != ('livox_ros_driver2/msg/CustomMsg', 'cdr'):
                    raise ValueError('KISS-ICP 需要 Livox CustomMsg 格式的雷达帧')
                for (data,) in con.execute(
                        'SELECT data FROM messages WHERE topic_id=? ORDER BY timestamp', (key,)):
                    yield data


def _sweeps(frames):
    """Accumulate short Livox packets to ~100 ms for sufficient scan overlap."""
    pending = []
    for segment, end, raw in frames:
        if segment:
            raise ValueError('激光帧间隔超过 0.5 秒，不能把独立轨迹直接拼为一张地图')
        start = end - int(raw['stamp'].max()) * 1e-9
        if not pending:
            first = start
        else:
            raw = raw.copy()
            raw['stamp'] += round((start-first) * 1e9)
        pending.append(raw)
        if end - first >= .095:
            yield 0, end, pending[0] if len(pending) == 1 else np.concatenate(pending)
            pending = []
    if pending:
        yield 0, end, np.concatenate(pending)


def _kiss(work, track, report, progress):
    import rebuild_map

    stamps, time, xyz, rot, _ = track
    progress('从原始激光帧运行 KISS-ICP')

    # KISS poses describe the optical origin, while the track describes the
    # IMU body. Match one shared timestamp and preserve the Pi's gravity frame.
    # Initial raw frames precede the first FAST-LIO pose during IMU warm-up.
    def poses():
        sweeps = _sweeps(rebuild_map.decode_frames(_raw_lidar(work), []))
        for _, end, frame, pose in rebuild_map.register_frames(sweeps, 'handheld'):
            if pose is not None:
                yield round(end * 1e9), frame, pose

    prefix = []
    stream = poses()
    for stamp, frame, pose in stream:
        offset = (stamp - stamps[0]) * 1e-9
        if offset < -.5:
            continue
        prefix.append((stamp, frame, pose))
        if offset < -.005:
            continue
        i = int(np.argmin(abs(time - offset)))
        if abs(time[i] - offset) > .005:
            raise ValueError('原始激光帧与调平轨迹没有共同的时间戳，无法统一坐标')
        rotation = rot[i].as_matrix() @ pose[:3, :3].T
        shift = sensor_origin(xyz[i], rot[i].as_quat()) - rotation @ pose[:3, 3]
        report.update(anchor_stamp_ns=stamp, pose_stamp_ns=stamps[i],
                      profile='handheld', intensity_preserved=False)
        break
    else:
        raise ValueError('找不到与轨迹对应的 /livox/lidar 原始激光帧')
    for stamp, frame, pose in chain(prefix, stream):
        orientation = rotation @ pose[:3, :3]
        origin = rotation @ pose[:3, 3] + shift
        body = origin - orientation @ LIDAR_IN_BODY
        data = np.zeros((len(frame), 4), dtype=np.float32)
        data[:, :3] = frame @ orientation.T + origin
        yield stamp, body, Rotation.from_matrix(orientation).as_quat(), data


def _registered_writer(bag, level):
    """Encode corrected pairs in camera_init so the loader levels them exactly once."""
    store = refine.STORE
    types = store.types
    def geo(cls):
        return types['geometry_msgs/msg/' + cls]
    zero = geo('Vector3')(0., 0., 0.)
    cov = np.zeros(36, np.float64)
    twist = geo('TwistWithCovariance')(geo('Twist')(zero, zero), cov)
    fields = [types['sensor_msgs/msg/PointField'](name, i * 4, 7, 1)
              for i, name in enumerate(('x', 'y', 'z', 'intensity'))]
    odom = bag.add_connection(ODOM, scan_bag.TYPES[ODOM], typestore=store)
    cloud = bag.add_connection(CLOUD, scan_bag.TYPES[CLOUD], typestore=store)
    rot, shift = level[:3, :3], level[:3, 3]
    inverse = Rotation.from_matrix(rot.T)

    def write(stamp, xyz, quat, data):
        clock = types['builtin_interfaces/msg/Time'](*divmod(stamp, 1_000_000_000))
        header = types['std_msgs/msg/Header'](clock, 'camera_init')
        point = geo('Point')(*((xyz - shift) @ rot))
        heading = geo('Quaternion')(*(inverse * Rotation.from_quat(quat)).as_quat())
        pose = geo('PoseWithCovariance')(geo('Pose')(point, heading), cov)
        msg = types[odom.msgtype](header, 'body', pose, twist)
        bag.write(odom, stamp, store.serialize_cdr(msg, odom.msgtype))
        raw = np.ascontiguousarray(data, dtype='<f4').copy()
        raw[:, :3] = (data[:, :3] - shift) @ rot
        msg = types[cloud.msgtype](header, 1, len(raw), fields, False, 16, 16 * len(raw),
                                   raw.view(np.uint8).ravel(), True)
        bag.write(cloud, stamp, store.serialize_cdr(msg, cloud.msgtype))
    return write


def _build(folder, frames, meta, level, voxel, report, progress):
    estimator = GroundEstimator()
    poses, chunks = [], []
    pending = 0
    with Writer(folder / 'bag', version=9) as bag:
        write = _registered_writer(bag, level)
        for i, (stamp, body, quat, data) in enumerate(frames, 1):
            if i == 1:
                start = stamp
            if i == 1 or i % 50 == 0:
                progress(f'同步重建点云和轨迹，已处理 {i} 帧')
            poses.append((scan_bag.seconds(stamp), *body, *quat))
            write(stamp, body, quat, data)
            if i % 5 == 1:
                estimator.observe(sensor_origin(body, quat), data[:, :3])
            records = np.empty((len(data), 5), np.float32)
            records[:, :4] = data
            records[:, 4] = (stamp - start) * 1e-9
            chunks.append(records)
            pending += len(data)
            if pending >= 2_000_000:
                chunks = [voxel_unique(np.concatenate(chunks), voxel)]
                pending = 0
    if len(poses) < 2:
        raise ValueError('有效激光帧不足，保留原图')
    if report['backend'] == 'loop' and meta['frames'] and len(poses) != meta['frames']:
        raise ValueError('录包中的配准点云不完整，保留原图')
    progress('生成可编辑的点云和配套地图')
    points = voxel_unique(np.concatenate(chunks), voxel)
    write_pcd(folder / 'map.pcd', points, poses[0][0], meta['alignment'])
    np.savetxt(folder / 'trajectory.csv', poses, delimiter=',', fmt='%.9f',
               header='t,x,y,z,qx,qy,qz,qw', comments='')
    # A loop can change the height of a large part of the original trajectory.
    # Re-evaluate floor height before casting rays from the corrected origins.
    model = estimator.estimate_model()
    if model is None:
        model = from_cloud(points[:, :3], np.asarray(poses))
    if model is None:
        raise ValueError('新轨迹缺少可靠地面观测，保留原图')
    current = dict(meta, floor=model['reference'][2], ground_model=model, frames=len(poses))
    progress('从新轨迹和逐帧点云重建二维地图')
    pixels, origin, _ = scanio._ray(folder, current, meta['lo'], meta['hi'], progress)
    scanio._write_raster(folder, pixels, origin, meta['res'])
    report.update(id=meta['id'], alignment=meta['alignment'], frames=len(poses),
                  floor=current['floor'], ground_model=model, lo=meta['lo'], hi=meta['hi'],
                  voxel_m=voxel, grid_method='ray', leveled=True)
    scan = dict(id=meta['id'], source=meta.get('acquisition', ''),
                replay_title=meta.get('recording', ''), note=meta.get('note', ''),
                topics={CLOUD: len(poses), ODOM: len(poses)},
                map_preview=dict(frame=meta['alignment'], scans=len(poses),
                                 points=len(points), voxel_m=voxel))
    for filename, content in [('scan.json', scan), ('processing.json', report)]:
        (folder / filename).write_text(json.dumps(content, ensure_ascii=False, allow_nan=False),
                                       encoding='utf-8')


def run(work, target, method, pairs, progress=print):
    """Return a private import ZIP. No original files are replaced or amended."""
    if method not in ('loop', 'kiss'):
        raise ValueError('请选择回环优化或 KISS-ICP')
    work, target = Path(work), Path(target)
    meta, level = _state(work)
    stats = scanio._json(work / 'scan.json').get('map_preview', {})
    voxel = float(stats.get('voxel_m', .05))
    if not 0 < voxel <= 1:
        raise ValueError('原始点云的体素尺寸无效')
    progress('读取调平轨迹')
    track = _track(work, level)
    report = {'backend': method}
    frames = (_loop(work, level, track, pairs, report, progress) if method == 'loop'
              else _kiss(work, track, report, progress))
    archive = target / 'reconstructed.zip'
    with TemporaryDirectory(dir=target) as directory:
        folder = Path(directory)
        _build(folder, frames, meta, level, voxel, report, progress)
        with ZipFile(archive, 'x') as z:
            for path in folder.rglob('*'):
                if path.is_file() and path.suffix != '.png':
                    z.write(path, path.relative_to(folder).as_posix())
    return archive
