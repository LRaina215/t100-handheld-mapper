"""Serve the exact float coordinates and poses inside a completed scan ZIP."""

from functools import lru_cache
from hashlib import sha256
from struct import Struct
from zipfile import ZipFile

import numpy as np


VIEW_HEADER = Struct('<4sII32s')
MAX_POINTS = 1_200_000
MAX_POSES = 200_000


@lru_cache(maxsize=1)
def saved_view(archive_path, checksum):
    # The checksum is part of the cache key so a recovered archive replaces its previous view.
    with ZipFile(archive_path) as archive, archive.open('map.pcd') as cloud:
        header = {}
        for _ in range(24):
            line = cloud.readline(256).split()
            if not line:
                raise ValueError('Incomplete PCD header')
            header[line[0]] = line[1:]
            if line[0] == b'DATA':
                break
        if header.get(b'DATA') != [b'binary'] or header.get(b'FIELDS') != [b'x', b'y', b'z', b'intensity', b't']:
            raise ValueError('Unexpected PCD layout')
        points = int(header[b'POINTS'][0])
        if not 0 <= points <= MAX_POINTS:
            raise ValueError('Too many points for the phone viewer')
        raw = cloud.read(points*20 + 1)
        xyz = np.frombuffer(raw, dtype='<f4').reshape(points, 5)[:, :3]
        with archive.open('trajectory.csv') as trajectory:
            poses = np.loadtxt(trajectory, delimiter=',', skiprows=1, usecols=range(1, 8),
                               dtype='<f4', ndmin=2, max_rows=MAX_POSES+1)
    if len(poses) == 0 or len(poses) > MAX_POSES:
        raise ValueError('Unsupported trajectory length')
    if not np.isfinite(xyz).all() or not np.isfinite(poses).all():
        raise ValueError('Saved view contains non-finite coordinates')
    point_bytes = xyz.tobytes()
    pose_bytes = poses.tobytes()
    digest = sha256(point_bytes)
    digest.update(pose_bytes)
    return VIEW_HEADER.pack(b'T1S1', points, len(poses), digest.digest()), point_bytes, pose_bytes
