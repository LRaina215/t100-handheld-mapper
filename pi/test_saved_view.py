import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from gravity_frame import GravityUnavailable
from saved_view import VIEW_HEADER, saved_view


class SavedViewTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name) / '20261208-161303-a1ad75'
        self.folder.mkdir()
        self.scan = self.folder / 'scan.zip'
        self.xyz = np.array([[2, 0, 1]], dtype='<f4')
        self.track = np.array([[1_796_717_584.547, 1, 0, 0, 0, 0, 0, 1],
                               [1_796_717_584.647, 2, 0, 0, 0, 0, 0, 1]], dtype='<f8')
        self.g = np.array([-.5, 0, np.sqrt(.75)])

    def archive(self, marked=False, source='live', frame=None, bag=True):
        header = b'# FRAME map (+Z up)\n' if marked else b''
        record = np.array([*self.xyz[0], 4, 0], dtype='<f4')
        info = {'id': self.folder.name, 'source': source, 'frontend': 'FAST-LIO',
                'map_preview': {'frame': frame}}
        csv = '\n'.join(','.join(str(x) for x in row) for row in self.track)
        with ZipFile(self.scan, 'w') as z:
            z.writestr('map.pcd', header + b'FIELDS x y z intensity t\nPOINTS 1\nDATA binary\n' + record.tobytes())
            z.writestr('trajectory.csv', 't,x,y,z,qx,qy,qz,qw\n' + csv)
            z.writestr('scan.json', json.dumps(info))
            if bag:
                z.writestr('bag/metadata.yaml', 'metadata')
                z.writestr('bag/bag_0.db3', b'fixture')
        return hashlib.sha256(self.scan.read_bytes()).hexdigest()

    def read(self, checksum):
        header, xyz, path = saved_view(self.scan, checksum)
        self.assertEqual(VIEW_HEADER.unpack(header), (b'T1S1', 1, 2, hashlib.sha256(xyz + path).digest()))
        self.assertEqual(hashlib.sha256(self.scan.read_bytes()).hexdigest(), checksum)
        return np.frombuffer(xyz, '<f4').reshape(-1, 3), np.frombuffer(path, '<f4').reshape(-1, 7)

    def test_levels_legacy_archive_from_timed_imu_without_changing_zip(self):
        def measure(bag, track):
            self.assertEqual((bag / 'bag_0.db3').read_bytes(), b'fixture')
            np.testing.assert_array_equal(track, self.track)
            return self.g, 3, 'quiet_imu'

        checksum = self.archive()
        with patch('gravity_frame.estimate', side_effect=measure) as estimator:
            xyz, track = self.read(checksum)
            self.read(checksum)
        estimator.assert_called_once()
        c = np.sqrt(.75)
        np.testing.assert_allclose(xyz, [[2*c+.5, 0, c-1]], atol=1.e-6)
        np.testing.assert_allclose(track[:, :3], [[c, 0, -.5], [2*c, 0, -1]], atol=1.e-6)
        np.testing.assert_allclose(track[0, 3:], [0, np.sin(np.pi/12), 0, np.cos(np.pi/12)], atol=1.e-6)

    def test_xyzi_keeps_intensity_after_leveling_and_legacy_read(self):
        checksum = self.archive()
        with patch('gravity_frame.estimate', return_value=(self.g, 3, 'quiet_imu')):
            header, xyzi, path = saved_view(self.scan, checksum, intensity=True)
            self.assertEqual(VIEW_HEADER.unpack(header),
                             (b'T1S2',1,2,hashlib.sha256(xyzi + path).digest()))
            xyz, legacy_path = self.read(checksum)
        np.testing.assert_equal(np.frombuffer(xyzi, '<f4'), [*xyz[0],4])
        self.assertEqual(path, legacy_path.tobytes())

    def test_marked_metadata_and_examples_keep_original_bytes(self):
        with patch('gravity_frame.estimate', side_effect=AssertionError('unexpected gravity estimation')):
            for options in ({'marked': True}, {'frame': {'target_frame': 'map', 'z_axis': 'up'}},
                            {'source': 'classroom'}, {'bag': False}):
                with self.subTest(options=options):
                    xyz, track = self.read(self.archive(**options))
                    self.assertEqual(xyz.tobytes(), self.xyz.tobytes())
                    self.assertEqual(track.tobytes(), self.track[:, 1:].astype('<f4').tobytes())

    def test_unmeasurable_gravity_retains_original_coordinates(self):
        with patch('gravity_frame.estimate', side_effect=GravityUnavailable('测试录包缺少可靠观测')):
            xyz, track = self.read(self.archive())
        np.testing.assert_array_equal(xyz, self.xyz)
        np.testing.assert_array_equal(track, self.track[:, 1:])


if __name__ == '__main__':
    unittest.main()
