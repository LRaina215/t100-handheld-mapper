"""Observe the scanner topics without retaining point clouds or IMU messages."""

import math
import threading
import time

from livox_ros_driver2.msg import CustomMsg
from nav_msgs.msg import Odometry
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rclpy.signals import SignalHandlerOptions
from sensor_msgs.msg import Imu


class StreamHealth:
    def __init__(self, topics):
        self.topics = topics
        self.received_at = {}
        self.lock = threading.Lock()
        self.quiet_since = None
        self.quiet_acceleration = None

    def __enter__(self):
        rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
        self.node = Node('t100_scan_health')
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        lidar, imu, odometry = self.topics
        self.node.create_subscription(CustomMsg, lidar, lambda _: self.mark('lidar'), qos, raw=True)
        self.node.create_subscription(Imu, imu, self.imu, qos)
        self.node.create_subscription(Odometry, odometry, self.odom, qos)
        self.executor = SingleThreadedExecutor()
        self.executor.add_node(self.node)
        self.worker = threading.Thread(target=self.executor.spin, name='t100-scan-health', daemon=True)
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.executor.shutdown()
        self.worker.join()
        self.node.destroy_node()
        rclpy.try_shutdown()

    def mark(self, signal):
        with self.lock:
            self.received_at[signal] = time.monotonic()

    def imu(self, message):
        now = time.monotonic()
        a, w = message.linear_acceleration, message.angular_velocity
        accel = (a.x, a.y, a.z)
        quiet = abs(math.hypot(*accel) - 9.81) < .65 and math.hypot(w.x, w.y, w.z) < .12
        with self.lock:
            gap = now - self.received_at.get('imu', 0)
            self.received_at['imu'] = now
            if not quiet:
                self.quiet_since = self.quiet_acceleration = None
            elif (self.quiet_since is None or gap > .15
                  or math.dist(self.quiet_acceleration, accel) > .55):
                self.quiet_since, self.quiet_acceleration = now, accel

    def quiet_seconds(self, since):
        now = time.monotonic()
        with self.lock:
            if self.quiet_since is None or now - self.received_at.get('imu', 0) > .15:
                return 0.
            return max(0., self.received_at['imu'] - max(since, self.quiet_since))

    def odom(self, message):
        p, q = message.pose.pose.position, message.pose.pose.orientation
        values = (p.x, p.y, p.z, q.x, q.y, q.z, q.w)
        if all(map(math.isfinite, values)) and math.hypot(q.x, q.y, q.z, q.w) > 0.1:
            self.mark('odom')

    def status(self, recording_at):
        now = time.monotonic()
        with self.lock:
            readings = self.received_at.copy()
        states = {}
        for signal in ('lidar', 'imu', 'odom'):
            seen = readings.get(signal, 0)
            if seen >= recording_at and now - seen < 2.5:
                states[signal] = 'live'
            else:
                states[signal] = 'waiting' if now - recording_at < 3 else 'stale'
        return states
