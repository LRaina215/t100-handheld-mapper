"""Read T100 scan returns and their moving sensor origins in the exported map frame."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np

# FAST-LIO2 extrinsic_T for this project's fixed Agras T100 calibration, in metres.
LIDAR_IN_BODY = np.array([-0.011, -0.02329, 0.04412])
CLOUD = '/cloud_registered'
ODOM = '/Odometry'


def map_frame(stats):
    frame = stats.get('frame', {})
    if (frame.get('source_frame'), frame.get('target_frame'), frame.get('z_axis')) != (
            'camera_init', 'map', 'up'):
        raise ValueError('缺少 camera_init 到 +Z 朝上 map 的调平记录，请提供本次调平导出的元数据')
    transform = np.asarray(frame.get('T_map_from_camera_init'), dtype=np.float64)
    if transform.shape != (4, 4) or not np.isfinite(transform).all():
        raise ValueError('调平元数据中的变换矩阵无效')
    rot = transform[:3, :3]
    if not (np.allclose(rot.T @ rot, np.eye(3), atol=1e-6)
            and np.isclose(np.linalg.det(rot), 1, atol=1e-6)
            and np.allclose(transform[3], [0, 0, 0, 1], atol=1e-8)):
        raise ValueError('调平矩阵必须是右手系刚体变换')
    return transform


def sensor_origin(position, quat):
    if not (np.isfinite(position).all() and abs(np.linalg.norm(quat) - 1) < .001):
        raise ValueError('雷达位姿位置或四元数无效')
    # Rotate the optical origin about the IMU origin by the body's xyzw quaternion.
    q = quat / np.linalg.norm(quat)
    cross = np.cross(q[:3], LIDAR_IN_BODY)
    return position + LIDAR_IN_BODY + 2 * (q[3] * cross + np.cross(q[:3], cross))


def stamp_ns(header):
    return header.stamp.sec * 1_000_000_000 + header.stamp.nanosec


def cloud_xyz(msg):
    fields = {f.name: f for f in msg.fields}
    axes = [fields.get(n) for n in ('x', 'y', 'z')]
    if any(f is None or f.datatype != 7 or f.count != 1 for f in axes):
        raise ValueError('配准点云缺少 float32 的 x、y、z 字段')
    if (msg.row_step < msg.width * msg.point_step or len(msg.data) != msg.height * msg.row_step
            or any(f.offset + 4 > msg.point_step for f in axes)):
        raise ValueError('PointCloud2 的尺寸、步长或字段偏移无效')
    dtype = np.dtype({'names': ['x', 'y', 'z'], 'offsets': [f.offset for f in axes],
                      'formats': ['>f4' if msg.is_bigendian else '<f4'] * 3, 'itemsize': msg.point_step})
    points = np.ndarray((msg.height, msg.width), buffer=msg.data, dtype=dtype,
                        strides=(msg.row_step, msg.point_step))
    xyz = np.stack([points[n] for n in dtype.names], axis=-1).reshape(-1, 3)
    return xyz[np.isfinite(xyz).all(axis=1)]


def bag_frames(bag, transform, counts):
    from rosbags.rosbag2 import Reader
    from rosbags.typesys import Stores, get_typestore

    store = get_typestore(Stores.ROS2_JAZZY)
    rot, shift = transform[:3, :3], transform[:3, 3]
    with Reader(bag) as reader:
        topics = {}
        for name, msgtype in ((ODOM, 'nav_msgs/msg/Odometry'), (CLOUD, 'sensor_msgs/msg/PointCloud2')):
            links = [conn for conn in reader.connections if conn.topic == name]
            if not links or any(conn.msgtype != msgtype for conn in links):
                raise ValueError(f'录包缺少 {name} 或其消息类型与 {msgtype} 不符')
            if name in counts and sum(conn.msgcount for conn in links) != counts[name]:
                raise ValueError(f'{name} 消息数与 scan.json 不符，请使用同次实扫的录包与元数据')
            topics[name] = links
        origins = {}
        for conn, _, raw in reader.messages(connections=topics[ODOM]):
            odom = store.deserialize_cdr(raw, conn.msgtype)
            if odom.header.frame_id != 'camera_init' or odom.child_frame_id != 'body':
                raise ValueError('实扫里程计的坐标系应为 camera_init ← body')
            p, q = odom.pose.pose.position, odom.pose.pose.orientation
            origin = sensor_origin(np.array([p.x, p.y, p.z]), np.array([q.x, q.y, q.z, q.w]))
            stamp = stamp_ns(odom.header)
            if stamp in origins:
                raise ValueError('录包中出现重复的里程计时间戳')
            origins[stamp] = rot @ origin + shift

        previous = None
        for conn, _, raw in reader.messages(connections=topics[CLOUD]):
            cloud = store.deserialize_cdr(raw, conn.msgtype)
            stamp = stamp_ns(cloud.header)
            if cloud.header.frame_id != 'camera_init':
                raise ValueError('实扫配准点云的坐标系应为 camera_init')
            if stamp not in origins or (previous is not None and stamp <= previous):
                raise ValueError(f'配准点云时间戳 {stamp} 缺少对应位姿或未按帧递增')
            previous = stamp
            yield origins[stamp], cloud_xyz(cloud) @ rot.T + shift
        if previous is None:
            raise ValueError('录包里没有配准点云消息')


def pcd_frames(folder, stats):
    pcd = folder / 'map.pcd'
    with pcd.open('rb') as f:
        header = {}
        for _ in range(40):
            line = f.readline(4096).decode('ascii').strip()
            if line == 'DATA binary':
                break
            if line.startswith('# t0 = '):
                header['t0'] = line[7:]
            if line.startswith('# FRAME '):
                header['frame'] = line[8:]
            if line and not line.startswith('#'):
                key, _, values = line.partition(' ')
                header[key] = values.strip()
        else:
            raise ValueError('需要本项目导出的 binary PCD')
        if header.get('frame') != 'map (+Z up)' or 't0' not in header:
            raise ValueError('PCD 缺少调平坐标或时间原点')
        for key, expected in [('FIELDS', 'x y z intensity t'), ('SIZE', '4 4 4 4 4'),
                              ('TYPE', 'F F F F F'), ('COUNT', '1 1 1 1 1')]:
            if header.get(key) != expected:
                raise ValueError(f'PCD 的 {key} 与实扫导出格式不符')
        t0 = float(header['t0'])
        count = int(header['POINTS'])
        if (not np.isfinite(t0) or count <= 0 or count != stats.get('points')
                or pcd.stat().st_size - f.tell() != count * 20):
            raise ValueError('PCD 时间、点数或文件长度与导出记录不符')
        data = np.fromfile(f, dtype='<f4').reshape(-1, 5)

    with (folder/'trajectory.csv').open() as f:
        if f.readline().strip() != 't,x,y,z,qx,qy,qz,qw':
            raise ValueError('轨迹 CSV 的列与实扫导出格式不符')
        poses = np.loadtxt(f, delimiter=',', ndmin=2)
    if (poses.shape[1] != 8 or len(poses) == 0 or not np.isfinite(poses).all()
            or np.any(np.diff(poses[:, 0]) <= 0) or not np.isfinite(data[:, [0, 1, 2, 4]]).all()):
        raise ValueError('实扫点云或轨迹中存在无效数据')
    order = np.argsort(data[:, 4], kind='stable')
    stamps, indices = np.unique(data[order, 4], return_index=True)
    for relative, ids in zip(stamps, np.split(order, indices[1:])):
        when = t0 + float(relative)
        right = np.searchsorted(poses[:, 0], when)
        candidates = range(max(0, right - 1), min(len(poses), right + 1))
        i = min(candidates, key=lambda k: abs(poses[k, 0] - when))
        # The PCD stores relative seconds as float32; t0 and CSV seconds have 6 decimals.
        tolerance = 2e-6 + abs(float(np.spacing(relative))) / 2
        if abs(poses[i, 0] - when) > tolerance:
            raise ValueError(f'PCD 帧 {when:.6f} 在同次导出轨迹中找不到对应位姿')
        yield sensor_origin(poses[i, 1:4], poses[i, 4:]), data[ids, :3]


@contextmanager
def scan_folder(source):
    if source.is_dir():
        yield source
        return
    with ZipFile(source) as archive, TemporaryDirectory(prefix='t100-octomap-') as tmp:
        folder = Path(tmp)
        names = archive.namelist()
        has_bag = any(n.startswith('bag/') for n in names)
        files = {'scan.json', 'map-stats.json'}
        if has_bag:
            files.add('bag/metadata.yaml')
            files.update(n for n in names if re.fullmatch(r'bag/[A-Za-z0-9_.-]+\.db3', n))
        else:
            files.update(['map.pcd', 'trajectory.csv'])
        for info in archive.infolist():
            if info.filename in files:
                dest = folder/info.filename
                dest.parent.mkdir(exist_ok=True)
                with archive.open(info) as reader, dest.open('xb') as writer:
                    shutil.copyfileobj(reader, writer, 1024 * 1024)
        if has_bag and not (folder/'bag/metadata.yaml').is_file():
            raise ValueError('ZIP 中的 ROS 录包缺少 bag/metadata.yaml')
        yield folder


@contextmanager
def open_scan(source):
    """Yield (metadata, frames). Each frame is (one lidar origin, Nx3 map endpoints) in metres."""
    source = Path(source)
    with scan_folder(source) as folder:
        report = folder/'scan.json'
        counts = {}
        if report.is_file():
            scan = json.loads(report.read_text())
            stats = scan.get('map_preview', {})
            counts = scan.get('topics', {})
            scan_id = scan.get('id')
            source_type = str(scan.get('source') or '')
            if not scan_id or (source_type not in ('live', 'offline') and not source_type.startswith('external-')):
                raise ValueError('需要有本次扫描标识和重力调平元数据的扫描包')
        elif (folder/'map-stats.json').is_file():
            stats = json.loads((folder/'map-stats.json').read_text())
            scan_id = source.stem.removesuffix('-Zup') if source.is_file() else source.name.removesuffix('-Zup')
        else:
            raise ValueError('缺少本次实扫的调平元数据 scan.json 或 map-stats.json')
        transform = map_frame(stats)
        bag = folder/'bag'
        if bag.exists():
            if not (bag/'metadata.yaml').is_file() or not any(bag.glob('*.db3')):
                raise ValueError('ROS 录包缺少 metadata.yaml 或 SQLite3 数据库')
            evidence = 'full-scans'
            frames = bag_frames(bag, transform, counts)
        else:
            evidence = 'voxel-first-returns'
            frames = pcd_frames(folder, stats)
        try:
            yield {'scan_id': scan_id, 'evidence': evidence,
                   'T_map_from_camera_init': transform.tolist()}, frames
        finally:
            frames.close()
