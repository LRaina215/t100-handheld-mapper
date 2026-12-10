"""Synthetic geometry regressions for the live and packaged floor grid."""
import unittest

import numpy as np

from grid import FREE, OCCUPIED, UNKNOWN, Grid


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
