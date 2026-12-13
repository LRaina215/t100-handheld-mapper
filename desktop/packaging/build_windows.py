"""Assemble a portable Windows x64 workbench. No pip or Windows build host needed.

python desktop/packaging/build_windows.py --output T100-Workbench-Windows-x64.zip
"""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PREFIX = "T100-Workbench"
LOCK = HERE / "windows-x64.lock"
PTH = (
    b"python312.zip\r\n.\r\nLib\\site-packages\r\n..\\desktop\r\n..\\pi\r\n"
    b"..\\tools\\octomap\r\n..\\tools\\loop\r\n..\\tools\\offline\r\n..\r\n"
)
VC_DLLS = {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"}


def dependencies(cache: Path):
    cache.mkdir(exist_ok=True, parents=True)
    for line in LOCK.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        digest, url = line.split()
        _, component, filename = url.rsplit("/", 2)
        if filename == "LICENSE.txt":
            filename = f"{component}-{filename}"
        path = cache / filename
        if not path.exists():
            print("Downloading", path.name, flush=True)
            with urlopen(url, timeout=90) as src:
                data = src.read()
            if sha256(data).hexdigest() != digest:
                raise ValueError(f"Download checksum mismatch for {path.name}")
            path.write_bytes(data)
        elif sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Cached file checksum mismatch for {path}")
        yield path


def runtime(cache: Path):
    yield "runtime/windows-x64.lock", LOCK.read_bytes()
    for path in dependencies(cache):
        if path.suffix == ".txt":
            yield "runtime/licenses/" + path.name, path.read_bytes()
            continue
        with ZipFile(path) as source:
            for item in source.infolist():
                if item.is_dir():
                    continue
                name = item.filename
                if path.suffix == ".zip":
                    # Use a matching C and C++ runtime for the interpreter,
                    # KISS-ICP and OctoMap, even on a clean Windows host.
                    if name in VC_DLLS:
                        continue
                    yield (
                        "runtime/" + name,
                        PTH if name == "python312._pth" else source.read(item),
                    )
                elif path.name.startswith("msvc_runtime-"):
                    dll = name.rsplit("/", 1)[-1]
                    if ".data/data/Scripts/" in name and dll in VC_DLLS:
                        yield "runtime/" + dll, source.read(item)
                    elif name.endswith("/licenses/LICENSE"):
                        yield (
                            "runtime/licenses/msvc-runtime-LICENSE.txt",
                            source.read(item),
                        )
                else:
                    # Preserve each wheel's native DLL locations and license files.
                    yield "runtime/Lib/site-packages/" + name, source.read(item)


def application():
    # Ship just the local workbench and its scan readers, never recordings,
    # test fixtures, cached build products, or machine-specific settings.
    desktop = ROOT / "desktop"
    web = desktop / "web"
    for name in (
        "server.py",
        "scanio.py",
        "scan_bag.py",
        "cloud.py",
        "octo_grid.py",
        "backends.py",
    ):
        yield "desktop/" + name, (desktop / name).read_bytes()
    index = (web / "index.html").read_text(encoding="utf-8")
    resources = {
        f.name
        for f in web.iterdir()
        if f.suffix in {".css", ".html", ".js", ".svg", ".txt"}
        and not f.name.startswith(".")
    }
    required = set(re.findall(r'(?:href|src)="/([\w.-]+)"', index)) | {
        "LUCIDE-LICENSE.txt"
    }
    if required - resources:
        raise FileNotFoundError(", ".join(sorted(required - resources)))
    for name in sorted(resources):
        yield "desktop/web/" + name, (web / name).read_bytes()
    for name in (
        "pi/grid.py",
        "pi/ground.py",
        "pi/gravity_frame.py",
        "pi/bag_to_pcd.py",
        "tools/octomap/scan_input.py",
        "tools/octomap/build_grid.py",
        "tools/loop/refine.py",
        "tools/offline/rebuild_map.py",
        "tools/offline/fast_custom.py",
    ):
        yield name, (ROOT / name).read_bytes()
    for name in ("Start.cmd", "README.txt"):
        text = (HERE / name).read_text(encoding="utf-8").replace("\n", "\r\n")
        yield name, text.encode("ascii" if name == "Start.cmd" else "utf-8-sig")


def build(cache: Path, output: Path):
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent) as work:
        package = Path(work) / "workbench.zip"
        with ZipFile(package, "w") as target:
            for entries in (application(), runtime(cache)):
                for name, data in entries:
                    info = ZipInfo(f"{PREFIX}/{name}", date_time=(2026, 1, 1, 0, 0, 0))
                    info.create_system = 0
                    info.external_attr = 0x20
                    target.writestr(
                        info, data, compress_type=ZIP_DEFLATED, compresslevel=6
                    )
        with ZipFile(package) as result:
            names = set(result.namelist())
            required = {
                "pi/ground.py",
                "runtime/python.exe",
                "runtime/python312._pth",
                "runtime/LICENSE.txt",
                "runtime/licenses/octomap-LICENSE.txt",
                "runtime/licenses/dynamicEDT3D-LICENSE.txt",
                "runtime/licenses/msvc-runtime-LICENSE.txt",
                *("runtime/" + name for name in VC_DLLS),
                *(
                    "runtime/Lib/site-packages/pyoctomap/lib/" + name
                    for name in ("octomap.dll", "octomath.dll", "dynamicedt3d.dll")
                ),
                "runtime/Lib/site-packages/pyoctomap/octree.cp312-win_amd64.pyd",
                "runtime/Lib/site-packages/kiss_icp/pybind/kiss_icp_pybind.cp312-win_amd64.pyd",
            }
            missing = {f"{PREFIX}/{name}" for name in required} - names
            if missing:
                raise ValueError(f"Incomplete runtime: {sorted(missing)}")
            corrupt = result.testzip()
            if corrupt:
                raise ValueError(f"Bad archive member {corrupt}")
        package.replace(output)
    print(f"{sha256(output.read_bytes()).hexdigest()}  {output.name}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument(
        "--cache", type=Path, default=Path.home() / ".cache" / "t100-win-build"
    )
    args = cli.parse_args()
    build(args.cache, args.output)
