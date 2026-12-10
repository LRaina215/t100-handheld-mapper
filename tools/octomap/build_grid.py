"""Build an offline OctoMap and a co-registered height-slice raster from a T100 scan."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import BadZipFile

import numpy as np
from pyoctomap import OcTree

from scan_input import open_scan

OCCUPIED, UNKNOWN, FREE = 0, 205, 254


def project(tree, resolution, bottom, top):
    # A pruned leaf can span several output cells, including on the negative axes.
    leaves = []
    # Use integer cell edges so float32 leaf centres on a slice boundary stay outside.
    min_z = bottom / resolution
    max_z = top / resolution
    for leaf in tree.begin_leafs():
        x, y, z = leaf.getCoordinate()
        size = leaf.getSize()
        span = round(size / resolution)
        iz = round((z - size / 2) / resolution)
        if iz + span <= min_z + 1e-9 or iz >= max_z - 1e-9:
            continue
        ix = round((x - size / 2) / resolution)
        iy = round((y - size / 2) / resolution)
        leaves.append((ix, iy, span, tree.isNodeOccupied(leaf.current_node)))
    if not leaves:
        raise ValueError('所选高度区间内没有已观测体素，请检查地面高度和投影范围')
    x0 = min(x for x, _, _, _ in leaves)
    y0 = min(y for _, y, _, _ in leaves)
    x1 = max(x + n for x, _, n, _ in leaves)
    y1 = max(y + n for _, y, n, _ in leaves)
    grid = np.full((y1 - y0, x1 - x0), UNKNOWN, dtype=np.uint8)
    # Start with observed free cells, then paint occupied cells over them.
    for occupied, value in [(False, FREE), (True, OCCUPIED)]:
        for x, y, span, hit in leaves:
            if hit == occupied:
                grid[y-y0:y-y0+span, x-x0:x-x0+span] = value
    return np.flipud(grid), [x0 * resolution, y0 * resolution, 0.0]


def save_grid(folder, grid, origin, resolution):
    rows, cols = grid.shape
    with (folder/'map.pgm').open('wb') as out:
        out.write(f'P5\n{cols} {rows}\n255\n'.encode('ascii'))
        out.write(grid.tobytes())
    (folder/'map.yaml').write_text(
        f'image: map.pgm\nmode: trinary\nresolution: {resolution}\n'
        f'origin: {json.dumps(origin)}\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n'
    )


def build(args):
    started = monotonic()
    dest = args.output
    if dest.exists():
        raise ValueError(f'输出路径已存在，请选一个新目录：{dest}')
    params = (args.floor_z, args.min_height, args.max_height, args.resolution)
    if (not np.isfinite(params).all() or args.resolution <= 0 or args.min_height >= args.max_height
            or (args.max_range is not None and (not np.isfinite(args.max_range) or args.max_range <= 0))):
        raise ValueError('请检查分辨率、距离以及高度上下限')
    bottom, top = args.floor_z + args.min_height, args.floor_z + args.max_height
    with open_scan(args.source) as (meta, frames):
        if meta['evidence'] == 'voxel-first-returns' and not args.allow_sparse:
            raise ValueError('完整模式需要 bag/；若只想用 PCD 和轨迹查看稀疏预览，请显式指定 --allow-sparse')
        tree = OcTree(args.resolution)
        count = points = 0
        for origin, xyz in frames:
            if len(xyz):
                tree.insertPointCloud(np.ascontiguousarray(xyz, dtype=np.float64), origin,
                                      max_range=args.max_range if args.max_range is not None else -1.,
                                      lazy_eval=True, discretize=True)
                count += 1
                points += len(xyz)
        if not count:
            raise ValueError('未找到含有效测点的扫描帧')
        tree.updateInnerOccupancy()
    grid, origin = project(tree, args.resolution, bottom, top)
    report = dict(meta, frame='map', floor_z_m=args.floor_z, height_above_floor_m=[args.min_height, args.max_height],
                  resolution_m=args.resolution, max_range_m=args.max_range, grid_origin=origin,
                  frames_with_returns=count, input_returns=points, shape_rows_cols=list(grid.shape),
                  cells={name: int(np.count_nonzero(grid == v)) for name, v in
                         [('occupied', OCCUPIED), ('free', FREE), ('unknown', UNKNOWN)]})
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        folder = Path(tmp)/'map'
        folder.mkdir()
        if not tree.writeBinary(str(folder/'map.bt')):
            raise OSError('OctoMap 无法写入 map.bt')
        save_grid(folder, grid, origin, args.resolution)
        report['elapsed_s'] = round(monotonic() - started, 2)
        (folder/'grid.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
        folder.rename(dest)
    print(f'{dest} · {count} 帧 · {points:,} 个回波 · {grid.shape[1]} × {grid.shape[0]} 像素'
          f' · {report["elapsed_s"]} 秒 · {meta["evidence"]}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='扫描 ZIP 或已解压的扫描目录')
    parser.add_argument('output', type=Path, help='新建的输出目录')
    parser.add_argument('--floor-z', type=float, required=True, help='地面在调平 PCD 中的 Z 坐标，米')
    parser.add_argument('--min-height', type=float, default=.15, help='投影下界，相对地面的高度，米')
    parser.add_argument('--max-height', type=float, default=1.50, help='投影上界，相对地面的高度，米')
    parser.add_argument('--resolution', type=float, default=.10, help='OctoMap 和栅格分辨率，米')
    parser.add_argument('--max-range', type=float, help='射线长度上限（米），较远回波只更新上限内的空闲体素')
    parser.add_argument('--allow-sparse', action='store_true', help='允许用本项目带帧时间的 PCD 和对应轨迹做稀疏预览')
    try:
        build(parser.parse_args())
    except (OSError, ValueError, BadZipFile) as exc:
        parser.exit(1, f'生成失败：{exc}\n')
