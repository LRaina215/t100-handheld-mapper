"""Project a real OctoMap built from time-matched T100 returns and origins."""

import numpy as np

from grid import RANGE_M
from ground import protect_steps, relative_frame, validated_model


def raster(frames, meta, lo, hi, progress):
    try:
        from pyoctomap import OcTree
        from build_grid import project
    except (ImportError, OSError) as exc:
        raise ValueError("未能加载 OctoMap。请完整解压工作台，或安装 desktop/requirements.txt。") from exc

    res = float(meta["res"])
    model = validated_model(meta["ground_model"]) if meta.get("ground_model") else None
    # A 5 cm voxel straddling a 4 cm lower limit would include floor returns.
    # Put the lower boundary on a voxel face, and keep returns at or above
    # the upper limit out of the last (possibly partial) occupied voxel.
    top = (hi - lo) / 100
    edge = np.ceil(top / res - 1e-9) * res
    tree = OcTree(res)
    count = rays = 0
    for count, (_, origin, points) in enumerate(frames, 1):
        if model is not None:
            origin, xyz = relative_frame(model, origin, points[:, :3])
        else:
            # Explicit scalar height from a manual or legacy scan.
            origin, xyz = origin.copy(), points[:, :3].copy()
            origin[2] -= meta["floor"]
            xyz[:, 2] -= meta["floor"]
        origin[2] -= lo / 100
        z = xyz[:, 2]
        z[:] = (np.floor(z * 1000 + .5) - lo * 10) / 1000
        z[(z >= top) & (z < edge)] = edge + 1e-6
        # A line segment with both ends above (below) the requested slice
        # cannot update it. Keep a whole voxel of padding for discretization.
        if origin[2] >= top + res:
            xyz = xyz[xyz[:, 2] < top + res]
        elif origin[2] <= -res:
            xyz = xyz[xyz[:, 2] > -res]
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
    pixels, origin = project(tree, res, 0.0, top)
    return protect_steps(pixels, origin, res, model), origin[:2], count
