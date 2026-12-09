"""Pi playback candidate using the scanner's existing registered-cloud topics."""

import argparse
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "2")

from kiss_icp.config import KISSConfig
from kiss_icp.kiss_icp import KissICP
from livox_ros_driver2.msg import CustomMsg
from nav_msgs.msg import Odometry
import numpy as np
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import PointCloud2, PointField
from scipy.spatial.transform import Rotation

from fast_custom import decode


FIELDS = [PointField(name=name, offset=4*i, datatype=PointField.FLOAT32, count=1)
          for i, name in enumerate(('x', 'y', 'z'))]


class Mapper(Node):
    def __init__(self, voxel, deskew):
        super().__init__('t100_kiss_preview')
        config = KISSConfig()
        config.data.min_range = .3
        config.data.max_range = 50. if deskew else 100.
        config.data.deskew = deskew
        config.mapping.voxel_size = voxel
        config.registration.max_num_threads = 2
        self.mapper = KissICP(config)
        self.odometry = self.create_publisher(Odometry, '/Odometry', 10)
        self.cloud = self.create_publisher(PointCloud2, '/cloud_registered', 10)
        self.create_subscription(CustomMsg, '/livox/lidar', self.scan, 30, raw=True)

    def scan(self, payload):
        stamp, raw = decode(payload)
        offsets = raw['stamp']
        end = stamp + int(offsets.max())/1e9
        xyz = np.column_stack([raw[name] for name in 'xyz']).astype(np.float64)
        ranges = np.linalg.norm(xyz, axis=1)
        usable = np.isfinite(xyz).all(axis=1) & np.isin(raw['tag'] & 0x30, (0,0x10))
        usable &= (ranges >= .3) & (ranges <= self.mapper.config.data.max_range)
        if usable.sum() < 30:
            return
        offsets = offsets[usable].astype(np.float64)
        relative = (offsets-offsets.min()) / max(1., np.ptp(offsets))
        frame, _ = self.mapper.register_frame(xyz[usable], relative)
        pose = self.mapper.last_pose
        if not np.isfinite(pose).all():
            raise ValueError('KISS-ICP did not produce a finite pose')
        msg = Odometry()
        msg.header.frame_id, msg.child_frame_id = 'map', 'lidar'
        msg.header.stamp.sec, msg.header.stamp.nanosec = divmod(round(end*1e9), 10**9)
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        p.x, p.y, p.z = map(float, pose[:3,3])
        q.x, q.y, q.z, q.w = Rotation.from_matrix(pose[:3,:3]).as_quat().tolist()
        mapped = np.asarray(frame @ pose[:3,:3].T + pose[:3,3], dtype='<f4')
        cloud = PointCloud2(header=msg.header, height=1, width=len(mapped), fields=FIELDS,
                            point_step=12, row_step=12*len(mapped), data=mapped.tobytes(), is_dense=True)
        self.odometry.publish(msg)
        self.cloud.publish(cloud)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--voxel', type=float, required=True)
    parser.add_argument('--no-deskew', action='store_true')
    options = parser.parse_args()
    rclpy.init()
    node = Mapper(options.voxel, not options.no_deskew)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
