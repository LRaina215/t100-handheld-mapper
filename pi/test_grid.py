"""Synthetic geometry regressions for the live and packaged floor grid."""
import json
import struct
import unittest
import zlib

import numpy as np

from grid import FREE, OCCUPIED, UNKNOWN, FloorEstimator, Grid, initial_floor, png_bytes
from gravity_frame import PreviewGravity, apply_quaternion


def corridor(ceiling, offset=(0., 0., 0.), floor_reference=None):
    ox, oy, oz = offset
    grid = Grid(floor_z=oz if floor_reference is None else floor_reference)
    xs, ys = np.meshgrid(np.arange(.025, 2.10, .05), np.arange(-.475, .50, .05))
    floor = np.column_stack([xs.ravel(), ys.ravel(), np.zeros(xs.size)])
    roof = floor + [0., 0., ceiling]
    # Physical rays through the low and high parts of the clearance volume.
    for height in (.10, .21):
        for y in ys[:, 0]:
            origin = np.array([0., y, height])+offset
            wall = np.array([[2.1, y, height]])+offset
            grid.add(origin, wall)
    grid.add(np.array([0., 0., .14])+offset, np.vstack((floor, roof))+offset)
    return grid


def pixel(grid, x, y):
    raster, (x0, y0, _) = grid.raster()
    ix = int(np.floor((x-x0)/grid.resolution))
    iy = int(np.floor((y-y0)/grid.resolution))
    if not (0 <= ix < raster.shape[1] and 0 <= iy < raster.shape[0]):
        return UNKNOWN
    return raster[-1-iy, ix]


class GridTest(unittest.TestCase):
    def test_distant_floor_overrides_an_isolated_near_surface_without_filling_the_path(self):
        # A level sensor sees a ledge nearby. Actual ground returns are 6–10 m
        # ahead of the sensor and are only confirmed by later positions.
        x, y = np.meshgrid(np.arange(.5, 3., .25), [.5, .8, 1.1])
        ledge = np.column_stack([x.ravel(), y.ravel(), np.full(x.size, -.5)])
        x = np.arange(6., 10., .25)
        distant = np.column_stack([x, np.zeros_like(x), np.full_like(x, -.8)])
        self.assertAlmostEqual(initial_floor(np.zeros(3), np.vstack((ledge, distant))), -.5)
        grid = Grid()
        offline = FloorEstimator()
        for i in range(101):
            origin = np.array([i*.1, 0., 0.])
            cloud = np.vstack((ledge, distant)) if i == 0 else np.empty((0, 3))
            grid.add(origin, cloud)
            if i % 5 == 0:
                offline.observe(origin, cloud)
        self.assertAlmostEqual(offline.estimate(), -.8)
        self.assertAlmostEqual(grid.floor_z, offline.estimate())
        # No floor or two-band clearance was measured at x=3 m.
        grid.add([3., 0., 0.], [[3., 1., -.7]])
        self.assertEqual(pixel(grid, 3., 0.), UNKNOWN)

    def test_far_returns_require_distinct_patches_and_do_not_displace_clear_near_ground(self):
        x, y = np.meshgrid(np.arange(.5, 3., .25), [.5, .8, 1.1])
        ground = np.column_stack([x.ravel(), y.ravel(), np.full(x.size, -.7)])
        x = np.arange(6., 10., .25)
        lower = np.column_stack([x, np.zeros_like(x), np.full_like(x, -1.)])
        sparse, strong = FloorEstimator(), FloorEstimator()
        for i in range(21):
            origin = np.array([i*.5, 0., 0.])
            sparse.observe(origin, np.repeat(lower[:1], 100, axis=0))
            strong.observe(origin, np.vstack((ground, lower)) if i == 0 else ground+origin)
        self.assertIsNone(sparse.estimate())
        self.assertAlmostEqual(strong.estimate(), -.7)

    def test_live_png_embeds_geometry_for_the_exact_raster(self):
        raster = np.array([[OCCUPIED, UNKNOWN, FREE], [FREE, UNKNOWN, OCCUPIED]], np.uint8)
        geometry = dict(frame='live-z-up', grid_origin=[-2.5, .4, 0], shape_rows_cols=[2, 3], resolution_m=.05)
        png = png_bytes(raster, geometry)
        # The HTTP handler can read the complete geometry before the first IDAT, without re-reading the grid.
        size, kind = struct.unpack_from('>I4s', png, 33)
        self.assertEqual(kind, b'tEXt')
        key, value = png[41:41+size].split(b'\0')
        self.assertEqual(key, b'T100-Grid')
        self.assertEqual(json.loads(value), geometry)
        self.assertEqual(zlib.crc32(kind+png[41:41+size]), struct.unpack_from('>I', png, 41+size)[0])
        self.assertEqual(png_bytes(raster)[37:41], b'IDAT')

    def test_preview_level_uses_the_current_body_attitude_and_accepts_legacy_g(self):
        up_body = np.array([.3, .4, np.sqrt(.75)])
        body = np.array([0., 0., np.sin(.6), np.cos(.6)])
        for magnitude in (9.80665, 1.):
            gravity = PreviewGravity()
            self.assertIsNone(gravity.rotation(0, [0.,0.,0.], body))
            for i in range(81):
                gravity.add_imu(i*5_000_000, magnitude*up_body, (0.,0.,0.))
            correction = gravity.rotation(400_000_000, [0.,0.,0.], body)
            np.testing.assert_allclose(apply_quaternion(correction, apply_quaternion(body, up_body)),
                                       [0, 0, 1], atol=1e-10)

    def test_ceiling_boundary_and_low_obstacle(self):
        for offset in ((0.,0.,0.), (-2.1,-.15,-1.063)):
            x, y, z = offset
            self.assertEqual(pixel(corridor(.250, offset), x+1.025, y+.025), FREE)
            self.assertEqual(pixel(corridor(.249, offset), x+1.025, y+.025), OCCUPIED)

    def test_local_floor_between_height_bins(self):
        offset = (.1, -.3, .043)
        for height, expected in ((.25, FREE), (.249, OCCUPIED), (.05, OCCUPIED)):
            self.assertEqual(pixel(corridor(height, offset, floor_reference=0), 1.125, -.275), expected)

    def test_beams_through_empty_or_high_space_do_not_confirm_ground_clearance(self):
        grid = Grid(floor_z=0.)
        for z in (.1, .2, 1.2):
            grid.add([0., .025, z], [[2.1, .025, z]])
        self.assertEqual(pixel(grid, 1.025, .025), UNKNOWN)
        grid = Grid(floor_z=0.)
        grid.add([0., 0., 1.2], [[2.1, .025, 1.2], [2.1, .025, .12]])
        self.assertEqual(pixel(grid, 1.025, .025), UNKNOWN)


if __name__ == '__main__':
    unittest.main()
