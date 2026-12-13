"""Read completed maps and level the phone view of pre-Z-up FAST-LIO scans."""

from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfileobj
from struct import Struct
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np

from gravity_frame import GravityUnavailable, level_map


VIEW_HEADER = Struct('<4sII32s')
MAX_POINTS = 1_200_000
MAX_POSES = 200_000


@contextmanager
def recording_bag(archive, folder, scan_id):
    bag = folder / 'bag'
    if folder.name == scan_id and (bag / 'metadata.yaml').is_file() and any(bag.glob('*.db3')):
        yield bag
        return
    # The original scan folder may have been removed after its ZIP was copied.
    members = [name for name in archive.namelist() if Path(name).parent == Path('bag')
               and name.endswith('.db3')]
    if not members or 'bag/metadata.yaml' not in archive.namelist():
        raise GravityUnavailable('缺少原始 IMU 录包')
    with TemporaryDirectory(prefix='t100-view-') as temp:
        bag = Path(temp) / 'bag'
        bag.mkdir()
        for name in ['bag/metadata.yaml', *members]:
            with archive.open(name) as src, (bag / Path(name).name).open('wb') as dst:
                copyfileobj(src, dst, length=1024*1024)
        yield bag


@lru_cache(maxsize=1)
def saved_view(archive_path, checksum, intensity=False):
    # The checksum is part of the cache key so a recovered archive replaces its previous view.
    with ZipFile(archive_path) as archive, archive.open('map.pcd') as cloud:
        header = {}
        is_z_up = False
        for _ in range(24):
            line = cloud.readline(256).split()
            if not line:
                raise ValueError('Incomplete PCD header')
            if line == [b'#', b'FRAME', b'map', b'(+Z', b'up)']:
                is_z_up = True
            header[line[0]] = line[1:]
            if line[0] == b'DATA':
                break
        if header.get(b'DATA') != [b'binary'] or header.get(b'FIELDS') != [b'x', b'y', b'z', b'intensity', b't']:
            raise ValueError('Unexpected PCD layout')
        points = int(header[b'POINTS'][0])
        if not 0 <= points <= MAX_POINTS:
            raise ValueError('Too many points for the phone viewer')
        raw = cloud.read(points*20 + 1)
        records = np.frombuffer(raw, dtype='<f4').reshape(points, 5)
        xyz = records[:, :3]
        with archive.open('trajectory.csv') as trajectory:
            # The estimator interpolates epoch timestamps, which need float64 precision.
            timed = np.loadtxt(trajectory, delimiter=',', skiprows=1, usecols=range(8),
                               dtype=np.float64, ndmin=2, max_rows=MAX_POSES+1)
        if len(timed) == 0 or len(timed) > MAX_POSES:
            raise ValueError('Unsupported trajectory length')
        if not np.isfinite(xyz).all() or not np.isfinite(timed).all():
            raise ValueError('Saved view contains non-finite coordinates')
        if not is_z_up and 'scan.json' in archive.namelist():
            with archive.open('scan.json') as report:
                info = json.load(report)
            frame = (info.get('map_preview') or {}).get('frame') or {}
            if (info.get('source') == 'live' and info.get('frontend') == 'FAST-LIO'
                    and frame.get('z_axis') != 'up'):
                try:
                    with recording_bag(archive, Path(archive_path).parent, info.get('id')) as bag:
                        aligned = xyz.copy()
                        level_map(bag, aligned, timed)
                        xyz = aligned
                except (GravityUnavailable, OSError, RuntimeError, ImportError) as exc:
                    print(f"保存预览 {info.get('id', '')} 沿用原坐标：{exc}", flush=True)
    poses = timed[:, 1:8].astype('<f4')
    # Keep legacy clients byte-for-byte compatible, including the checksum.
    if intensity:
        xyzi = records[:, :4].copy()
        xyzi[:, :3] = xyz
        point_bytes = xyzi.tobytes()
    else:
        point_bytes = xyz.tobytes()
    pose_bytes = poses.tobytes()
    digest = sha256(point_bytes)
    digest.update(pose_bytes)
    return VIEW_HEADER.pack(b'T1S2' if intensity else b'T1S1', points, len(poses), digest.digest()), point_bytes, pose_bytes
