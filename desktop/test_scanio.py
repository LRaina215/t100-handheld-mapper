"""Offline replay tests using a tiny, freely generated ROS 2 SQLite bag."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

if __package__:
    from . import cloud, scan_bag, scanio
else:
    import cloud, scan_bag, scanio


def cdr(topic, ticks, points):
    """A stationary unit with +Y up in camera_init, sampling every 10 ms."""
    msg = bytearray()

    def put(fmt, *values, align=4):
        msg.extend(bytes(-len(msg) % align))
        msg.extend(struct.pack("<" + fmt, *values))

    def string(value):
        put("I", len(value) + 1)
        msg.extend(value + b"\0")

    put("iI", 10, ticks * 10_000_000)
    string(b"camera_init")
    if topic == scan_bag.IMU:
        put("37d", *([0.0] * 25 + [0.0, 9.80665, 0.0] + [0.0] * 9), align=8)
    elif topic == scan_bag.ODOM:
        string(b"body")
        put("85d", *([0.0] * 6 + [1.0] + [0.0] * 78), align=8)
    else:
        put("III", 1, len(points), 4)
        for i, name in enumerate((b"x", b"y", b"z", b"intensity")):
            string(name)
            put("IB", i * 4, 7)
            put("I", 1)
        put("B", 0, align=1)
        row = points.tobytes() + bytes(8)  # row padding is permitted
        put("III", 16, len(row), len(row))
        msg.extend(row + b"\1")
    return b"\x00\x01\0\0" + msg


def sample(root, missing_pose=False):
    db = root / "bag_0.db3"
    # At 4, 8 and 25 cm over a measured ground plane.
    points = np.array(
        [
            [1.025, -0.96, -0.025, 24],
            [1.525, -0.92, -0.025, 25],
            [2.025, -0.75, -0.025, 26],
        ],
        dtype="<f4",
    )
    with closing(sqlite3.connect(db)) as con:
        con.executescript(
            "CREATE TABLE topics(id, name, type, serialization_format);"
            "CREATE TABLE messages(timestamp, topic_id, data);"
        )
        for key, (topic, kind) in enumerate(scan_bag.TYPES.items()):
            con.execute(
                'INSERT INTO topics VALUES (?, ?, ?, "cdr")', (key, topic, kind)
            )
            for ticks in range(0, 31, 1 if topic == scan_bag.IMU else 10):
                if missing_pose and topic == scan_bag.ODOM and ticks == 10:
                    continue
                con.execute(
                    "INSERT INTO messages VALUES (?, ?, ?)",
                    (ticks, key, cdr(topic, ticks, points)),
                )
        con.commit()
    header = (
        b"# t0 = 10.0\nVERSION 0.7\nFIELDS x y z intensity\nSIZE 4 4 4 4\n"
        b"TYPE F F F F\nWIDTH 3\nHEIGHT 1\nPOINTS 3\nDATA binary\n"
    )
    source = root / "scan.zip"
    with ZipFile(source, "w", ZIP_DEFLATED) as z:
        z.writestr("scan/map.pcd", header + points.tobytes())
        z.writestr("scan/grid.json", json.dumps({"floor_z_m": -1.0}))
        z.writestr("scan/bag/metadata.yaml", "relative_file_paths: [../../other.db3]")
        z.write(db, "scan/bag/bag_0.db3")
    return source


class ReplayTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.work = self.root / "地图"
        self.work.mkdir()

    def test_legacy_imu_correction_and_rebuild(self):
        meta = scanio.load(sample(self.root), self.work, lambda _: None)
        self.assertEqual(
            (meta["frames"], meta["t0"], meta["grid_method"]), (4, 10.0, "ray")
        )
        self.assertTrue(meta["leveled"])
        points = cloud.cloud_view(self.work / "map.pcd")
        np.testing.assert_allclose(points[:, 1], 0.025)
        np.testing.assert_allclose(points[:, 2], [-0.96, -0.92, -0.75])
        self.assertEqual(points[:, 3].tolist(), [24, 25, 26])
        frames = list(scanio.frames(self.work))
        self.assertEqual(len(frames), 4)
        np.testing.assert_allclose(frames[-1][2], points[:, :4])
        before = cloud.grid_bytes(self.work / "map.pgm", meta)
        self.assertEqual(before.count(0), 2)  # lower inclusive and upper exclusive
        with self.assertRaises(ValueError):
            scanio.rebuild(self.work, 25, 25)
        self.assertEqual(before, cloud.grid_bytes(self.work / "map.pgm", meta))
        after = scanio.rebuild(self.work, 8, 25, lambda _: None)
        self.assertEqual(after["origin"], meta["origin"])
        self.assertEqual(cloud.grid_bytes(self.work / "map.pgm", after).count(0), 1)
        scanio.rebuild(self.work, 4, 25, lambda _: None)
        self.assertEqual(before, cloud.grid_bytes(self.work / "map.pgm", meta))

    def test_missing_pose_is_not_interpolated(self):
        with self.assertRaisesRegex(ValueError, "配对"):
            scanio.load(sample(self.root, missing_pose=True), self.work, lambda _: None)

    def test_reimport_preserves_algorithm_names_and_checks_dimensions(self):
        meta = scanio.load(sample(self.root), self.work, lambda _: None)
        source = self.root / "result.zip"
        for width in (meta["width"], meta["width"] + 1):
            target = self.root / str(width)
            target.mkdir()
            with ZipFile(source, "w") as z:
                for name in ("map.pcd", "map.pgm", "map.yaml"):
                    z.write(self.work / name, name)
                z.writestr(
                    "processing.json",
                    json.dumps(
                        dict(meta, backend="fusion", grid_method="ray", width=width)
                    ),
                )
            if width == meta["width"]:
                result = scanio.load(source, target, lambda _: None)
                self.assertEqual(result["grid_method"], "original")
                self.assertEqual(result["sourceBackend"], "fusion")
                self.assertEqual(result["sourceGridMethod"], "ray")
                self.assertFalse(result["can_rebuild"])
            else:
                with self.assertRaisesRegex(ValueError, "processing.json"):
                    scanio.load(source, target, lambda _: None)

    def test_reject_external_files(self):
        source = sample(self.root)
        with ZipFile(source, "a") as z:
            z.writestr("..\\escape.pcd", "invalid")
        with self.assertRaisesRegex(ValueError, "无效路径"):
            scanio.load(source, self.work, lambda _: None)
        self.assertFalse((self.root / "escape.pcd").exists())
        (self.work / "map.yaml").write_text("image: ../other.pgm\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "包内"):
            scanio._raster(self.work)


if __name__ == "__main__":
    unittest.main()
