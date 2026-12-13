"""Exercise a portable build using original T100 ZIPs with a bag and trajectory.

From the extracted T100-Workbench directory, run
runtime\\python.exe path\\to\\check_windows.py --rebuild path\\to\\T100-....zip
"""

from argparse import ArgumentParser
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
from subprocess import PIPE, Popen, run
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import quote, urlsplit
from zipfile import ZipFile


def check_native():
    """Run with the embedded interpreter to catch missing DLLs and ABI conflicts."""
    from importlib.metadata import version

    import numpy as np
    import yaml
    from kiss_icp.config import KISSConfig
    from kiss_icp.kiss_icp import KissICP
    from pyoctomap import OcTree
    from rosbags.rosbag2 import Reader
    from rosbags.typesys import Stores, get_typestore
    from scipy.optimize import least_squares
    from scipy.spatial import cKDTree

    assert yaml.safe_load("ready: true") == {"ready": True}
    assert Reader and get_typestore(Stores.ROS2_JAZZY)
    assert least_squares(lambda x: x - 1, [0.0]).success
    tree = OcTree(0.05)
    tree.insertPointCloud(
        np.array([[1.025, 0.025, 0.125]]),
        np.array([0.025, 0.025, 0.125]),
        max_range=12.0,
        lazy_eval=True,
        discretize=True,
    )
    tree.updateInnerOccupancy()
    occupied = {tree.isNodeOccupied(leaf.current_node) for leaf in tree.begin_leafs()}
    assert occupied == {True, False}

    config = KISSConfig()
    config.mapping.voxel_size = 0.4
    config.registration.max_num_threads = 2
    solver = KissICP(config)
    points = np.random.default_rng(1).uniform(-5, 5, size=(500, 3))
    assert cKDTree(points).query(points[0])[0] == 0
    for _ in range(2):
        solver.register_frame(points, np.linspace(0, 1, len(points)))
    assert np.allclose(solver.last_pose, np.eye(4), atol=1e-4)
    for name in ("numpy", "scipy", "PyYAML", "pyoctomap", "rosbags", "kiss-icp"):
        print("OK", name, version(name), flush=True)


def request(port, path, body=None, name=""):
    headers = {"X-T100": "1"}
    if name:
        headers["X-Name"] = quote(name)
    if isinstance(body, Path):
        headers["Content-Length"] = str(body.stat().st_size)
    conn = HTTPConnection("127.0.0.1", port, timeout=180)
    try:
        if isinstance(body, Path):
            with body.open("rb") as file:
                conn.request("POST", path, file, headers)
        else:
            conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        data = response.read()
        if response.status != 200:
            raise ValueError(
                f"{path} ({response.status}) {data[:256].decode(errors='replace')}"
            )
        if response.getheader("Content-Type", "").startswith("application/json"):
            return json.loads(data)
        return data
    finally:
        conn.close()


def wait(port, session):
    end = monotonic() + 300
    while monotonic() < end:
        status = request(port, session + "info")
        if status["phase"] == "ready":
            return status["meta"]
        if status["phase"] != "busy":
            raise RuntimeError(status["message"])
        sleep(0.25)
    raise TimeoutError("The workbench did not finish processing")


