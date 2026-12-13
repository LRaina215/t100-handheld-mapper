"""Verify revisits in a T100 ZIP and rebuild a gravity-aligned indoor map."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import numpy as np
from rosbags.rosbag2 import Reader
from rosbags.typesys import Stores, get_typestore
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'pi'), str(ROOT / 'tools/octomap')]
from bag_to_pcd import voxel_unique, write_pcd, xyzi
from scan_input import CLOUD, ODOM, map_frame, scan_folder, sensor_origin, stamp_ns

STORE = get_typestore(Stores.ROS2_JAZZY)


def messages(bag, topic):
    with Reader(bag) as reader:
        links = [c for c in reader.connections if c.topic == topic]
        if not links:
            raise ValueError(f'录包缺少 {topic}')
        for conn, _, data in reader.messages(connections=links):
            yield STORE.deserialize_cdr(data, conn.msgtype)


def trajectory(bag, level):
    stamps, positions, quats = [], [], []
    for msg in messages(bag, ODOM):
        if (msg.header.frame_id, msg.child_frame_id) != ('camera_init', 'body'):
            raise ValueError('扫描包的位姿坐标系与 FAST-LIO2 实扫不符')
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        stamps.append(stamp_ns(msg.header))
        positions.append((p.x, p.y, p.z))
        quats.append((q.x, q.y, q.z, q.w))
    stamps = np.asarray(stamps, dtype=np.int64)
    if len(stamps) < 2 or np.any(np.diff(stamps) <= 0):
        raise ValueError('缺少递增的有效位姿')
    positions = np.asarray(positions) @ level[:3, :3].T + level[:3, 3]
    rotation = Rotation.from_matrix(level[:3, :3]) * Rotation.from_quat(quats)
    return stamps, positions, rotation


def frames(bag, level, indices, selected=None):
    for msg in messages(bag, CLOUD):
        i = indices.get(stamp_ns(msg.header))
        if i is None or msg.header.frame_id != 'camera_init':
            raise ValueError('已配准点云与里程计时间或坐标系不一致')
        if selected is not None and i not in selected:
            continue
        points = xyzi(msg)
        points[:, :3] = points[:, :3] @ level[:3, :3].T + level[:3, 3]
        yield i, points


def candidate_pairs(t, path, positions):
    candidates = []
    for j in range(0, len(t), 10):
        near = np.flatnonzero((path[j] - path[:j] > 8) & (t[j] - t[:j] > 15))
        if len(near):
            d = np.linalg.norm(positions[near] - positions[j], axis=1)
            best = np.argmin(d)
            if d[best] < 2.5:
                candidates.append((d[best], near[best], j))
    kept = []
    for distance, i, j in sorted(candidates):
        if all(abs(t[i] - t[a]) > 4 or abs(t[j] - t[b]) > 4 for a, b in kept):
            kept.append((i, j))
            yield i, j, distance
        if len(kept) == 8:
            break


def suggestions(t, path, positions):
    options = list(candidate_pairs(t, path, positions))
    for i, j, distance in options:
        print(f'  --pair {t[i]:.2f} {t[j]:.2f}    两次经过的位置相距 {distance:.2f} m')
    if not options:
        print('未发现相邻的往返点。已知同一地点的两个时间仍可用 --pair 指定。')


def zrot(yaw):
    return Rotation.from_rotvec(np.array([0., 0., yaw])).as_matrix()


def align(target, source):
    # The leveled map fixes roll and pitch. Fit xyz and yaw about the first visit.
    target = voxel_unique(target, .12)
    source = voxel_unique(source, .12)
    if min(len(target), len(source)) < 100:
        raise ValueError('重复观测过少')
    tree = cKDTree(target)
    neighbors = target[tree.query(target, k=12)[1]]
    centered = neighbors - neighbors.mean(axis=1, keepdims=True)
    values, axes = np.linalg.eigh(centered.transpose(0, 2, 1) @ centered)
    normals = axes[:, :, 0]
    planar = values[:, 0] < .25 * values[:, 1]
    move, yaw = np.zeros(3), 0.
    for radius in (.65, .35, .18):
        for _ in range(9):
            xyz = source @ zrot(yaw).T + move
            dist, idx = tree.query(xyz)
            good = (dist < radius) & planar[idx]
            if good.sum() < 100:
                raise ValueError('两段扫描缺少重叠平面')
            points, n = xyz[good], normals[idx[good]]
            error = np.einsum('ij,ij->i', points - target[idx[good]], n)
            jac = np.column_stack((n, points[:, 0] * n[:, 1] - points[:, 1] * n[:, 0]))
            scale = max(1., np.median(np.linalg.norm(points[:, :2], axis=1)))
            jac[:, 3] /= scale
            weight = np.sqrt(np.minimum(1., .06 / np.maximum(np.abs(error), 1e-8)))
            step = np.linalg.lstsq(jac * weight[:, None], -error * weight, rcond=None)[0]
            angle = step[3] / scale
            move, yaw = zrot(angle) @ move + step[:3], yaw + angle
            if np.linalg.norm(step) < .0001:
                break
    singular = np.linalg.svd(jac, compute_uv=False)
    moved = source @ zrot(yaw).T + move
    forward = tree.query(moved)[0]
    reverse = cKDTree(moved).query(target)[0]
    overlap = min(np.mean(forward < .18), np.mean(reverse < .18))
    if (overlap < .35 or singular[-1] < .055 * singular[0] or
            np.linalg.norm(move) > 2 or abs(yaw) > .30):
        raise ValueError('重叠不足、几何约束弱或所需修正过大')
    return move, yaw, float(overlap), float(np.median(forward[forward < .18]))


def measure_pairs(bag, level, index, time, positions, pairs, *, read_frames=frames):
    nodes = sorted(set(i for pair in pairs for i in pair))
    windows = defaultdict(list)
    parts = {k: [[], []] for k in nodes}
    for k in nodes:
        for i in np.flatnonzero(np.abs(time - time[k]) <= .55):
            windows[i].append(k)
    for i, cloud in read_frames(bag, level, index, windows):
        for k in windows[i]:
            xyz = cloud[::2, :3]
            xyz = xyz[np.linalg.norm(xyz - positions[k], axis=1) <= 18.]
            parts[k][i % 2].append(xyz)
    fitted, report = [], []
    for i, j in pairs:
        entry = {'times_s': [float(time[i]), float(time[j])]}
        try:
            clouds = [np.concatenate(parts[k][parity]) - positions[i]
                      for parity in (0, 1) for k in (i, j)]
            move, yaw, overlap, median = align(clouds[0], clouds[1])
            # Odd scans do not participate in the even-scan constraint.
            check, check_yaw, _, _ = align(clouds[2], clouds[3])
            if np.linalg.norm(move - check) > .12 or abs(yaw - check_yaw) > .05:
                raise ValueError('两组不同帧的配准结果不一致')
            if np.linalg.norm(move) < .015 and abs(yaw) < np.deg2rad(.25):
                raise ValueError('修正量很小，可用原图')
            delta = zrot(yaw) @ (positions[j] - positions[i]) + move
            fitted.append((i, j, delta, yaw))
            entry.update(accepted=True, overlap=overlap, median_m=median,
                         shift_at_first_origin_m=move.tolist(), yaw_deg=float(np.rad2deg(yaw)))
        except ValueError as exc:
            entry.update(accepted=False, reason=str(exc))
        report.append(entry)
    return fitted, report


def graph(time, path, positions, loops):
    # Odometry edges keep adjacent scans together. Closure edges connect visits.
    nodes = [0]
    for i in range(1, len(time)):
        if path[i] - path[nodes[-1]] >= .8 or time[i] - time[nodes[-1]] >= 4:
            nodes.append(i)
    nodes = np.unique([*nodes, len(time)-1, *(k for i, j, _, _ in loops for k in (i, j))])
    p = positions[nodes]
    edges = [(k, k+1, p[k+1] - p[k], 0., 1.) for k in range(len(p)-1)]
    for i, j, delta, yaw in loops:
        edges.append((np.searchsorted(nodes, i), np.searchsorted(nodes, j), delta, yaw, 2.))
    start = np.asarray([e[0] for e in edges])
    end = np.asarray([e[1] for e in edges])
    delta = np.asarray([e[2] for e in edges])
    angles = np.asarray([e[3] for e in edges])
    weights = np.asarray([e[4] for e in edges])
    sparsity = lil_matrix((4*len(edges), 4*(len(p)-1)), dtype=bool)
    for n, (a, b, *_) in enumerate(edges):
        for k in (a, b):
            if k:
                sparsity[4*n:4*n+4, 4*(k-1):4*k] = True

    def residual(x):
        shifts = np.vstack((np.zeros(4), x.reshape(-1, 4)))
        corrected = p + shifts[:, :3]
        angle = shifts[start, 3]
        rot_delta = delta.copy()
        rot_delta[:, 0] = np.cos(angle) * delta[:, 0] - np.sin(angle) * delta[:, 1]
        rot_delta[:, 1] = np.sin(angle) * delta[:, 0] + np.cos(angle) * delta[:, 1]
        linear = corrected[end] - corrected[start] - rot_delta
        angular = shifts[end, 3] - angle - angles
        return (np.column_stack((linear, 2 * angular)) * weights[:, None]).ravel()

    # Long chains need a well-resolved sparse step. LSMR's default inner
    # tolerance can stall the outer optimizer far from the joint solution.
    result = least_squares(residual, np.zeros(4*(len(p)-1)), jac_sparsity=sparsity.tocsr(),
                           tr_options={'atol': 1e-10, 'btol': 1e-10, 'maxiter': 2500},
                           loss='soft_l1', f_scale=.08, max_nfev=100)
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError(f'位姿图没有收敛：{result.message}')
    shifts = np.vstack((np.zeros(4), result.x.reshape(-1, 4)))
    return np.column_stack([np.interp(time, time[nodes], column) for column in shifts.T])


def grid_settings(source):
    if source.is_dir():
        path = source / 'grid.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    with ZipFile(source) as archive:
        return json.loads(archive.read('grid.json')) if 'grid.json' in archive.namelist() else {}


def rebuild(folder, source, scan, level, index, stamps, positions, rotation, shifts, height):
    from grid import Grid, GroundEstimator

    settings = grid_settings(source)
    resolution = settings.get('resolution_m', .05)
    updated = positions + shifts[:, :3]
    delta_rot = Rotation.from_rotvec(shifts[:, 3:] * np.array([[0., 0., 1.]]))
    body = (delta_rot * rotation).as_quat()

    def corrected(selected=None):
        for i, data in frames(folder / 'bag', level, index, selected):
            points = delta_rot[i].apply(data[:, :3] - positions[i]) + updated[i]
            yield i, sensor_origin(updated[i], body[i]), points, data[:, 3]

    # Pose corrections move both surfaces and the sensor origins. Do not
    # reuse the automatic model expressed in the uncorrected coordinate frame.
    options = {'resolution': resolution, 'low': settings.get('minimum_obstacle_m', .04)}
    if settings.get('floor_source') == 'manual':
        options['floor_z'] = settings['floor_z_m']
    else:
        estimator = GroundEstimator()
        for _, origin, points, _ in corrected(range(0, len(stamps), 5)):
            estimator.observe(origin, points)
        options['ground_model'] = estimator.estimate_model()
        if options['ground_model'] is None:
            raise ValueError('全段录包缺少足够的地面观测')
    if height is not None or settings.get('height_m') is not None:
        options['height'] = height if height is not None else settings['height_m']
    grid = Grid(**options)
    seconds = (stamps - stamps[0]) * 1e-9
    voxel = scan['map_preview']['voxel_m']
    chunks, pending = [], 0
    for i, origin, points, intensity in corrected():
        grid.add(origin, points)
        records = np.column_stack((points, intensity, np.full(len(points), seconds[i]))).astype(np.float32)
        chunks.append(records)
        pending += len(records)
        if pending >= 2_000_000:
            chunks = [voxel_unique(np.concatenate(chunks), voxel)]
            pending = 0
    if not chunks:
        raise ValueError('缺少逐帧点云')
    return grid, voxel_unique(np.concatenate(chunks), voxel), updated, body


def run(args, folder, out):
    scan = json.loads((folder / 'scan.json').read_text(encoding='utf-8'))
    source = str(scan.get('source') or '')
    if ((source not in ('live', 'offline') and not source.startswith('external-'))
            or not scan.get('id') or not (folder / 'bag/metadata.yaml').is_file()):
        raise ValueError('请输入 Pi 的完整扫描 ZIP，包含 bag/、scan.json 和调平信息')
    level = map_frame(scan.get('map_preview', {}))
    stamps, pos, rot = trajectory(folder / 'bag', level)
    t = (stamps - stamps[0]) * 1e-9
    path = np.r_[0., np.cumsum(np.linalg.norm(np.diff(pos, axis=0), axis=1))]
    print(f'{scan["id"]} · {len(t)} 个位姿 · {t[-1]:.2f} s · {path[-1]:.2f} m')
    if not args.pair:
        suggestions(t, path, pos)
        return
    pairs = []
    for first, last in args.pair:
        if not (0 <= first < last <= t[-1]+.006 and last-first > 2):
            raise ValueError('回访时间必须落在本次扫描内，且两段观测至少相隔 2 秒')
        pair = tuple(int(np.argmin(abs(t-x))) for x in (first, last))
        if pair not in pairs:
            pairs.append(pair)
    index = {stamp: i for i, stamp in enumerate(stamps)}
    loops, fits = measure_pairs(folder / 'bag', level, index, t, pos, pairs)
    report = {'scan_id': scan['id'], 'accepted_loops': len(loops), 'pairs': fits}
    if loops:
        shifts = graph(t, path, pos, loops)
        grid, points, updated, body = rebuild(folder, args.source, scan, level, index, stamps,
                                              pos, rot, shifts, args.height)
        write_pcd(out / 'map.pcd', points, stamps[0]*1e-9, scan['map_preview']['frame'])
        np.savetxt(out / 'trajectory.csv', np.column_stack((stamps*1e-9, updated, body)),
                   header='t,x,y,z,qx,qy,qz,qw', comments='', fmt='%.9f', delimiter=',')
        grid_report = grid.write(out, level, scan['id'])
        # Each frame has its own correction after graph optimization.
        grid_report['T_level_from_camera_init'] = grid_report.pop('T_map_from_camera_init')
        grid_report['pose_source'] = 'loop-corrected trajectory.csv'
        (out / 'grid.json').write_text(json.dumps(grid_report, indent=2) + '\n', encoding='utf-8')
        report['max_trajectory_shift_m'] = float(np.max(np.linalg.norm(shifts[:, :3], axis=1)))
        report['map_points'] = len(points)
    (out / 'loop.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source', type=Path, help='Pi 的完整实扫 ZIP，或解压目录')
    ap.add_argument('--pair', type=float, nargs=2, action='append', metavar=('FIRST_S', 'REVISIT_S'))
    ap.add_argument('--out', type=Path, help='新建的输出目录')
    ap.add_argument('--height', type=float, help='覆盖二维图的净空上限，单位为米')
    args = ap.parse_args()
    out = args.out or args.source.with_name(args.source.stem + '-loop')
    if args.pair and out.exists():
        ap.error(f'输出目录已存在：{out}')
    try:
        with scan_folder(args.source) as folder:
            if not args.pair:
                run(args, folder, None)
                return
            out.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=out.parent) as tmp:
                stage = Path(tmp) / 'output'
                stage.mkdir()
                run(args, folder, stage)
                stage.rename(out)
        print(f'结果保存在 {out}')
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        ap.exit(1, f'回环处理失败：{exc}\n')


if __name__ == '__main__':
    main()
