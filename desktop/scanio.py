"""Offline T100 ZIP loader, legacy gravity alignment, and registered-frame replay."""

import json
from pathlib import Path
import re
import shutil
import sqlite3
import struct
from zipfile import BadZipFile, ZipFile

import numpy as np
import yaml

if __package__:
    from . import cloud, scan_bag
else:
    import cloud
    import scan_bag
from gravity_frame import product
from grid import Grid, FREE, OCCUPIED, UNKNOWN
from ground import GroundEstimator, from_cloud, height_at, protect_steps, validated_model
from scan_input import map_frame


REPORT = "scan-state.json"
FILES = {
    "map.pcd",
    "map.pgm",
    "map.yaml",
    "scan.json",
    "map-stats.json",
    "processing.json",
    "trajectory.csv",
    "grid.json",
    "bag/metadata.yaml",
}
BAG = re.compile(r"bag/[a-zA-Z0-9_.-]+\.db3")
MAX_CELLS = 16_000_000


def _json(path):
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 的数据格式错误")
    return data


def _extract(source, work):
    if source.suffix.lower() == ".pcd":
        shutil.copyfile(source, work / "map.pcd")
        return ["map.pcd"]
    with ZipFile(source) as z:
        # The only paths used for writes are fixed names or numbered database copies.
        entries = {}
        for item in z.infolist():
            if item.is_dir():
                continue
            name = item.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or ":" in name:
                raise ValueError("扫描包包含无效路径")
            name = "/".join(n for n in name.split("/") if n and n != ".")
            if name in entries:
                raise ValueError("扫描包内有重名文件")
            entries[name] = item
        pcd = [n for n in entries if n.rsplit("/", 1)[-1] == "map.pcd"]
        if not pcd:
            pcd = [
                n
                for n in entries
                if n.lower().endswith(".pcd") and not n.startswith("__MACOSX/")
            ]
        if len(pcd) != 1:
            raise ValueError("需要一份 map.pcd，请检查上传的扫描包")
        prefix = pcd[0][: -len(pcd[0].rsplit("/", 1)[-1])]
        incoming = {}
        bags = []
        for name, item in entries.items():
            if not name.startswith(prefix):
                continue
            rel = "map.pcd" if name == pcd[0] else name[len(prefix) :]
            if BAG.fullmatch(rel):
                bags.append((rel, item))
            elif rel in FILES:
                incoming[rel] = item
        for i, (_, item) in enumerate(
            sorted(bags, key=lambda row: row[0].rpartition("_")[-1].zfill(15))
        ):
            incoming[f"bag/bag_{i:05d}.db3"] = item
        if (
            sum(item.file_size for item in incoming.values())
            > shutil.disk_usage(work).free
        ):
            raise ValueError("磁盘剩余空间不足，无法解开扫描包")
        for rel, item in incoming.items():
            if rel.endswith((".json", ".yaml")) and item.file_size > 4 * 1024**2:
                raise ValueError(f"{rel} 文件过大")
            dest = work / rel
            dest.parent.mkdir(exist_ok=True)
            with z.open(item) as src, dest.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        return sorted(
            [n for n in incoming if not n.endswith(".db3")] + [n for n, _ in bags]
        )


def _pcd(path):
    raw, fields, count, _ = cloud.header(path)
    header = raw.decode("ascii").splitlines()
    t0 = next((float(line[7:]) for line in header if line.startswith("# t0 = ")), 0.0)
    leveled = "# FRAME map (+Z up)" in header
    if fields["DATA"] != ["binary"] or fields.get("HEIGHT", ["1"]) != ["1"]:
        raise ValueError("需要未组织的二进制 PCD（DATA binary，HEIGHT 1）")
    names = fields["FIELDS"]
    sizes = [int(v) for v in fields["SIZE"]]
    kinds = fields["TYPE"]
    counts = [int(v) for v in fields.get("COUNT", ["1"] * len(names))]
    stride, positions = 0, {}
    for name, size, kind, multiplicity in zip(names, sizes, kinds, counts):
        if name in ("x", "y", "z"):
            if (size, kind, multiplicity) != (4, "F", 1) or name in positions:
                raise ValueError("PCD 需要单精度 x、y、z 坐标")
            positions[name] = stride
        stride += size * multiplicity
    if (
        len(positions) != 3
        or count < 1
        or count != int(fields["WIDTH"][0])
        or path.stat().st_size != len(raw) + count * stride
        or not np.isfinite(t0)
    ):
        raise ValueError("PCD 的坐标、点数或记录长度无效")
    dtype = np.dtype(
        {
            "names": list("xyz"),
            "formats": ["<f4"] * 3,
            "itemsize": stride,
            "offsets": [positions[k] for k in "xyz"],
        }
    )
    data = np.fromfile(path, dtype=dtype, offset=len(raw))
    xyz = np.column_stack([data[key] for key in "xyz"])
    if not np.isfinite(xyz).all():
        raise ValueError("点云包含非有限坐标")
    return xyz, data, header, t0, leveled


