"""Geometric controls for live and packaged ground estimation (no ROS required)."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from grid import FREE, OCCUPIED, UNKNOWN, Grid
from ground import (GroundEstimator, from_cloud, height_at, protect_steps,
                    relative_frame, validated_model)


def synthetic(surface, seed=305):
    """Down-looking, overlapping views with a dense elevated horizontal layer."""
    rng = np.random.default_rng(seed)
    estimator = GroundEstimator()
    for x0 in np.linspace(0, 12, 36):
        x, y = rng.uniform(-3, 3, (2, 1500))
        x += x0
        floor = np.c_[x, y, surface(x, y)+rng.normal(0, .006, len(x))]
        table = floor[(y > 1.1) & (x >= 2) & (x < 7)] + [0., 0., .75]
        roof = floor+[0., 0., 2.55]
        origin = np.array([x0, 0., 1.24+surface(x0, 0.)+.03*np.sin(x0)])
        estimator.observe(origin, np.vstack([floor, np.repeat(table, 5, axis=0), roof]))
    return estimator.estimate_model()


def plane():
    return dict(version=1, reference=[0., 0., -.8], plane=[.03, -.02, -.8])


class GroundTests(unittest.TestCase):
    def test_slanted_floor_not_table_and_translation_invariant(self):
        for base in (-1., 16.):
            model = synthetic(lambda x, y: .06*x - .025*y + base)
            np.testing.assert_allclose(model['plane'], [.06, -.025, base], atol=.003)
            self.assertAlmostEqual(base, model['reference'][2], delta=.003)
            self.assertEqual(model['tiles'], [])

    def test_sparse_ground_only_visible_at_range(self):
        rng = np.random.default_rng(111)
        fit = GroundEstimator()
        for x in np.linspace(0, 30, 32):
            r = rng.uniform(7., 15., 750)
            theta = rng.uniform(-np.pi, np.pi, len(r))
            points = np.c_[x+r*np.cos(theta), r*np.sin(theta), rng.normal(0, .008, len(r))]
            points[:, 2] += -.78-.009*points[:, 0]
            fit.observe([x, 0, -.009*x], points)
        m = fit.estimate_model()
        self.assertAlmostEqual(height_at(m, 0, 0), -.78, delta=.01)
        self.assertAlmostEqual(height_at(m, 30, 0), -1.05, delta=.01)

    def test_terraces_and_ramp(self):
        def terraces(x, y):
            return .145*(x >= 4)+.145*(x >= 8)

        def ramp(x, y):
            return .065*np.clip(x-3, 0, 6)

        for f in (terraces, ramp):
            model = synthetic(f)
            surface = validated_model(json.loads(json.dumps(model, allow_nan=False)))
            x = np.arange(.25, 12., .5)
            y = np.zeros_like(x)
            err = abs(height_at(surface, x, y)-f(x, y))
            self.assertLess(np.quantile(err, .95), .03)

    def test_no_ceiling_fallback_in_cloud_or_frames(self):
        rng = np.random.default_rng(422)
        x, y = rng.uniform(-3, 3, (2, 16000))
        roof = np.c_[x, y, np.full_like(x, 1.22)]
        wall = np.c_[x[:800], np.full(800, 2.), rng.uniform(-1., 1., 800)]
        for cloud in (roof, np.vstack((roof, wall)), wall, wall[:0]):
            e = GroundEstimator()
            e.observe(np.zeros(3), cloud)
            self.assertIsNone(e.estimate_model())
            self.assertIsNone(from_cloud(cloud))
        floor = roof[::10] - [0, 0, 2.02]
        self.assertAlmostEqual(from_cloud(np.vstack((roof, floor)))['reference'][2], -.8)

    def test_short_survey_rejects_small_shelf_above_sparse_returns(self):
        x, y = np.meshgrid(np.linspace(0, .7, 40), np.linspace(0, .6, 40))
        shelf = np.c_[x.ravel(), y.ravel(), np.full(x.size, -.25)]
        x = np.arange(12)*.26+.1
        lower = np.repeat(np.c_[x, x*0+.7, x*0-.7], 4, axis=0)
        estimator = GroundEstimator()
        estimator.observe(np.zeros(3), shelf)
        estimator.observe(np.zeros(3), np.repeat(lower[:1], 100, axis=0))
        self.assertIsNotNone(estimator.estimate_model())
        estimator.observe(np.zeros(3), lower)
        self.assertIsNone(estimator.estimate_model())
        self.assertIsNone(from_cloud(np.vstack((shelf, lower)), np.zeros((1, 4))))

    def test_bare_pcd_with_dense_intermediate_layer(self):
        x, y = np.meshgrid(np.linspace(-4, 4, 60), np.linspace(-4, 4, 60))
        sheet = np.c_[x.ravel(), y.ravel(), np.zeros(x.size)]
        upper = sheet + [0., 0., 1.]
        lower = sheet[::5] - [0., 0., .75]
        self.assertIsNotNone(from_cloud(np.vstack((sheet, upper))))
        ambiguous = np.vstack((np.repeat(sheet, 20, axis=0), upper, lower))
        self.assertIsNone(from_cloud(ambiguous))

    def test_reference_transform_preserves_source_xy_and_fields(self):
        m = plane()
        origin = np.array([10., 20., 1.])
        data = np.array([[10., -2., .5, 122., 4.], [11., -1., .6, 72., 3.]])
        raw = data.copy()
        o, local = relative_frame(m, origin, data)
        self.assertAlmostEqual(o[2], 1.9)
        np.testing.assert_allclose(local[:, 2], [.96, 1.05])
        np.testing.assert_array_equal(data, raw)
        np.testing.assert_array_equal(local[:, [0, 1, 3, 4]], data[:, [0, 1, 3, 4]])
        np.testing.assert_array_equal(origin, [10, 20, 1])

    def test_steps_preserve_unknown_and_negative_xy(self):
        m = validated_model(dict(plane(), tiles=[[-1, -1, 149], [0, -1, 149]]))
        self.assertAlmostEqual(height_at(m, -.01, -.01), -.6511)
        pixels = np.full((8, 12), FREE, dtype=np.uint8)
        pixels[3, 1] = UNKNOWN
        protect_steps(pixels, [-.30, -.30], .05, m)
        self.assertEqual(pixels[3, 1], UNKNOWN)
        self.assertEqual(pixels[4, 1], OCCUPIED)
        self.assertEqual(pixels[4, 5], FREE)
        self.assertEqual(pixels[4, 6], FREE)
        self.assertEqual(pixels[4, 10], OCCUPIED)

    def test_unsupported_low_platform_is_not_a_new_floor(self):
        x, y = np.meshgrid(np.arange(-1, 3, .05)+.025, np.arange(-1, 2, .05)+.025)
        m = dict(version=1, reference=[0., 0., 0.], plane=[0., 0., 0.])
        for cm in (3, 4, 5, 6, 7, 14, 25):
            platform = (x >= .8) & (x < 1.6) & (y >= 0) & (y < .8)
            z = np.where(platform, cm*.01, 0.)
            grid = Grid(ground_model=m)
            grid.add([0., 0., 1.], np.c_[x.ravel(), y.ravel(), z.ravel()])
            a, (ox, oy, _) = grid.raster()
            cell = a[-1-int((.325-oy)/.05), int((1.025-ox)/.05)]
            self.assertEqual(cell == OCCUPIED, 4 <= cm < 25)

    def test_model_metadata_round_trip_and_validation(self):
        model = plane()
        for bad in (dict(model, tiles=[[2, 1, 4], [1, 2, 4]]),
                    dict(model, plane=[0, 1, -.8]), dict(model, reference=[0, 0, 1.22]),
                    dict(model, plane=[0, float('nan'), -.8])):
            with self.assertRaises(ValueError):
                validated_model(bad)
        grid = Grid(ground_model=model)
        grid.add([0., 0., .4], [[1., 0., -.69]])
        with TemporaryDirectory() as path:
            grid.write(path, np.eye(4), 'test')
            meta = json.loads((Path(path)/'grid.json').read_text())
        self.assertEqual(meta['ground_model'], model)
        self.assertEqual(meta['floor_z_m'], -.8)

    def test_live_refit_keeps_historical_rays(self):
        grid = Grid()
        rng = np.random.default_rng(250)
        for i in range(51):
            x, y = rng.uniform(-1, 1, (2, 550))
            x += i*.12
            grid.add([i*.12, 0., 1.], np.c_[x, y, .02*x+rng.normal(0, .002, len(x))])
        self.assertEqual(grid.frames, 51)
        self.assertAlmostEqual(height_at(grid.ground_model, 6., 0.), .12, delta=.005)
        grid.raster()


if __name__ == '__main__':
    unittest.main()
