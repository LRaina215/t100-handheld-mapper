"""Exercise the desktop workbench over localhost, with no recorded scans."""

from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from urllib.parse import quote
from zipfile import ZipFile

from desktop import server
from desktop.test_scanio import sample


# Nonstandard field order, a three-element attribute, and sub-float32 timestamp
# offsets ensure that exporting the rendered XYZIT preview would fail this test.
HEADER = (
    b"# FRAME map (+Z up)\n# t0 = 123.0\nVERSION 0.7\n"
    b"FIELDS y ring x intensity z color t\nSIZE 4 2 4 1 4 1 8\n"
    b"TYPE F U F U F U F\nCOUNT 1 1 1 1 1 3 1\n"
    b"WIDTH 3\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS 3\nDATA binary\n"
)
ROWS = [
    struct.pack(
        "<fHfBf3Bd",
        1.25,
        i + 300,
        -1.75 + i / 2,
        i + 10,
        0.125 * i,
        i,
        128,
        255,
        i + 1e-12,
    )
    for i in range(3)
]
PCD = HEADER + b"".join(ROWS)
TRACK = b"t,x,y,z,qx,qy,qz,qw\n123,0,0,1,0,0,0,1\n124,0,1,1,0,0,0,1\n"
GRID = bytes([205, 254, 0, 254, 0, 205])