def _level_legacy(work, frame, data, xyz, header, trajectory):
    transform = map_frame({"frame": frame})
    rot = transform[:3, :3]
    q = np.asarray(frame["quaternion_xyzw"])
    xyz[:] = xyz @ rot.T
    for axis, field in enumerate("xyz"):
        data[field] = xyz[:, axis]
    header = [line for line in header if not line.startswith("# FRAME")]
    index = next((n for n, s in enumerate(header) if s.startswith("VERSION ")), 0)
    header.insert(index, "# FRAME map (+Z up)")
    for n, line in enumerate(header):
        if line.startswith("VIEWPOINT "):
            header[n] = "VIEWPOINT 0 0 0 " + " ".join(
                format(v, ".12g") for v in np.roll(q, 1)
            )
    with (work / "map.pcd").open("wb") as f:
        f.write(("\n".join(header) + "\n").encode("ascii"))
        data.tofile(f)
    trajectory[:, 1:4] = trajectory[:, 1:4] @ rot.T
    corrected = product(q, trajectory[:, 4:8])
    trajectory[:, 4:8] = corrected / np.linalg.norm(corrected, axis=1, keepdims=True)
    np.savetxt(
        work / "trajectory.csv",
        trajectory,
        fmt="%.6f",
        delimiter=",",
        header="t,x,y,z,qx,qy,qz,qw",
        comments="",
    )


def _raster(work):
    """Read a standard Nav2 trinary image without opening any path from the YAML."""
    cfg = yaml.safe_load((work / "map.yaml").read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict) or cfg.get("image") not in ("map.pgm", "./map.pgm"):
        raise ValueError("map.yaml 必须引用包内同路径下的 map.pgm")
    origin = [float(i) for i in cfg["origin"]]
    res = float(cfg["resolution"])
    if (
        len(origin) != 3
        or not np.isfinite(origin).all()
        or abs(origin[2]) > 1e-8
        or not 0 < res < 100
        or cfg.get("mode", "trinary") != "trinary"
        or cfg.get("negate", 0) != 0
    ):
        raise ValueError("仅支持原点偏航为 0 的 Nav2 三态地图")
    if (work / "map.pgm").stat().st_size > MAX_CELLS + 65536:
        raise ValueError("栅格尺寸超出工作台范围")
    pgm = (work / "map.pgm").read_bytes()
    fields = rb"(?:\s|#[^\n]*\n)+"
    header = re.match(
        rb"P5" + fields + rb"(\d+)" + fields + rb"(\d+)" + fields + rb"255(?:\r\n|\s)",
        pgm[:65536],
    )
    if not header:
        raise ValueError("PGM 应为 8 位二进制 P5")
    w, h = map(int, header.groups())
    if w * h != len(pgm) - header.end() or not 0 < w * h <= MAX_CELLS:
        raise ValueError("栅格尺寸异常或超出工作台范围")
    pixels = np.frombuffer(pgm, np.uint8, offset=header.end()).reshape(h, w)
    if not np.isin(pixels, [0, 205, 254]).all():
        raise ValueError("只支持 0、205、254 三态 PGM")
    return pixels, origin[:2], res


