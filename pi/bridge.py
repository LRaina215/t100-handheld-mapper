"""Stream a bounded preview of FAST-LIO's registered map and trajectory over the Pi hotspot."""
import argparse
import math
import socket
import select
import socketserver
import struct
import threading
import time

import numpy as np

from gravity_frame import PreviewGravity, apply_quaternion, product

HEADER = struct.Struct('<4sII')
POSE = struct.Struct('<7f')
MAX_POINTS = 300_000
MAX_POSES = 24_000


# T1I1 clients receive XYZI. Silent 0.24 clients still get the original XYZ stream.
DENSE_POINTS = 1_200_000
PF = {1:'i1', 2:'u1', 3:'i2', 4:'u2', 5:'i4', 6:'u4', 7:'f4', 8:'f8'}


def cloud_points(msg):
    """Preserve measured intensity or reflectivity; NaN explicitly marks missing values."""
    fields = {f.name: f for f in msg.fields if f.datatype in PF}
    if not all(k in fields for k in 'xyz'):
        return None
    names = list('xyz')
    for field in ('intensity', 'reflectivity'):
        if field in fields:
            names.append(field)
            break
    endian = '>' if msg.is_bigendian else '<'
    dtype = np.dtype({'names': names, 'formats': [endian + PF[fields[k].datatype] for k in names],
                      'offsets': [fields[k].offset for k in names], 'itemsize': msg.point_step})
    view = np.ndarray((msg.height,msg.width), buffer=msg.data, dtype=dtype, strides=(msg.row_step,msg.point_step))
    points = np.empty((msg.height*msg.width,4),dtype='<f4')
    for i,name in enumerate(names):
        points[:,i] = view[name].ravel()
    if len(names) == 3:
        points[:,3] = np.nan
    return points[np.isfinite(points[:,:3]).all(axis=1)]


class PreviewCloud:
    def __init__(self, voxel, limit):
        self.voxel = voxel
        self.limit = limit
        self.cells = set()
        self.chunks = []
        self.revision = 0

    def add(self, points):
        """One first return per voxel, independent of intensity. Only affects preview."""
        if not len(points):
            return points
        # 21 bits per axis, matching bag_to_pcd; packing avoids a Python tuple per voxel.
        q = np.floor(points[:,:3] / self.voxel).astype(np.int64)
        keys = ((q[:,0] & 0x1fffff) << 42) | ((q[:,1] & 0x1fffff) << 21) | (q[:,2] & 0x1fffff)
        cells, first = np.unique(keys, return_index=True)
        unseen = np.fromiter((k not in self.cells for k in cells.tolist()), bool, len(cells))
        self.cells.update(cells[unseen].tolist())
        selected = points[np.sort(first[unseen])]
        if len(selected):
            self.chunks.append(selected.tobytes())
        if len(self.cells) > self.limit:
            prior = np.frombuffer(b''.join(self.chunks), dtype='<f4').reshape(-1,4)
            self.voxel *= 2
            self.cells.clear()
            self.chunks.clear()
            self.revision += 1
            self.add(prior)
        return selected


class Preview:
    def __init__(self, node):
        from geometry_msgs.msg import QuaternionStamped
        self.node = node
        self.changed = threading.Condition()
        self.generation = 0
        self.sources = {}
        self.frame = ''
        self.alignment_pub = node.create_publisher(QuaternionStamped, '/t100/preview_alignment', 10)
        self.clear()

    def clear(self):
        self.sources.clear()
        self.frame = ''
        self.gravity = PreviewGravity()
        self.alignment = None
        self.dense = PreviewCloud(.05,DENSE_POINTS)
        self.legacy = PreviewCloud(.10,MAX_POINTS)
        self.poses = []
        self.generation += 1

    def source(self, name, info, header, frame=None):
        stamp = header.stamp.sec * 1_000_000_000 + header.stamp.nanosec
        seq = info.get('publication_sequence_number')
        now = time.monotonic()
        previous = self.sources.get(name)
        gid = previous[2] if previous else None
        if not previous or gid is None or now - previous[1] > 0.8:
            topic = {'imu': '/livox/imu', 'odom': '/Odometry', 'cloud': '/cloud_registered'}[name]
            writers = self.node.get_publishers_info_by_topic(topic)
            if len(writers) == 1:
                gid = bytes(writers[0].endpoint_gid)
        if previous and ((gid and previous[2] and gid != previous[2]) or
                         (seq is not None and previous[0] is not None and seq < previous[0])
                         or stamp < previous[3] - 250_000_000):
            self.clear()
        if frame:
            if self.frame and self.frame != frame:
                self.clear()
            self.frame = frame
        self.sources[name] = (seq, now, gid, stamp)
        return stamp

    def imu(self, msg, info):
        a, w = msg.linear_acceleration, msg.angular_velocity
        with self.changed:
            stamp = self.source('imu', info, msg.header)
            if self.alignment is None:
                self.gravity.add_imu(stamp, (a.x, a.y, a.z), (w.x, w.y, w.z))

    def cloud(self, msg, info):
        points = cloud_points(msg)
        if points is None:
            return
        with self.changed:
            self.source('cloud', info, msg.header, msg.header.frame_id)
            novel = self.dense.add(points)
            self.legacy.add(novel if self.dense.voxel <= self.legacy.voxel else points)
            self.changed.notify_all()

    def pose(self, msg, info):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        values = (p.x,p.y,p.z,q.x,q.y,q.z,q.w)
        if not all(map(math.isfinite, values)) or abs(math.sqrt(sum(v*v for v in values[3:])) - 1.) > .01:
            return
        with self.changed:
            stamp = self.source('odom', info, msg.header, msg.header.frame_id)
            if self.frame == 'camera_init' and msg.child_frame_id == 'body':
                if self.alignment is None:
                    attitude = np.asarray(values[3:])
                    self.alignment = self.gravity.rotation(stamp, values[:3], attitude / np.linalg.norm(attitude))
                    if self.alignment is not None:
                        self.node.get_logger().info('实时三维预览与二维栅格已取得共同的重力基准')
                if self.alignment is not None:
                    from geometry_msgs.msg import QuaternionStamped
                    update = QuaternionStamped()
                    update.header = msg.header
                    update.quaternion.x, update.quaternion.y, update.quaternion.z, update.quaternion.w = self.alignment.tolist()
                    self.alignment_pub.publish(update)
            if len(self.poses) >= MAX_POSES:
                self.poses = self.poses[::2]
                self.generation += 1
            self.poses.append(POSE.pack(*values))
            self.changed.notify_all()

    def available(self):
        # Built-in KISS examples publish in their own map frame. FAST-LIO
        # samples remain buffered until they can all be shown in one Z-up frame.
        return self.frame != 'camera_init' or self.alignment is not None


