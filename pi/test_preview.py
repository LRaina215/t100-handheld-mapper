"""Protocol tests exercise the bridge without a running ROS graph or real devices."""
import socket
import threading
from types import SimpleNamespace
import unittest

import numpy as np

from bridge import HEADER, POSE, PreviewCloud, Server, Viewer, aligned_payload, cloud_points


class PreviewTest(unittest.TestCase):
    def test_point_fields(self):
        for name, code, fmt in [('intensity', 7, '>f4'), ('reflectivity', 2, 'u1'), (None, None, None)]:
            with self.subTest(name=name):
                fields = [SimpleNamespace(name=k, datatype=7, offset=i*4) for i,k in enumerate('xyz')]
                if name:
                    fields.append(SimpleNamespace(name=name, datatype=code, offset=16))
                data = bytearray(48)
                np.ndarray((2,3), '>f4', data, strides=(24,4))[:] = [[1,2,3], [1,2,np.nan]]
                if name:
                    np.ndarray((2,), fmt, data, offset=16, strides=(24,))[:] = [123, 254]
                msg = SimpleNamespace(fields=fields, is_bigendian=True, point_step=20, row_step=24,
                                      width=1, height=2, data=data)
                expect = [[1,2,3,123 if name else np.nan]]
                np.testing.assert_equal(cloud_points(msg), expect)

    def test_reduction_keeps_first_measured_intensity(self):
        points = np.array([[.01,0,0,16],[.03,0,0,8],[.06,0,0,2],[.12,0,0,255]], '<f4')
        level = PreviewCloud(.05,2)
        level.add(points)
        self.assertEqual(level.voxel, .1)
        self.assertEqual(len(level.cells),2)
        self.assertEqual(level.revision,1)
        cloud = b''.join(level.chunks)
        selected = np.frombuffer(cloud,'<f4').reshape(-1,4)
        np.testing.assert_equal(selected, points[[0,3]])
        rotated, _ = aligned_payload(cloud, b'', np.array([0,0,1,0]), stride=4)
        np.testing.assert_equal(np.frombuffer(rotated,'<f4').reshape(-1,4), selected*[-1,-1,1,1])

    def test_legacy_and_extended_connections(self):
        state = SimpleNamespace(changed=threading.Condition(), generation=1,
                                available=lambda: True, frame='map', alignment=None,
                                poses=[POSE.pack(0,0,0,0,0,0,1)],
                                dense=PreviewCloud(.05,100), legacy=PreviewCloud(.1,100))
        points = np.array([[.01,0,0,31.5],[.06,0,0,88]],'<f4')
        state.legacy.add(state.dense.add(points))
        with Server(('127.0.0.1',0),Viewer) as server:
            server.state = state
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for ext in (True,False):
                    with socket.create_connection(server.server_address,timeout=3) as conn, conn.makefile('rb') as reader:
                        if ext:
                            conn.sendall(b'T1I1')
                        def header(kind,n):
                            self.assertEqual(reader.read(HEADER.size),HEADER.pack(b'T1M1',kind,n))
                        header(1,0)
                        if ext:
                            header(6,5)
                            header(5,2)
                            self.assertEqual(reader.read(32),points.tobytes())
                        else:
                            header(2,1)
                            self.assertEqual(reader.read(12),points[0,:3].tobytes())
                        header(3,1)
                        self.assertEqual(reader.read(28),state.poses[0])
                        header(2,0)
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
