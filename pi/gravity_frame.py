"""Level FAST-LIO's IMU body poses and camera_init points into one Z-up map."""
from collections import deque

import numpy as np


class GravityUnavailable(ValueError):
    pass


def product(left, right):
    """Hamilton product, xyzw convention, with NumPy broadcasting."""
    a, b = left[..., :3], right[..., :3]
    w, v = left[..., 3:4], right[..., 3:4]
    return np.concatenate((w*b + v*a + np.cross(a, b),
                           w*v - (a*b).sum(axis=-1, keepdims=True)), axis=-1)


def apply_quaternion(q, xyz):
    cross = 2*np.cross(q[..., :3], xyz)
    return xyz + q[..., 3:4]*cross + np.cross(q[..., :3], cross)


def measure_window(samples, poses, quiet, moving):
    """Compare world-oriented specific force with positional acceleration."""
    if len(samples) < 24:
        return
    a = np.asarray(samples)
    t = a[:, 0]
    if (not np.isfinite(a).all() or np.any(np.diff(t) <= 0)
            or np.max(np.diff(t)) > .05 or t[-1]-t[0] < .25):
        return
    right = np.searchsorted(poses[:, 0], t).clip(1, len(poses)-1)
    low, high = poses[right-1], poses[right]
    dt = high[:, 0] - low[:, 0]
    if dt.max() > .25:
        return
    w = ((t-low[:, 0])/dt)[:, None]
    q0, q1 = low[:, 4:8], high[:, 4:8]
    q1 = np.where((q0*q1).sum(axis=1)[:, None] < 0, -q1, q1)
    q = (1-w)*q0 + w*q1
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    accel = apply_quaternion(q, a[:, 1:4])
    # Match PreviewGravity for Livox bags whose driver stores acceleration
    # in g. Keep the original IMU recording and native T100 m/s² untouched.
    if .93 < np.median(np.linalg.norm(accel, axis=1)) < 1.07:
        accel *= 9.80665
    gyro = np.linalg.norm(a[:, 4:7], axis=1)
    speeds = np.linalg.norm(high[:, 1:4]-low[:, 1:4], axis=1)/dt
    for i in range(0, len(t), 80):
        sl = slice(i, i+80)
        if t[sl][-1]-t[i] < .25:
            continue
        g = np.median(accel[sl], axis=0)
        if (9.35 < np.linalg.norm(g) < 10.25 and np.quantile(speeds[sl], .9) < .16
                and np.quantile(gyro[sl], .9) < .16
                and np.quantile(np.linalg.norm(accel[sl]-g, axis=1), .9) < .45):
            quiet.append(g)
    if t[-1]-t[0] < 1.7:
        return
    # The triangularly weighted mean acceleration equals the position second
    # difference divided by half_duration². Subtract it for moving intervals.
    mid = (t[0]+t[-1])/2
    half = (t[-1]-t[0])/2
    knots = [t[0], mid, t[-1]]
    p = np.array([np.interp(knots, poses[:, 0], poses[:, i]) for i in (1, 2, 3)])
    weights = np.maximum(0, 1-np.abs(t-mid)/half)
    area = (weights[:-1]+weights[1:]) @ np.diff(t)
    force = weights[:, None]*accel
    g = np.diff(t) @ (force[:-1]+force[1:])/area - (p[:, 0]-2*p[:, 1]+p[:, 2])/half**2
    if 9.25 < np.linalg.norm(g) < 10.35:
        moving.append(g)


def consensus(vectors, min_count, max_spread):
    if len(vectors) < min_count:
        return None
    directions = np.asarray(vectors)
    directions = directions/np.linalg.norm(directions, axis=1, keepdims=True)
    center = np.median(directions, axis=0)
    if np.linalg.norm(center) < .8:
        return None
    center /= np.linalg.norm(center)
    angles = np.rad2deg(np.arccos(np.clip(directions@center, -1., 1.)))
    good = angles <= max_spread
    if good.sum() < max(min_count, .7*len(angles)):
        return None
    up = directions[good].mean(axis=0)
    return up/np.linalg.norm(up), int(good.sum())


