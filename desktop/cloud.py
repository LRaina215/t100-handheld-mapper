"""Lossless map editing and optional multi-observation voxel fusion."""

import json
import re
import struct
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

MAX_POINTS = 5_000_000


def header(path):
    raw = bytearray()
    fields = {}
    with path.open("rb") as stream:
        while len(raw) < 65536:
            line = stream.readline(65536)
            if not line:
                break
            raw.extend(line)
            parts = line.split(b"#", 1)[0].decode("ascii").split()
            if parts:
                fields[parts[0].upper()] = parts[1:]
                if parts[0].upper() == "DATA":
                    break
    if not all(
        fields.get(k) for k in ("DATA", "FIELDS", "SIZE", "TYPE", "POINTS", "WIDTH")
    ):
        raise ValueError("PCD 文件头不完整")
    names = fields["FIELDS"]
    counts = list(map(int, fields.get("COUNT", ["1"] * len(names))))
    sizes = list(map(int, fields["SIZE"]))
    if (
        not len(names) == len(counts) == len(sizes) == len(fields["TYPE"])
        or min(counts + sizes) < 1
        or any(
            not (
                kind in ("I", "U")
                and size in (1, 2, 4, 8)
                or kind == "F"
                and size in (2, 4, 8)
            )
            for kind, size in zip(fields["TYPE"], sizes)
        )
    ):
        raise ValueError("PCD 字段宽度有误")
    n = int(fields["POINTS"][0])
    widths = [a * b for a, b in zip(counts, sizes)]
    if not 0 < n <= MAX_POINTS or sum(widths) > 1024 or n * sum(widths) > 640 * 1024**2:
        raise ValueError("单张地图支持 1 至 500 万点，点记录总大小不超过 640 MiB")
    return bytes(raw), fields, n, widths


