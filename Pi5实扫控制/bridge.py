"""Stream a bounded preview of FAST-LIO's registered map and trajectory over the Pi hotspot."""
import argparse
import math
import socket
import socketserver
import struct
import threading
import time

import numpy as np
import rclpy
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, PointField

HEADER = struct.Struct('<4sII')
POSE = struct.Struct('<7f')
MAX_POINTS = 300_000
MAX_POSES = 24_000


class Preview:
    def __init__(self, node):
        self.node = node
        self.changed = threading.Condition()
        self.generation = 0
        self.sources = {}
        self.frame = ''
        self.clear()

    def clear(self):
        self.sources.clear()
        self.frame = ''
        self.voxel = 0.10
        self.cells = set()
        self.chunks = []
        self.poses = []
        self.generation += 1

    def source(self, name, info, frame):
        seq = info.get('publication_sequence_number')
        now = time.monotonic()
        previous = self.sources.get(name)
        gid = previous[2] if previous else None
        if not previous or gid is None or now - previous[1] > 0.8:
            topic = '/Odometry' if name == 'odom' else '/cloud_registered'
            writers = self.node.get_publishers_info_by_topic(topic)
            if len(writers) == 1:
                gid = bytes(writers[0].endpoint_gid)
        if previous and ((gid and previous[2] and gid != previous[2]) or
                         (seq is not None and previous[0] is not None and seq < previous[0])):
            self.clear()
        if self.frame and self.frame != frame:
            return False
        self.sources[name] = (seq, now, gid)
        self.frame = frame
        return True

    def add(self, xyz):
        if not len(xyz):
            return
        cells, indices = np.unique(np.floor(xyz / self.voxel).astype(np.int64), axis=0, return_index=True)
        selected = []
        for cell, index in zip(cells.tolist(), indices):
            key = tuple(cell)
            if key not in self.cells:
                self.cells.add(key)
                selected.append(index)
        if selected:
            self.chunks.append(np.ascontiguousarray(xyz[selected], dtype='<f4').tobytes())
        if len(self.cells) > MAX_POINTS:
            prior = np.frombuffer(b''.join(self.chunks), dtype='<f4').reshape(-1, 3)
            self.voxel *= 2
            self.cells.clear()
            self.chunks.clear()
            self.generation += 1
            self.add(prior)

    def cloud(self, msg, info):
        fields = {f.name: f for f in msg.fields}
        if not all(k in fields and fields[k].datatype == PointField.FLOAT32 for k in 'xyz'):
            return
        dtype = np.dtype({'names': list('xyz'), 'formats': [('>' if msg.is_bigendian else '<')+'f4']*3,
                          'offsets': [fields[k].offset for k in 'xyz'], 'itemsize': msg.point_step})
        view = np.ndarray((msg.height,msg.width), buffer=msg.data, dtype=dtype, strides=(msg.row_step,msg.point_step))
        xyz = np.column_stack([view[k].ravel() for k in 'xyz'])
        xyz = xyz[np.isfinite(xyz).all(axis=1)]
        with self.changed:
            if self.source('cloud', info, msg.header.frame_id):
                self.add(xyz)
                self.changed.notify_all()

    def pose(self, msg, info):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        values = (p.x,p.y,p.z,q.x,q.y,q.z,q.w)
        if not all(map(math.isfinite, values)):
            return
        with self.changed:
            if self.source('odom', info, msg.header.frame_id):
                if len(self.poses) >= MAX_POSES:
                    self.poses = self.poses[::2]
                    self.generation += 1
                self.poses.append(POSE.pack(*values))
                self.changed.notify_all()


class Viewer(socketserver.BaseRequestHandler):
    def handle(self):
        state = self.server.state
        generation, points, poses = -1, 0, 0
        self.request.settimeout(5)
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            while True:
                with state.changed:
                    state.changed.wait_for(lambda: generation != state.generation or points < len(state.chunks)
                                           or poses < len(state.poses), timeout=2)
                    reset = generation != state.generation
                    if reset:
                        generation, points, poses = state.generation, 0, 0
                    data = state.chunks[points:]
                    path = b''.join(state.poses[poses:])
                    points, poses = len(state.chunks), len(state.poses)
                if reset:
                    self.request.sendall(HEADER.pack(b'T1M1',1,0))
                if data:
                    xyz = b''.join(data)
                    self.request.sendall(HEADER.pack(b'T1M1',2,len(xyz)//12)+xyz)
                if path:
                    self.request.sendall(HEADER.pack(b'T1M1',3,len(path)//POSE.size)+path)
                if not data and not path:
                    self.request.sendall(HEADER.pack(b'T1M1',4,0))
        except OSError:
            pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bind',default='10.42.75.1')
    parser.add_argument('--port',type=int,default=31881)
    args = parser.parse_args()
    rclpy.init()
    node = Node('t100_mobile_preview')
    state = Preview(node)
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
