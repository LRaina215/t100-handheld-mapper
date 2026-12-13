"""Read only the three ROS 2 CDR message types needed for T100 offline mapping.

Open the copied SQLite files directly. A bag's metadata and storage plugins
cannot introduce filesystem paths outside the private upload directory.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import struct
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT / "pi", ROOT / "tools/octomap"):
    if directory.is_dir():
        sys.path.insert(0, str(directory))
import gravity_frame
from scan_input import CLOUD, ODOM, sensor_origin

IMU = "/livox/imu"
TYPES = {
    IMU: "sensor_msgs/msg/Imu",
    ODOM: "nav_msgs/msg/Odometry",
    CLOUD: "sensor_msgs/msg/PointCloud2",
}


def seconds(ns):
    return ns // 1_000_000_000 + (ns % 1_000_000_000) * 1e-9


class Message:
    """Little-endian ROS 2 CDR. Alignment starts after the 4-byte encapsulation."""

    def __init__(self, data):
        if data[:2] != b"\x00\x01":
            raise ValueError("当前只支持 ROS 2 小端 CDR 录包")
        self.buf = memoryview(data)[4:]
        self.offset = 0
        sec, ns = self.take("iI")
        if ns >= 1_000_000_000:
            raise ValueError("无效的 ROS 时间戳")
        self.stamp = sec * 1_000_000_000 + ns
        self.frame = self.string()

    def take(self, fmt, alignment=4):
        self.offset += -self.offset % alignment
        values = struct.unpack_from("<" + fmt, self.buf, self.offset)
        self.offset += struct.calcsize("<" + fmt)
        return values

    def string(self):
        (n,) = self.take("I")
        self.offset += n
        if (
            not 1 <= n <= 4096
            or self.offset > len(self.buf)
            or self.buf[self.offset - 1]
        ):
            raise ValueError("录包消息中的字符串无效")
        return bytes(self.buf[self.offset - n : self.offset - 1]).decode("utf-8")

    def odometry(self):
        if self.frame != "camera_init" or self.string() != "body":
            raise ValueError("里程计的坐标系应为 camera_init ← body")
        return np.array(self.take("7d", 8))

    def imu(self):
        # orientation + covariance, angular velocity + covariance, acceleration
        values = self.take("28d", 8)
        return (seconds(self.stamp), *values[25:28], *values[13:16])

    def cloud(self):
        if self.frame != "camera_init":
            raise ValueError("配准点云的坐标系应为 camera_init")
        height, width, count = self.take("III")
        if count > 128:
            raise ValueError("点云字段过多")
        fields = {}
        for _ in range(count):
            name = self.string()
            offset, code = self.take("IB")
            (size,) = self.take("I")
            fields[name] = offset, code, size
        (big,) = self.take("B", 1)
        stride, row, length = self.take("III")
        if (
            not stride
            or row < stride * width
            or height * row != length
            or self.offset + length >= len(self.buf)
        ):
            raise ValueError("录包配准点云长度不符")
        if not height or not width:
            return np.empty((0, 4), np.float32)
        columns = []
        for key in ("x", "y", "z", "intensity"):
            if key == "intensity" and key not in fields:
                columns.append(np.zeros((height, width), np.float32))
                continue
            offset, kind, n = fields.get(key, (0, 0, 0))
            if n != 1 or kind != 7 or offset + 4 > stride:
                raise ValueError(f"配准点云缺少浮点字段 {key}")
            columns.append(
                np.ndarray(
                    (height, width),
                    dtype=">f4" if big else "<f4",
                    buffer=self.buf,
                    offset=self.offset + offset,
                    strides=(row, stride),
                )
            )
        pts = np.stack(columns, axis=-1).reshape(-1, 4)
        return pts[np.isfinite(pts[:, :3]).all(axis=1)]


def messages(work, topic):
    """Read present SQLite segments in sequence, never follow metadata paths."""
    for db in sorted((Path(work) / "bag").glob("*.db3")):
        with closing(
            sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as con:
            con.execute("PRAGMA trusted_schema=OFF")
            for key, kind, fmt in con.execute(
                "SELECT id, type, serialization_format FROM topics WHERE name=?",
                (topic,),
            ):
                if kind != TYPES[topic] or fmt != "cdr":
                    raise ValueError(f"录包里的 {topic} 类型不是 {TYPES[topic]} CDR")
                query = "SELECT data FROM messages WHERE topic_id=? ORDER BY timestamp"
                for (raw,) in con.execute(query, (key,)):
                    yield Message(raw)


def poses(work):
    stamps, rows = [], []
    for msg in messages(work, ODOM):
        if stamps and msg.stamp <= stamps[-1]:
            raise ValueError("里程计时间戳重复或未递增")
        stamps.append(msg.stamp)
        rows.append(msg.odometry())
    if not stamps:
        raise ValueError("录包中找不到 /Odometry")
    return stamps, np.column_stack((seconds(np.array(stamps)), np.array(rows)))


def level(work, trajectory):
    """Use the Pi's measured acceleration and motion compensation on legacy bags."""
    quiet, moving, samples = [], [], []
    for msg in messages(work, IMU):
        sample = msg.imu()
        if not trajectory[0, 0] <= sample[0] <= trajectory[-1, 0]:
            continue
        if samples and sample[0] - samples[0][0] >= 2.0:
            gravity_frame.measure_window(samples, trajectory, quiet, moving)
            samples = []
            if len(quiet) >= 8 and gravity_frame.consensus(quiet, 3, 1.5):
                break
        samples.append(sample)
    gravity_frame.measure_window(samples, trajectory, quiet, moving)
    for method, values, count, spread in [
        ("quiet_imu", quiet, 1, 1.5),
        ("motion_compensated_imu", moving, 3, 2.0),
    ]:
        result = gravity_frame.consensus(values, count, spread)
        if result is None:
            continue
        up, accepted = result
        q = gravity_frame.up_to_z(up)
        transform = np.eye(4)
        transform[:3, :3] = gravity_frame.apply_quaternion(q, np.eye(3)).T
        return dict(
            source_frame="camera_init",
            target_frame="map",
            z_axis="up",
            T_map_from_camera_init=transform.tolist(),
            quaternion_xyzw=q.tolist(),
            up_in_camera_init=up.tolist(),
            method=method,
            accepted_windows=accepted,
        )
    raise ValueError("录包没有足够的 IMU 与位姿数据，无法还原旧地图的竖直方向")


def registered(work, transform, expected=0, stride=1):
    rot, shift = transform[:3, :3], transform[:3, 3]
    stamps, rows = poses(work)
    origins = {
        stamp: rot @ sensor_origin(row[1:4], row[4:8]) + shift
        for stamp, row in zip(stamps, rows)
    }
    last = None
    count = 0
    for msg in messages(work, CLOUD):
        if msg.stamp not in origins or last is not None and msg.stamp <= last:
            raise ValueError("配准点云与位姿未逐帧配对或时间戳不递增")
        count += 1
        last = msg.stamp
        if (count - 1) % stride:
            continue
        cloud = msg.cloud().astype(np.float64)
        cloud[:, :3] = cloud[:, :3] @ rot.T + shift
        yield seconds(msg.stamp), origins[msg.stamp], cloud
    if not count or expected and count != expected:
        raise ValueError(f"录包中的 /cloud_registered 数量异常，实际 {count} 帧")