def aligned_payload(xyz, path, alignment, stride=3):
    if alignment is None:
        return xyz, path
    rotation = apply_quaternion(alignment, np.eye(3)).T
    if xyz:
        points = np.frombuffer(xyz, dtype='<f4').reshape(-1, stride).copy()
        points[:, :3] = points[:, :3] @ rotation.T
        xyz = points.tobytes()
    if path:
        poses = np.frombuffer(path, dtype='<f4').reshape(-1, 7).copy()
        poses[:, :3] = poses[:, :3] @ rotation.T
        attitudes = product(alignment, poses[:, 3:])
        poses[:, 3:] = attitudes / np.linalg.norm(attitudes, axis=1, keepdims=True)
        path = poses.tobytes()
    return xyz, path


class Viewer(socketserver.BaseRequestHandler):
    def handle(self):
        state = self.server.state
        generation, points, poses = -1, 0, 0
        snapshot_pending = True
        self.request.settimeout(5)
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            extended = False
            if select.select([self.request], [], [], .35)[0]:
                extended = self.request.makefile('rb').read(4) == b'T1I1'
            def cloud():
                return state.dense if extended else state.legacy
            def revision():
                return state.generation, cloud().revision
            while True:
                with state.changed:
                    state.changed.wait_for(lambda: generation != revision() or
                                           (state.available() and (points < len(cloud().chunks) or poses < len(state.poses))),
                                           timeout=2)
                    reset = generation != revision()
                    if reset:
                        generation, points, poses = revision(), 0, 0
                        spacing_cm = round(cloud().voxel*100)
                        snapshot_pending = True
                    data, path = [], b''
                    alignment = state.alignment
                    end_snapshot = False
                    if state.available():
                        data = cloud().chunks[points:]
                        path = b''.join(state.poses[poses:])
                        points, poses = len(cloud().chunks), len(state.poses)
                        if snapshot_pending and state.frame and poses:
                            snapshot_pending = False
                            end_snapshot = True
                if reset:
                    self.request.sendall(HEADER.pack(b'T1M1',1,0))
                    if extended:
                        self.request.sendall(HEADER.pack(b'T1M1',6,spacing_cm))
                xyzi, path = aligned_payload(b''.join(data), path, alignment, stride=4)
                if xyzi:
                    payload = xyzi if extended else np.frombuffer(xyzi, '<f4').reshape(-1,4)[:,:3].tobytes()
                    self.request.sendall(HEADER.pack(b'T1M1',5 if extended else 2,len(xyzi)//16)+payload)
                if path:
                    self.request.sendall(HEADER.pack(b'T1M1',3,len(path)//POSE.size)+path)
                if end_snapshot:
                    # An empty XYZ packet is a no-op for older viewers. Subsequent
                    # XYZ packets contain live increments rather than the initial backlog.
                    self.request.sendall(HEADER.pack(b'T1M1',2,0))
                if not data and not path:
                    self.request.sendall(HEADER.pack(b'T1M1',4,0))
        except OSError:
            pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Imu, PointCloud2
    parser = argparse.ArgumentParser()
    parser.add_argument('--bind',default='10.42.75.1')
    parser.add_argument('--port',type=int,default=31881)
    args = parser.parse_args()
    rclpy.init()
    node = Node('t100_mobile_preview')
    state = Preview(node)
    node.create_subscription(Imu,'/livox/imu',state.imu,qos_profile_sensor_data)
    node.create_subscription(PointCloud2,'/cloud_registered',state.cloud,qos_profile_sensor_data)
    node.create_subscription(Odometry,'/Odometry',state.pose,qos_profile_sensor_data)
    with Server((args.bind,args.port),Viewer) as server:
        server.state = state
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            rclpy.spin(node)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == '__main__':
    main()