def _write_raster(work, pixels, origin, res):
    h, w = pixels.shape
    data = f"P5\n{w} {h}\n255\n".encode() + pixels.tobytes()
    cfg = (
        f"image: map.pgm\nmode: trinary\nresolution: {res}\n"
        f"origin: {json.dumps([*origin, 0.0])}\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n"
    )
    (work / "map.pgm").write_bytes(data)
    (work / "map.yaml").write_text(cfg, encoding="utf-8")


def _project(xyz, floor, res, lo, hi, model=None):
    xy = np.floor(xyz[:, :2].astype(np.float64) / res)
    spans = np.ptp(xy, axis=0) + 3
    if np.prod(spans) > MAX_CELLS:
        raise ValueError("点云平面范围过大，请确认 PCD 坐标使用米")
    start = xy.min(axis=0) - 1
    x, y = (xy - start).astype(int).T
    w, h = map(int, spans)
    grid = np.full((h, w), UNKNOWN, np.uint8)
    if floor is None:
        return grid, (start * res).tolist()
    if model is not None:
        floor = height_at(model, xyz[:, 0].astype(float), xyz[:, 1].astype(float))
    # Match the editor's nearest-millimetre classification, including both
    # boundaries and float32 rounding of points recorded exactly on them.
    mm = np.floor((xyz[:, 2].astype(float) - floor) * 1000 + .5)
    for mask, value in (
        ((mm >= -35) & (mm < 35), FREE),
        ((mm >= lo * 10) & (mm < hi * 10), OCCUPIED),
    ):
        grid[h - 1 - y[mask], x[mask]] = value
    origin = (start * res).tolist()
    return protect_steps(grid, origin, res, model), origin


def _floor(work, transform, expected):
    estimator = GroundEstimator()
    for _, origin, cloud in scan_bag.registered(work, transform, expected, stride=5):
        estimator.observe(origin, cloud[:, :3])
    return estimator.estimate_model()


def frames(work):
    """Yield (absolute seconds, sensor origin, Nx4 XYZI), in the leveled map frame."""
    work = Path(work)
    meta = _json(work / REPORT)
    if not meta.get("can_rebuild"):
        raise ValueError("需要含配准点云和位姿的完整调平录包")
    yield from scan_bag.registered(
        work, map_frame({"frame": meta["alignment"]}), meta["frames"]
    )


def _ray(work, meta, lo, hi, progress):
    grid = Grid(meta["res"], hi / 100.0, meta["floor"], low=lo / 100.0,
                ground_model=meta.get("ground_model"))
    expected = meta["frames"]
    transform = map_frame({"frame": meta["alignment"]})
    for _, origin, cloud in scan_bag.registered(work, transform, expected):
        grid.add(origin, cloud[:, :3])
        if grid.frames % 100 == 0:
            progress(
                f"已处理 {grid.frames} 帧" + (f"，共 {expected} 帧" if expected else "")
            )
    pixels, origin = grid.raster()
    return pixels, origin[:2], grid.frames


def _place(pixels, origin, meta):
    """Rebuild at the same grid origin, so a manual label never moves with cropping."""
    dx, dy = np.rint((np.array(origin) - meta["origin"]) / meta["res"]).astype(int)
    out = np.full((meta["height"], meta["width"]), UNKNOWN, np.uint8)
    h, w = pixels.shape
    x0, y0 = max(dx, 0), max(dy, 0)
    x1, y1 = min(dx + w, meta["width"]), min(dy + h, meta["height"])
    if x1 <= x0 or y1 <= y0:
        raise ValueError("重建结果与原始地图范围不重叠")
    out[::-1][y0:y1, x0:x1] = pixels[::-1][y0 - dy : y1 - dy, x0 - dx : x1 - dx]
    return out