def estimate(bag, poses):
    from rosbag2_py import SequentialReader, StorageOptions, ConverterOptions, StorageFilter
    from rclpy.serialization import deserialize_message
    from sensor_msgs.msg import Imu

    if (len(poses) < 2 or not np.isfinite(poses).all() or np.any(np.diff(poses[:, 0]) <= 0)
            or np.any(np.abs(np.linalg.norm(poses[:, 4:8], axis=1)-1) > .01)):
        raise GravityUnavailable('有效位姿不足或时间轴异常')
    reader = SequentialReader()
    reader.open(StorageOptions(uri=str(bag), storage_id='sqlite3'), ConverterOptions('cdr','cdr'))
    reader.set_filter(StorageFilter(topics=['/livox/imu']))
    samples, quiet, moving = [], [], []
    while reader.has_next():
        _, raw, _ = reader.read_next()
        m = deserialize_message(raw, Imu)
        t = m.header.stamp.sec + m.header.stamp.nanosec*1e-9
        if t < poses[0, 0] or t > poses[-1, 0]:
            continue
        lin, ang = m.linear_acceleration, m.angular_velocity
        if samples and t-samples[0][0] >= 2.0:
            measure_window(samples, poses, quiet, moving)
            samples = []
            if len(quiet) >= 8 and consensus(quiet, 3, 1.5):
                break
        samples.append((t,lin.x,lin.y,lin.z,ang.x,ang.y,ang.z))
    measure_window(samples, poses, quiet, moving)
    # Multiple windows are preferable; a short physically quiet scan can
    # still provide a measured direction without a hardcoded pitch.
    for method, values, needed, spread in [('quiet_imu', quiet, 1, 1.5),
                                             ('motion_compensated_imu', moving, 3, 2.)]:
        result = consensus(values, needed, spread)
        if result is not None:
            return result[0], result[1], method
    raise GravityUnavailable('IMU 与轨迹缺少足够的一致观测，无法确定竖直方向')


def up_to_z(up):
    # Shortest rotation from specific-force up to +Z; in the antiparallel
    # case, rotate about the original X axis to resolve the ambiguity.
    z = np.array([0., 0., 1.])
    axis = np.cross(up, z)
    sine = np.linalg.norm(axis)
    if sine > 1e-12:
        angle = np.arctan2(sine, up[2])
        q = np.r_[axis*(np.sin(angle/2)/sine), np.cos(angle/2)]
    else:
        q = np.array([1., 0., 0., 0.]) if up[2] < 0 else np.array([0., 0., 0., 1.])
    return q


class PreviewGravity:
    """Estimate once in each FAST-LIO session using the same gravity convention as the export."""
    def __init__(self):
        self.imu = deque(maxlen=1400)
        self.poses = []
        self.moving = deque(maxlen=20)
        self.accel_scale = None

    def add_imu(self, stamp, accel, gyro):
        self.imu.append((stamp, *accel, *gyro))

    def rotation(self, stamp, position, attitude):
        if not self.imu:
            return None
        # During startup the body attitude is constant over this short window.
        samples = [s for s in self.imu if stamp - 550_000_000 <= s[0] <= stamp]
        if len(samples) >= 24 and samples[-1][0] - samples[0][0] >= 250_000_000:
            values = np.asarray(samples)
            intervals = np.diff(values[:, 0])
            magnitude = np.median(np.linalg.norm(values[:, 1:4], axis=1))
            if self.accel_scale is None:
                # Original T100 bags use m/s²; the bundled Classroom Livox driver uses g.
                if .93 < magnitude < 1.07:
                    self.accel_scale = 9.80665
                elif 9.1 < magnitude < 10.5:
                    self.accel_scale = 1.
            values[:, 1:4] *= self.accel_scale or 1.
            median = np.median(values[:, 1:4], axis=0)
            if (stamp - samples[-1][0] <= 80_000_000 and np.all(intervals > 0)
                    and intervals.max() <= 50_000_000 and 9.35 < np.linalg.norm(median) < 10.25
                    and np.max(np.linalg.norm(values[:, 4:7], axis=1)) <= .16
                    and np.quantile(np.linalg.norm(values[:, 1:4] - median, axis=1), .9) <= .45):
                up = apply_quaternion(attitude, median)
                return up_to_z(up / np.linalg.norm(up))

        # Some older bags begin in motion. Use the offline estimator's paired
        # force/position windows, retaining a few votes rather than the entire scan.
        self.poses.append((stamp * 1e-9, *position, *attitude))
        if self.poses[-1][0] - self.poses[0][0] < 2:
            return None
        start, end = self.poses[0][0], self.poses[-1][0]
        interval = np.asarray([(s[0] * 1e-9, *s[1:]) for s in self.imu if start <= s[0] * 1e-9 <= end])
        if len(interval):
            interval[:, 1:4] *= self.accel_scale or 1.
        quiet = []
        measure_window(interval, np.asarray(self.poses), quiet, self.moving)
        self.poses = self.poses[-1:]
        result = consensus(quiet, 1, 1.5) or consensus(self.moving, 3, 2.)
        return up_to_z(result[0]) if result is not None else None


def level_map(bag, pts, trajectory):
    up, count, method = estimate(bag, trajectory)
    q = up_to_z(up)
    rotation = apply_quaternion(q, np.eye(3)).T
    pts[:, :3] = pts[:, :3] @ rotation.T
    trajectory[:, 1:4] = trajectory[:, 1:4] @ rotation.T
    out_q = product(q, trajectory[:, 4:8])
    trajectory[:, 4:8] = out_q/np.linalg.norm(out_q, axis=1, keepdims=True)
    transform = np.eye(4)
    transform[:3, :3] = rotation
    return dict(source_frame='camera_init', target_frame='map', z_axis='up',
                T_map_from_camera_init=transform.tolist(), quaternion_xyzw=q.tolist(),
                up_in_camera_init=up.tolist(), method=method, accepted_windows=count)
