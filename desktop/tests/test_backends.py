"""Exercise the offline solvers with synthetic Livox packets and a tilted room."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from desktop import backends, scanio


def room():
    axis = np.linspace(-2, 2, 29)
    x, y = (a.ravel() for a in np.meshgrid(axis, axis))
    floor = np.column_stack([x, y, x*0-1])
    end = np.column_stack([x*0+2, y, x/2])
    side = np.column_stack([x, y*0-2, y/2])
    return np.vstack((floor, end, side))


def packets(xyz):
    """Four complete 100 ms sweeps, each split into five 50 Hz Livox packets."""
    from fast_custom import POINT

    for i in range(20):
        sec, ns = divmod(10_000_000_000 + i*20_000_000, 1_000_000_000)
        data = np.zeros(len(xyz), dtype=POINT)
        for name, column in zip(('x', 'y', 'z'), xyz.T):
            data[name] = column
        data['stamp'] = np.linspace(0, 19_999_990, len(data), dtype=np.uint32)
        header = struct.pack('<iII4sQIB3xI', sec, ns, 4, b'liv\0', 0, len(data), 1, len(data))
        yield b'\0\1\0\0' + header + data.tobytes()


class BackendTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.work = self.root/'input'
        self.work.mkdir()
        self.level = np.eye(4)
        pitch = backends.Rotation.from_euler('x', 20, degrees=True)
        self.level[:3, :3] = pitch.as_matrix()
        self.level[:3, 3] = [.03, -.12, .04]
        alignment = dict(source_frame='camera_init', target_frame='map', z_axis='up',
                         T_map_from_camera_init=self.level.tolist(), quaternion_xyzw=pitch.as_quat().tolist())
        scanio._save(self.work, dict(id='room', acquisition='offline', recording='Room A',
                                    alignment=alignment, can_rebuild=True, frames=41,
                                    floor=-1., res=.05, lo=4, hi=25))

    def build(self, moving):
        xyz = room()
        with backends.Writer(self.work/'bag', version=9) as writer:
            put = backends._registered_writer(writer, self.level)
            for i in range(41):
                # Return to the origin after 10 m, with 14 cm of accumulated drift.
                distance = min(i, 40-i)*.25 if moving else 0.
                drift = .14*min(1, max(0, (i-2)/36)) if moving else 0.
                pose = np.array([distance, drift, 0.])
                points = np.column_stack((xyz + [0., drift, 0.], np.full(len(xyz), 27)))
                put(10_100_000_000 + i*500_000_000, pose, np.array([0., 0., 0., 1.]), points)

    def reconstruct(self, method, pairs, count):
        zipped = backends.run(self.work, self.root, method, pairs, lambda _: None)
        result = self.root/'result'
        result.mkdir()
        meta = scanio.load(zipped, result, lambda _: None)
        self.assertEqual((meta['sourceBackend'], meta['frames'], meta['recording']),
                         (method, count, 'Room A'))
        self.assertTrue(meta['can_rebuild'])
        pgm = (result/'map.pgm').read_bytes()
        scanio.rebuild(result, 4, 25, lambda _: None, method='ray')
        self.assertEqual(pgm, (result/'map.pgm').read_bytes())
        report = json.loads((result/'processing.json').read_text())
        self.assertEqual(meta['ground_model'], report['ground_model'])
        self.assertEqual(meta['floor'], meta['ground_model']['reference'][2])
        # KISS-ICP receives every fifth sample, including wall returns near the floor.
        self.assertAlmostEqual(meta['floor'], -1., delta=.005)
        return list(scanio.frames(result)), report

    def test_loop_updates_cloud_and_sensor_in_the_same_frame(self):
        self.build(True)
        pair = backends.candidates(self.work)[0]
        self.assertEqual((pair['first'], pair['revisit']), (0., 20.))
        frames, report = self.reconstruct('loop', [[0., 20.]], 41)
        self.assertEqual(report['accepted_loops'], 1)
        np.testing.assert_allclose(frames[-1][1], frames[0][1], atol=.01)
        np.testing.assert_allclose(frames[-1][2], frames[0][2], atol=.01)
        original = list(scanio.frames(self.work))
        self.assertAlmostEqual(original[-1][1][1]-original[0][1][1], .14)

    def test_stationary_recording_keeps_original(self):
        self.build(False)
        self.assertEqual(backends.candidates(self.work), [])
        with self.assertRaisesRegex(ValueError, '保留原图'):
            backends.run(self.work, self.root, 'loop', [[0., 20.]], lambda _: None)
        self.assertFalse((self.root/'reconstructed.zip').exists())

    def test_kiss_replays_short_packets_and_corrects_optical_origin(self):
        self.build(False)
        origin = backends.LIDAR_IN_BODY
        raw = room()[::5] - origin
        with patch.object(backends, '_raw_lidar', return_value=packets(raw)):
            frames, report = self.reconstruct('kiss', [], 4)
        self.assertFalse(report['intensity_preserved'])
        self.assertAlmostEqual(frames[0][0], 10.1, places=5)
        np.testing.assert_allclose(frames[0][1], origin, atol=1e-6)
        # Native registration can return the same points in another order.
        points = frames[0][2][:, :3]
        misses, _ = backends.refine.cKDTree(points).query(room()[::5])
        self.assertLess(float(misses.max()), 1e-5)