def scan_zip():
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        # Accepted spacing and case variants must also update on point removal.
        z.writestr(
            "test/map.pcd",
            PCD.replace(b"WIDTH", b"  WIDTH").replace(b"POINTS", b"points"),
        )
        z.writestr("test/map.pgm", b"P5\n3 2\n255\n" + GRID)
        z.writestr(
            "test/map.yaml", "image: map.pgm\norigin: [-2, 1, 0]\nresolution: 0.5\n"
        )
        z.writestr("test/trajectory.csv", TRACK)
    return buf.getvalue()


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.http = server.Server(("127.0.0.1", 0), server.Handler)
        self.addCleanup(self.http.server_close)
        thread = threading.Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.http.shutdown)

    def request(self, path, data=None, name=None, status=200):
        headers = {"X-T100": "1"}
        if name:
            headers["X-Name"] = quote(name)
        conn = HTTPConnection(*self.http.server_address, timeout=5)
        try:
            conn.request("POST" if data is not None else "GET", path, data, headers)
            response = conn.getresponse()
            result = response.read()
            self.assertEqual(response.status, status, result[:300])
            if response.getheader("Content-Type").startswith("application/json"):
                return json.loads(result)
            return result
        finally:
            conn.close()

    def upload(self, name, data, expected="ready"):
        key = self.request("/api/import", data, name)["id"]
        url = f"/api/{key}/"
        self.addCleanup(self.close_session, url)
        return url, self.wait(url, expected)

    def wait(self, url, expected="ready"):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            info = self.request(url + "info")
            if info["phase"] != "busy":
                self.assertEqual(info["phase"], expected, info["message"])
                return info["meta"]
            time.sleep(0.01)
        self.fail("Map operation did not finish")

    def close_session(self, url):
        self.request(url + "close", b"")
        self.request(url + "info", status=404)

    def test_edit_export_and_reimport(self):
        url, meta = self.upload("室内测试.zip", scan_zip())
        self.assertEqual(meta["sourceName"], "室内测试.zip")
        self.assertEqual(self.request(url + "grid"), GRID)
        self.assertEqual(self.request(url + "track"), TRACK)
        points = self.request(url + "points")
        self.assertEqual(
            struct.unpack_from("<5f", points, 20), (-1.25, 1.25, 0.125, 11, 1)
        )
        pixels = bytes([0, 254, 205, 254, 0, 205])
        output = self.request(url + "export?lo=8&hi=50", bytes([0, 1, 0]) + pixels)
        with ZipFile(BytesIO(output)) as z:
            edited = HEADER.replace(b"WIDTH 3", b"WIDTH 2").replace(
                b"POINTS 3", b"POINTS 2"
            )
            self.assertEqual(z.read("map.pcd"), edited + ROWS[0] + ROWS[2])
            self.assertEqual(z.read("trajectory.csv"), TRACK)
            self.assertEqual(
                json.loads(z.read("processing.json"))["point_cloud"]["removed"], 1
            )
        second, info = self.upload("edited.zip", output)
        self.assertNotEqual(url, second)
        self.assertEqual((info["points"], info["lo"], info["hi"]), (2, 8, 50))
        for field in (
            "id",
            "origin",
            "res",
            "width",
            "height",
            "floor",
            "t0",
            "leveled",
        ):
            self.assertEqual(info[field], meta[field], field)
        self.assertEqual(self.request(second + "grid"), pixels)
        self.assertEqual(self.request(second + "points"), points[:20] + points[40:])
        self.assertEqual(self.request(url + "points"), points)
        self.assertEqual(self.request(url + "grid"), GRID)

    def test_rebuild_fusion_and_second_export(self):
        with TemporaryDirectory() as folder:
            url, original = self.upload("source.zip", sample(Path(folder)).read_bytes())
        self.assertEqual(self.request(url + "grid").count(0), 2)
        self.request(url + "rebuild?lo=8&hi=25", b"")
        updated = self.wait(url)
        self.assertEqual(
            (updated["lo"], updated["hi"], updated["grid_method"]), (8, 25, "ray")
        )
        for key in ("id", "sourceName", "floor", "origin", "alignment"):
            self.assertEqual(updated[key], original[key])
        grid = self.request(url + "grid")
        self.assertEqual(grid.count(0), 1)
        self.request(url + "fusion", b"")
        self.wait(url)
        points = self.request(url + "points?backend=fusion")
        self.assertEqual(len(points), 3 * 20)
        data = bytes(3) + grid
        first = self.request(url + "export?backend=fusion", data)
        second, meta = self.upload("edited.zip", first)
        self.assertFalse(meta["has_bag"])
        self.assertEqual(
            (meta["sourceBackend"], meta["sourceGridMethod"]), ("fusion", "ray")
        )
        for key in (
            "id",
            "lo",
            "hi",
            "floor",
            "leveled",
            "alignment",
            "frame",
            "t0",
            "duration",
        ):
            self.assertEqual(meta[key], updated[key], key)
        self.assertEqual(self.request(second + "points"), points)
        self.assertEqual(self.request(second + "grid"), grid)
        again = self.request(second + "export?backend=original&method=original", data)
        with ZipFile(BytesIO(first)) as a, ZipFile(BytesIO(again)) as b:
            for name in a.namelist():
                self.assertEqual(a.read(name), b.read(name), name)
            rotation = updated["alignment"]["quaternion_xyzw"]
            pcd = a.read("map.pcd")
            view = pcd.split(b"VIEWPOINT ")[1].splitlines()[0].split()
            for value, angle in zip(view[3:], rotation[-1:] + rotation[:3]):
                self.assertAlmostEqual(float(value), angle)

    def test_octomap_roundtrip_and_recording_requirements(self):
        with TemporaryDirectory() as folder:
            url, original = self.upload("source.zip", sample(Path(folder)).read_bytes())
        before = self.request(url + "points")
        self.request(url + "rebuild?lo=4&hi=25&method=octomap", b"")
        result = self.wait(url)
        for key in ("origin", "width", "height", "floor", "res", "frames"):
            self.assertEqual(result[key], original[key], key)
        self.assertEqual(result["grid_method"], "octomap")
        grid = self.request(url + "grid")
        self.assertEqual(len(grid), result["width"] * result["height"])
        self.assertIn(0, grid)
        self.assertLessEqual(set(grid), {0, 205, 254})
        data = self.request(url + "export?method=octomap", bytes(3) + grid)
        again, meta = self.upload("result.zip", data)
        self.assertEqual(meta["sourceGridMethod"], "octomap")
        self.assertEqual(self.request(again + "grid"), grid)
        self.assertEqual(self.request(again + "points"), before)
        self.request(again + "candidates", status=400)
        self.request(again + "reconstruct?method=kiss", b"[]", status=400)
        self.request(url + "reconstruct?method=loop", b"[[0,1]]", status=400)
        self.request(url + "rebuild?lo=8&hi=25&method=ray", b"")
        self.assertEqual(self.wait(url)["grid_method"], "ray")
        self.assertEqual(self.request(url + "points"), before)

    def test_standalone_pcl_compressed(self):
        # PCL stores each field in a contiguous block. Use LZF literal runs.
        widths = [4, 2, 4, 1, 4, 3, 8]
        data = bytearray()
        pos = 0
        for width in widths:
            for row in ROWS:
                data.extend(row[pos : pos + width])
            pos += width
        packed = b"".join(
            bytes([len(run) - 1]) + run
            for run in (data[i : i + 32] for i in range(0, len(data), 32))
        )
        upload = HEADER.replace(b"binary", b"binary_compressed")
        url, meta = self.upload(
            "single.pcd", upload + struct.pack("<II", len(packed), len(data)) + packed
        )
        self.assertEqual(meta["grid_method"], "projection")
        self.assertFalse(meta["can_rebuild"])
        output = self.request(url + "export", bytes(3) + self.request(url + "grid"))
        with ZipFile(BytesIO(output)) as z:
            self.assertEqual(z.read("map.pcd"), PCD)

        archive = BytesIO()
        with ZipFile(archive, "w") as z:
            z.writestr(
                "test/map.pcd",
                upload + struct.pack("<II", len(packed), len(data)) + packed,
            )
        zipped, report = self.upload("test.zip", archive.getvalue())
        self.assertEqual(report["points"], meta["points"])
        self.assertEqual(self.request(zipped + "points"), self.request(url + "points"))

    def test_bad_files_and_invalid_edits(self):
        self.request("/api/import", b"bad", "scan.txt", status=400)
        self.request("/api/import", b"", "empty.zip", status=400)
        compressed = HEADER.replace(b"binary", b"binary_compressed")
        for name, bad in (
            ("bad.zip", b"invalid"),
            ("cut.pcd", PCD[:-1]),
            ("missing.pcd", compressed + b"\x00"),
        ):
            url, meta = self.upload(name, bad, "error")
            self.assertIsNone(meta)
            self.request(url + "points", status=409)
        url, meta = self.upload("valid.pcd", PCD)
        self.request(url + "points?backend=fusion", status=400)
        grid = self.request(url + "grid")
        for body in (
            bytes(2) + grid,
            bytes([0, 2, 0]) + grid,
            bytes([1, 1, 1]) + grid,
            bytes(3) + b"\xff" + grid[1:],
        ):
            self.request(url + "export", body, status=400)
        self.assertEqual(self.request(url + "grid"), grid)


if __name__ == "__main__":
    unittest.main()