def _save(work, meta):
    (work / REPORT).write_text(
        json.dumps(meta, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    return meta


def rebuild(work, lo, hi, progress=print, method="ray"):
    work = Path(work)
    meta = _json(work / REPORT)
    if not meta.get("can_rebuild"):
        raise ValueError("当前项目没有可用于重建的原始录包")
    if meta["floor"] is None:
        raise ValueError("无法可靠识别地面，保留原图。请补扫地面或用指定地面高度的扫描包。")
    if not (
        isinstance(lo, int) and isinstance(hi, int) and 0 <= lo < hi and 20 <= hi <= 300
    ):
        raise ValueError(
            "高度上下限应为整数厘米，且 0 ≤ 下限 < 上限，上限在 20 至 300 之间"
        )
    if method == "octomap":
        if __package__:
            from .octo_grid import raster
        else:
            from octo_grid import raster
        progress("按录包逐帧更新 OctoMap")
        pixels, origin, frames_seen = raster(frames(work), meta, lo, hi, progress)
    elif method == "ray":
        progress("按原始录包重新计算射线净空")
        pixels, origin, frames_seen = _ray(work, meta, lo, hi, progress)
    else:
        raise ValueError("未知的录包建图方式")
    _write_raster(work, _place(pixels, origin, meta), meta["origin"], meta["res"])
    meta.update(lo=lo, hi=hi, frames=frames_seen, grid_method=method)
    return _save(work, meta)


def load(source, work, progress=print):
    """Import a single scan into a newly allocated directory, never modify the source."""
    try:
        return _load(Path(source), Path(work), progress)
    except (
        BadZipFile,
        KeyError,
        TypeError,
        IndexError,
        sqlite3.Error,
        struct.error,
        yaml.YAMLError,
    ) as exc:
        raise ValueError(f"扫描包数据缺失或格式无效（{type(exc).__name__}）") from exc


def _load(source, work, progress):
    progress("读取点云、轨迹和扫描包")
    files = _extract(source, work)
    pcd = work / "map.pcd"
    unpacked = cloud.decompress_pcl(pcd, work / "unpacked.pcd")
    if unpacked != pcd:
        unpacked.replace(pcd)
    bag = any(n.endswith(".db3") for n in files)
    scan = _json(work / "scan.json")
    exported = _json(work / "processing.json")
    desc = _json(work / "grid.json")
    stats = scan.get("map_preview") or _json(work / "map-stats.json")
    xyz, data, header, t0, leveled = _pcd(work / "map.pcd")
    track_path = work / "trajectory.csv"
    trajectory = None
    if track_path.is_file():
        with track_path.open(encoding="utf-8-sig") as f:
            if f.readline().strip() != "t,x,y,z,qx,qy,qz,qw":
                raise ValueError("无法读取轨迹 CSV 的列名")
            trajectory = np.loadtxt(f, delimiter=",", ndmin=2)
        if (
            trajectory.shape[1] != 8
            or not len(trajectory)
            or not np.isfinite(trajectory).all()
            or np.any(np.diff(trajectory[:, 0]) <= 0)
        ):
            raise ValueError("轨迹 CSV 存在无效位姿或时间戳")
    frame = stats.get("frame") or exported.get("alignment") or {}
    expected = int(
        scan.get("topics", {}).get(
            scan_bag.CLOUD, stats.get("scans", exported.get("frames", 0))
        )
    )
    supplied = "map.pgm" in files and "map.yaml" in files
    if bag and not frame:
        if leveled:
            raise ValueError("已有调平点云缺少对应的录包坐标变换，请携带原始 scan.json")
        progress("根据录包 IMU 调平旧版点云和轨迹")
        _, trajectory = scan_bag.poses(work)
        frame = scan_bag.level(work, trajectory)
        _level_legacy(work, frame, data, xyz, header, trajectory)
        leveled, supplied = True, False
    transform = map_frame({"frame": frame}) if bag else None
    leveled = bool(leveled or frame.get("z_axis") == "up" or exported.get("leveled"))
    floor = desc.get("floor_z_m", exported.get("floor"))
    model = desc.get("ground_model", exported.get("ground_model"))
    # Refit pre-model Pi archives, even when the old slice appeared mostly
    # free. A slice through the ceiling can look perfectly traversable.
    legacy = bag and not exported and desc.get("floor_source") in ("recording", "auto") and model is None
    if model is not None:
        model = validated_model(model)
    elif legacy or (floor is None and "floor" not in exported):
        if bag:
            progress("从配准帧与同步雷达位置估计地面")
            model = _floor(work, transform, expected)
        if model is None and (not bag or trajectory is not None):
            progress("从点云复核地面")
            model = from_cloud(xyz, trajectory)
        # An unsupported automatic height must never pass for a manual input.
        floor = None
    if model is not None:
        floor = model["reference"][2]
    if floor is not None:
        floor = float(floor)
        if not np.isfinite(floor):
            raise ValueError("地图地面高度无效")
    lo = int(exported.get("lo", round(desc.get("minimum_obstacle_m", 0.04) * 100)))
    hi = int(exported.get("hi", round(desc.get("height_m", 0.25) * 100)))
    duration = float(
        exported.get(
            "duration",
            trajectory[-1, 0] - trajectory[0, 0] if trajectory is not None else 0.0,
        )
    )
    if not np.isfinite(duration) or duration < 0:
        raise ValueError("录包时长无效")
    meta = dict(
        id=str(scan.get("id") or exported.get("id") or source.stem),
        files=files,
        note=str(scan.get("note") or exported.get("note") or ""),
        recording=str(scan.get("replay_title") or exported.get("recording") or ""),
        acquisition=str(scan.get("source") or exported.get("acquisition") or ""),
        has_bag=bag,
        can_rebuild=bag,
        frame="map" if leveled else "pcd",
        leveled=leveled,
        alignment=frame,
        points=len(xyz),
        t0=t0,
        floor=floor,
        res=0.05,
        lo=lo,
        hi=hi,
        frames=expected,
        duration=duration,
    )
    if model is not None:
        meta["ground_model"] = model
    if supplied:
        pixels, origin, res = _raster(work)
        meta.update(res=res, grid_method="original")
        if legacy and model is not None:
            # The packaged raster remains selectable, with its exact original
            # pixels. Use a new ray grid by default, preserving the same XY frame.
            progress("按新地面重建旧版录包，保留包内栅格")
            rebuilt, offset, count = _ray(work, meta, lo, hi, progress)
            # Take the union once on import. The previous bad height may have
            # clipped an entire corridor out of the original PGM's bounds.
            dx, dy = np.rint((np.asarray(offset) - origin) / res).astype(int)
            h, w = pixels.shape
            w = int(max(w, dx + rebuilt.shape[1]) - min(dx, 0))
            h = int(max(h, dy + rebuilt.shape[0]) - min(dy, 0))
            if h * w > MAX_CELLS:
                raise ValueError("新旧栅格合并范围过大，请检查包内地图原点")
            shared = [origin[0] + min(dx, 0) * res, origin[1] + min(dy, 0) * res]
            meta.update(width=w, height=h, origin=shared, frames=count,
                        grid_method="ray", legacy_grid=True)
            (work / "original.bin").write_bytes(_place(pixels, origin, meta).tobytes())
            origin = shared
            pixels = _place(rebuilt, offset, meta)
    elif bag and floor is not None:
        progress("逐帧读取配准点云与里程计，计算射线净空")
        pixels, origin, count = _ray(work, meta, lo, hi, progress)
        meta.update(frames=count, grid_method="ray")
    else:
        progress("从点云投影二维地图")
        pixels, origin = _project(xyz, floor, meta["res"], lo, hi, model)
        meta["grid_method"] = "projection"
    h, w = pixels.shape
    meta.update(width=w, height=h, origin=origin)
    if supplied and exported:
        points = exported.get("point_cloud", {}).get("exported_points", len(xyz))
        if points != len(xyz) or any(
            exported.get(k, meta[k]) != meta[k]
            for k in ("width", "height", "origin", "res")
        ):
            raise ValueError("processing.json 与地图的点数、栅格尺寸或坐标不一致")
    backend = exported.get("backend")
    method = exported.get("grid_method") if supplied else meta["grid_method"]
    meta["sourceBackend"] = backend if backend in ("fusion", "loop", "kiss") else "original"
    if meta["sourceBackend"] in ("loop", "kiss"):
        details = exported.get("reconstruction", exported)
        meta["reconstruction"] = {
            k: details[k] for k in (
                "pairs", "accepted_loops", "max_trajectory_shift_m", "voxel_m",
                "anchor_stamp_ns", "pose_stamp_ns", "profile", "intensity_preserved",
            ) if k in details
        }
    meta["sourceGridMethod"] = method if method in ("ray", "projection", "octomap") else "original"
    _write_raster(work, pixels, origin, meta["res"])
    return _save(work, meta)