def decompress_pcl(source, dest):
    """PCL binary_compressed uses LZF and stores fields in separate blocks."""
    raw, fields, n, widths = header(source)
    if fields["DATA"] != ["binary_compressed"]:
        return source
    with source.open("rb") as f:
        f.seek(len(raw))
        prefix = f.read(8)
        if len(prefix) != 8:
            raise ValueError("PCD 压缩数据缺失")
        packed, total = struct.unpack("<II", prefix)
        if (
            total != n * sum(widths)
            or packed > 2 * total + 256
            or packed != source.stat().st_size - len(raw) - 8
        ):
            raise ValueError("PCD 压缩长度无效")
        data = f.read(packed)
    out = bytearray()
    p = 0
    while p < packed:
        ctrl = data[p]
        p += 1
        if ctrl < 32:
            length = ctrl + 1
            out.extend(data[p : p + length])
            p += length
        else:
            length = ctrl >> 5
            if p + (2 if length == 7 else 1) > packed:
                raise ValueError("PCD 压缩数据缺失")
            if length == 7:
                length += data[p]
                p += 1
            length += 2
            offset = ((ctrl & 31) << 8) + data[p] + 1
            p += 1
            if offset > len(out):
                raise ValueError("PCD 压缩数据无效")
            chunk = (
                out[-offset:][:length]
                if offset <= length
                else out[len(out) - offset : len(out) - offset + length]
            )
            out.extend((chunk * ((length + offset - 1) // offset))[:length])
        if len(out) > total:
            raise ValueError("PCD 展开长度无效")
    if len(out) != total or p != packed:
        raise ValueError("PCD 压缩数据缺失")
    rows = np.empty((n, sum(widths)), dtype="u1")
    i = 0
    for width in widths:
        rows[:, i : i + width] = np.frombuffer(
            out, "u1", count=n * width, offset=i * n
        ).reshape(n, width)
        i += width
    with dest.open("wb") as f:
        f.write(
            re.sub(rb"(?im)^([ \t]*DATA[ \t]+)binary_compressed\b", rb"\1binary", raw)
        )
        rows.tofile(f)
    return dest


def cloud_view(path):
    raw, fields, n, widths = header(path)
    size = sum(widths)
    if fields["DATA"] != ["binary"] or len(raw) + size * n != path.stat().st_size:
        raise ValueError("PCD 记录数量或编码无效")
    data = np.memmap(path, dtype="u1", mode="r", offset=len(raw), shape=(n, size))
    view = np.zeros((n, 5), dtype="<f4")
    for j, name in enumerate(["x", "y", "z", "intensity", "t"]):
        if j >= 3 and name not in fields["FIELDS"]:
            continue
        k = fields["FIELDS"].index(name)
        typ = {"F": "f", "I": "i", "U": "u"}[fields["TYPE"][k]]
        view[:, j] = np.ndarray(
            n,
            dtype="<" + typ + fields["SIZE"][k],
            buffer=data,
            offset=sum(widths[:k]),
            strides=(size,),
        )
    if not np.isfinite(view[:, :3]).all():
        raise ValueError("PCD 中含无效坐标，请先去除非有限点")
    view[:, 3:] = np.nan_to_num(view[:, 3:], nan=0, posinf=0, neginf=0)
    return view


def grid_bytes(path, meta):
    with path.open("rb") as f:
        if f.readline().strip() != b"P5":
            raise ValueError("栅格需要为 P5 格式")
        values = []
        while len(values) < 3:
            line = f.readline()
            if not line:
                raise ValueError("PGM 文件头不完整")
            values.extend(line.split(b"#", 1)[0].split())
        data = f.read()
    if (
        list(map(int, values)) != [meta["width"], meta["height"], 255]
        or len(data) != meta["width"] * meta["height"]
    ):
        raise ValueError("PGM 栅格尺寸不匹配")
    return data


def fuse(work, meta, progress):
    """Retain the first measured return in voxels seen in at least two frames."""
    if __package__:
        from .scanio import frames
    else:
        from scanio import frames
    from bag_to_pcd import write_pcd

    path = work / "stable.pcd"
    if path.exists():
        return path
    # Reduce within each frame first. Sorted key merges keep first observation
    # and sum distinct frame votes without loading the full bag into memory.
    previous = None
    batch = []
    origin = meta["t0"]
    scale = 0.05

    def merge(parts):
        keys = np.concatenate([p[0] for p in parts])
        data = np.concatenate([p[1] for p in parts])
        votes = np.concatenate([p[2] for p in parts])
        order = keys.argsort(kind="stable")
        keys = keys[order]
        start = np.r_[0, 1 + np.flatnonzero(keys[1:] != keys[:-1])]
        return keys[start], data[order[start]], np.add.reduceat(votes[order], start)

    for i, (stamp, _, points) in enumerate(frames(work)):
        if i % 30 == 0:
            progress(f"多帧融合，已读取 {i} 帧")
        if not len(points):
            continue
        q = np.floor(points[:, :3].astype(float) / scale).astype("i8")
        if q.max() >= 2**20 or q.min() < -(2**20):
            raise ValueError("点云超出支持的坐标范围")
        q += 2**20
        keys = (q[:, 0] << 42) | (q[:, 1] << 21) | q[:, 2]
        keys, first = np.unique(keys, return_index=True)
        xyzt = np.empty((len(keys), 5), dtype="<f4")
        xyzt[:, :4] = points[first, :4]
        xyzt[:, 4] = stamp - origin
        batch.append((keys, xyzt, np.ones(len(keys), "i4")))
        if len(batch) >= 80:
            previous = merge(([previous] if previous else []) + batch)
            batch = []
    if not previous and not batch:
        raise ValueError("没有有效配准帧")
    _, points, votes = merge(([previous] if previous else []) + batch)
    kept = points[votes >= 2]
    if not 0 < len(kept) <= MAX_POINTS:
        raise ValueError("多帧融合结果为空或超过 500 万点")
    kept = kept[np.argsort(kept[:, 4], kind="stable")]
    tmp = work / "fusion.tmp"
    # Use the same leveled viewpoint as the Pi's original PCD.
    rotation = meta["alignment"].get("quaternion_xyzw", [0, 0, 0, 1])
    write_pcd(tmp, kept, origin, {"quaternion_xyzw": rotation})
    tmp.replace(path)
    return path


def export(work, meta, cloud, body, lo, hi, method, backend):
    raw, _, n, widths = header(cloud)
    w, h = meta["width"], meta["height"]
    if len(body) != n + w * h or not 0 <= lo < hi <= 300:
        raise ValueError("选区、地图或净高参数不匹配")
    if method not in ("original", "projection", "ray", "octomap"):
        raise ValueError("未知的栅格处理方式")
    bits = np.frombuffer(body, dtype="u1", count=n)
    pixels = body[n:]
    if bits.max() > 1 or not set(pixels) <= {0, 205, 254}:
        raise ValueError("编辑状态无效")
    count = n - int(bits.sum())
    if not count:
        raise ValueError("没有可导出的点，请撤销清空操作")
    out = work / "export.zip"
    info = {
        k: meta[k]
        for k in [
            "id",
            "origin",
            "res",
            "width",
            "height",
            "floor",
            "ground_model",
            "leveled",
            "frame",
            "alignment",
            "t0",
            "duration",
            "frames",
            "acquisition",
            "recording",
            "note",
            "reconstruction",
        ]
        if k in meta
    }
    # Reopening an exported ZIP makes it the new session's original input.
    # Preserve how that map was created unless the user chose a new method.
    info.update(
        version="1.0.2",
        grid_method=meta["sourceGridMethod"] if method == "original" else method,
        backend=meta["sourceBackend"] if backend == "original" else backend,
        lo=lo,
        hi=hi,
        point_cloud={"input_points": n, "exported_points": count, "removed": n - count},
    )
    xyz = list(meta["origin"][:2]) + [0.0]
    yaml = (
        "image: map.pgm\nmode: trinary\nresolution: "
        + str(meta["res"])
        + "\norigin: "
        + json.dumps(xyz)
        + "\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n"
    )
    with ZipFile(out, "w", ZIP_DEFLATED, compresslevel=2) as archive:
        if count == n:
            archive.write(cloud, "map.pcd")
        else:
            for key, value in [(b"POINTS", count), (b"WIDTH", count), (b"HEIGHT", 1)]:
                raw = re.sub(
                    rb"(?im)^[ \t]*" + key + rb"[ \t]+\d+",
                    key + b" " + str(value).encode(),
                    raw,
                )
            records = np.memmap(
                cloud,
                dtype="u1",
                mode="r",
                offset=cloud.stat().st_size - sum(widths) * n,
                shape=(n, sum(widths)),
            )
            with archive.open("map.pcd", "w") as stream:
                stream.write(raw)
                for i in range(0, n, 100000):
                    stream.write(
                        records[i : i + 100000][bits[i : i + 100000] == 0].tobytes()
                    )
        archive.writestr("map.pgm", f"P5\n{w} {h}\n255\n".encode() + pixels)
        archive.writestr("map.yaml", yaml)
        if (work / "trajectory.csv").is_file():
            archive.write(work / "trajectory.csv", "trajectory.csv")
        archive.writestr(
            "processing.json",
            json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False),
        )
    return out