def check_scan(port, source, rebuild):
    from ground import validated_model

    start = monotonic()
    session = "/api/" + request(port, "/api/import", source, source.name)["id"] + "/"
    try:
        meta = wait(port, session)
        points = request(port, session + "points")
        grid = request(port, session + "grid")
        assert meta["sourceName"] == source.name and meta["has_bag"] and meta["leveled"]
        model = meta.get("ground_model")
        if model is not None:
            assert validated_model(model)["reference"][2] == meta["floor"]
        assert meta["frames"] > 0 and len(points) == 20 * meta["points"]
        assert len(grid) == meta["width"] * meta["height"] and set(grid) <= {
            0,
            205,
            254,
        }
        with ZipFile(source) as raw:
            scan = json.loads(
                raw.read(next(f for f in raw.namelist() if Path(f).name == "scan.json"))
            )
            assert scan["id"] == meta["id"]
            assert scan["topics"]["/cloud_registered"] == meta["frames"]
            if scan.get("map_preview", {}).get("frame", {}).get("z_axis") == "up":
                original = raw.read(
                    next(f for f in raw.namelist() if Path(f).name == "map.pcd")
                )
                assert original.split(b"DATA binary\n", 1)[1] == points
        print(
            "IMPORT",
            source.name,
            meta["points"],
            "points,",
            meta["frames"],
            "frames,",
            meta["grid_method"],
            meta["width"],
            "x",
            meta["height"],
            round(monotonic() - start, 2),
            "s",
            flush=True,
        )
        if rebuild:
            request(port, session + "fusion", b"")
            wait(port, session)
            stable = request(port, session + "points?backend=fusion")
            assert stable and len(stable) % 20 == 0
            assert request(port, session + "points") == points
            print("FUSION", len(stable) // 20, "points", flush=True)
            request(port, session + "rebuild?lo=6&hi=80", b"")
            rebuilt = wait(port, session)
            changed = request(port, session + "grid")
            assert len(changed) == len(grid) and set(changed) <= {0, 205, 254}
            print(
                "REBUILD changed cells",
                sum(a != b for a, b in zip(grid, changed)),
                flush=True,
            )
            grid, lo, hi = changed, 6, 80
            assert rebuilt["origin"] == meta["origin"]
            assert (rebuilt["lo"], rebuilt["hi"], rebuilt["grid_method"]) == (
                lo,
                hi,
                "ray",
            )
            assert rebuilt["sourceName"] == source.name
            method = "octomap"
            request(port, session + f"rebuild?lo={lo}&hi={hi}&method={method}", b"")
            octo = wait(port, session)
            assert octo["grid_method"] == method
            assert (octo["origin"], octo["res"]) == (meta["origin"], meta["res"])
            grid = request(port, session + "grid")
            assert len(grid) == len(changed) and set(grid) <= {0, 205, 254}
            assert request(port, session + "points") == points
            print(
                "OCTOMAP free", grid.count(254), "occupied", grid.count(0), flush=True
            )
        else:
            lo, hi = meta["lo"], meta["hi"]
            method = meta["grid_method"]
        n = meta["points"]
        # Remove first, middle, last. Grid is sent separately by the UI.
        mask = bytearray(n)
        mask[0] = mask[n // 2] = mask[-1] = 1
        expected = points[20 : 20 * (n // 2)] + points[20 * (n // 2 + 1) : -20]
        data = request(
            port, session + f"export?lo={lo}&hi={hi}&method={method}", mask + grid
        )
        with ZipFile(BytesIO(data)) as result:
            assert result.testzip() is None
            assert result.read("map.pcd").split(b"DATA binary\n", 1)[1] == expected
            assert result.read("map.pgm").endswith(grid)
            assert result.read("trajectory.csv") == request(port, session + "track")
            report = json.loads(result.read("processing.json"))
            assert report.get("ground_model") == model
            assert report["point_cloud"]["removed"] == 3
            assert (report["lo"], report["hi"]) == (lo, hi)
            assert report["grid_method"] == method
        print("EXPORT", n - 3, "remaining records identical", flush=True)
    finally:
        request(port, session + "close", b"")
    second = "/api/" + request(port, "/api/import", data, "地图结果.zip")["id"] + "/"
    try:
        again = wait(port, second)
        assert again["points"] == n - 3 and not again["has_bag"]
        assert again.get("ground_model") == model
        assert again["origin"] == meta["origin"] and again["res"] == meta["res"]
        assert request(port, second + "points") == expected
        assert request(port, second + "grid") == grid
        print(
            "REIMPORT",
            "PCD",
            sha256(expected).hexdigest(),
            "grid",
            sha256(grid).hexdigest(),
        )
    finally:
        request(port, second + "close", b"")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("scans", nargs="*", type=Path)
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()
    check_native()
    if not args.scans:
        return
    run(["cmd.exe", "/d", "/c", "Start.cmd --help"], check=True, timeout=20)
    with TemporaryDirectory() as tmp:
        cmd = [
            str(Path("runtime/python.exe").resolve()),
            "-X",
            "utf8",
            "-B",
            "desktop/server.py",
            "--no-browser",
            "--port",
            "0",
        ]
        with Popen(cmd, stdout=PIPE, env=dict(os.environ, TEMP=tmp, TMP=tmp)) as proc:
            try:
                url = proc.stdout.readline().decode().strip()
                assert url.startswith("T100 http://127.0.0.1:")
                port = urlsplit(url.split(" ", 1)[1]).port
                assert b"<html" in request(port, "/").lower()
                for source in args.scans:
                    check_scan(port, source, args.rebuild)
                print("PASS Windows workbench")
            finally:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()
