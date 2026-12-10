import unittest

import numpy as np
from pyoctomap import OcTree

from build_grid import FREE, OCCUPIED, UNKNOWN, project


class HeightSliceTest(unittest.TestCase):
    def test_negative_origin_image_rows_and_height_boundary(self):
        tree = OcTree(.1)
        tree.updateNode([-.15, -.15, .05], False)
        tree.updateNode([-.15, -.15, .15], True)
        tree.updateNode([.05, .05, .05], False)
        tree.updateNode([.15, .15, .25], True)
        grid, origin = project(tree, .1, 0, .2)
        np.testing.assert_allclose(origin, [-.2, -.2, 0])
        self.assertEqual(grid.shape, (3, 3))
        self.assertEqual(grid[2, 0], OCCUPIED)
        self.assertEqual(grid[0, 2], FREE)
        self.assertEqual(grid[1, 1], UNKNOWN)

    def test_merged_free_leaf_covers_its_whole_footprint(self):
        tree = OcTree(.1)
        for x in (.05, .15):
            for y in (.05, .15):
                for z in (.05, .15):
                    tree.updateNode([x, y, z], False)
        grid, _ = project(tree, .1, 0, .1)
        self.assertEqual(grid.shape, (2, 2))
        self.assertTrue(np.all(grid == FREE))


if __name__ == '__main__':
    unittest.main()
