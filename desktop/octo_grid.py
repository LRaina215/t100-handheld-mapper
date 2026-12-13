"""Project a real OctoMap built from time-matched T100 returns and origins."""

import numpy as np

from grid import RANGE_M


def raster(frames, meta, lo, hi, progress):
    try:
        from pyoctomap import OcTree
        from build_grid import project
    except (ImportError, OSError) as exc:
        raise ValueError("未能加载 OctoMap。请完整解压工作台，或安装 desktop/requirements.txt。") from exc

    res = float(meta["res"])
    bottom = meta["floor"] + lo / 100
    top = meta["floor"] + hi / 100
    tree = OcTree(res)
    count = rays = 0
    for count, (_, origin, points) in enumerate(frames, 1):
        xyz = points[:, :3]
        # A line segment with both ends above (below) the requested slice
        # cannot update it. Keep a whole voxel of padding for discretization.
        if origin[2] >= top + res:
            xyz = xyz[xyz[:, 2] < top + res]
        elif origin[2] <= bottom - res:
            xyz = xyz[xyz[:, 2] > bottom - res]
        if len(xyz):
            tree.insertPointCloud(
                np.ascontiguousarray(xyz, dtype=np.float64),
                np.ascontiguousarray(origin, dtype=np.float64),
                max_range=RANGE_M, lazy_eval=True, discretize=True,
            )
            rays += len(xyz)
        if count % 50 == 0:
            progress(f"OctoMap 已处理 {count} / {meta['frames']} 帧")
    if not rays:
        raise ValueError("所选高度范围内没有可用的激光观测")
    progress("正在从 OctoMap 提取二维栅格")
    tree.updateInnerOccupancy()
    pixels, origin = project(tree, res, bottom, top)
    return pixels, origin[:2], count
