"""Ground-aware import, height boundaries and map export."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from desktop import cloud, scanio, octo_grid
from desktop.test_scanio import sample


class GroundMapTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def load(self, source, name):
        target = self.root / name
        target.mkdir()
        return target, scanio.load(source, target, lambda _: None)

    def test_old_automatic_floor_is_refit_with_original_grid_preserved(self):
        # Tiny bag with +Y up. Orient the registered returns exactly as in the
        # legacy exporter, with a small, displaced raster at the wrong height.
        frame = dict(source_frame='camera_init', target_frame='map', z_axis='up',
                     T_map_from_camera_init=[[1, 0, 0, 0], [0, 0, -1, 0],
                                             [0, 1, 0, 0], [0, 0, 0, 1]])
        path = self.root / 'old.zip'
        with ZipFile(sample(self.root)) as source, ZipFile(path, 'w') as old:
            for entry in source.namelist():
                if entry != 'scan/grid.json':
                    old.writestr(entry, source.read(entry))
            old.writestr('scan/grid.json', json.dumps(dict(floor_z_m=1.22, floor_source='recording')))
            old.writestr('scan/scan.json', json.dumps(dict(map_preview=dict(frame=frame))))
            old.writestr('scan/map.pgm', b'P5\n2 2\n255\n' + bytes([254, 0, 205, 254]))
            old.writestr('scan/map.yaml', 'image: map.pgm\nresolution: 0.05\norigin: [-2, -2, 0]\n')
        model = dict(version=1, plane=[0, 0, -1], reference=[0, 0, -1])
        with patch.object(scanio, '_floor', return_value=model) as fit:
            work, meta = self.load(path, 'corrected')
        fit.assert_called_once()
        self.assertEqual((meta['grid_method'], meta['floor'], meta['legacy_grid']), ('ray', -1, True))
        self.assertEqual(meta['origin'], [-2., -2.])
        old = np.fromfile(work / 'original.bin', np.uint8).reshape(meta['height'], meta['width'])
        np.testing.assert_array_equal(old[-2:, :2], [[254, 0], [205, 254]])
        self.assertEqual(int(np.sum(old != 205)), 3)
        # If no reliable model can be recovered, keep the old raster visible
        # without silently applying the bad +1.22 m height to future rebuilds.
        with patch.object(scanio, '_floor', return_value=None):
            previous, missing = self.load(path, 'unsupported')
        self.assertIsNone(missing['floor'])
        self.assertEqual(missing['grid_method'], 'original')
        self.assertEqual(cloud.grid_bytes(previous / 'map.pgm', missing), bytes([254, 0, 205, 254]))
        with self.assertRaisesRegex(ValueError, '地面'):
            scanio.rebuild(previous, 4, 25)
        pixels = cloud.grid_bytes(work / 'map.pgm', meta)
        self.assertEqual(pixels.count(0), 2)
        # A manually modified raster must survive reopening the export.
        edited = bytes([254]) + pixels[1:]
        result = cloud.export(work, meta, work / 'map.pcd', bytes(meta['points']) + edited,
                              4, 25, 'ray', 'original')
        reopened, final = self.load(result, 'reopened')
        self.assertEqual((final['grid_method'], final['ground_model']), ('original', model))
        self.assertEqual(cloud.grid_bytes(reopened / 'map.pgm', final), edited)

    def test_projection_and_octomap_obey_local_lower_and_upper_limits(self):
        model = dict(version=1, plane=[.08, 0, -.95], reference=[0., 0., -.95])
        heights = [0., .03, .04, .24, .25]
        points = np.array([[x, .025, -.95 + .08 * x + dz, 11] for x, dz in
                           zip(np.arange(5) * .5 + .225, heights)], dtype=np.float32)
        source = points.copy()
        origin = np.zeros(3)
        meta = dict(res=.05, floor=-.95, ground_model=model, frames=6)
        grid, start, n = octo_grid.raster(((i, origin, points) for i in range(6)),
                                          meta, 4, 25, lambda _: None)
        self.assertEqual(n, 6)
        for pixels, offset in [(grid, start), scanio._project(points, -.95, .05, 4, 25, model)]:
            occupied = offset[0] + (np.where(pixels == 0)[1] + .5) * .05
            np.testing.assert_allclose(occupied, [1.225, 1.725])
        np.testing.assert_array_equal(points, source)
        np.testing.assert_array_equal(origin, np.zeros(3))

    def test_bare_cloud_never_uses_the_dense_ceiling_as_floor(self):
        axis = np.linspace(-3, 3, 61)
        x, y = [v.ravel() for v in np.meshgrid(axis, axis)]
        ground = np.column_stack([x, y, -.8 + .03*x])
        ceiling = np.column_stack([x, y, 1.22 + x*0])
        room = np.vstack([ground, np.repeat(ceiling, 7, axis=0)])
        for name, points in [('room', room), ('ambiguous', ceiling)]:
            source = self.root / (name + '.pcd')
            header = ('VERSION 0.7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\n'
                      f'WIDTH {len(points)}\nHEIGHT 1\nPOINTS {len(points)}\nDATA binary\n')
            source.write_bytes(header.encode() + points.astype('<f4').tobytes())
            work, meta = self.load(source, name)
            self.assertEqual((work / 'map.pcd').read_bytes(), source.read_bytes())
            pixels = cloud.grid_bytes(work / 'map.pgm', meta)
            if name == 'room':
                np.testing.assert_allclose(meta['ground_model']['plane'], [.03, 0., -.8], atol=1e-5)
                self.assertGreater(pixels.count(254), 0)
                self.assertEqual(pixels.count(0), 0)
            else:
                self.assertIsNone(meta['floor'])
                self.assertEqual(set(pixels), {205})
