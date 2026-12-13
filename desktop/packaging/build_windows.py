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
# Published hashes on python.org and PyPI. The wheels unpack directly into
# site-packages, including numpy.libs and each distribution's license files.
SOURCES = (
    (
        "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
        "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
    ),
    (
        "https://files.pythonhosted.org/packages/74/e2/494516771374b43060c1b778b371cba53d576abd3aee1275eecd73896e3b/"
        "numpy-2.5.5-cp314-cp314-win_amd64.whl",
        "20145b11776d2f7570cd61351b156a51d3a341822282095baa819d87272bc710",
    ),
    (
        "https://files.pythonhosted.org/packages/b4/b5/e5cf6ca786f8a5b9bd91e01fe8f2113300bc5628fcfdd3ca02d271970824/"
        "pyyaml-6.0.4-cp314-cp314-win_amd64.whl",
        "1d2f08c122727c86f8303bb1dd45159ca1de1f2d68798e671ec46974e321008e",
    ),
)
PTH = b"python314.zip\r\n.\r\nLib\\site-packages\r\n..\\desktop\r\n..\r\n"


def runtime(cache: Path):
    cache.mkdir(exist_ok=True, parents=True)
    for url, digest in SOURCES:
        path = cache / url.rsplit("/", 1)[1]
        if not path.exists():
            print("Downloading", path.name, flush=True)
            with urlopen(url, timeout=90) as src:
                data = src.read()
            if sha256(data).hexdigest() != digest:
                raise ValueError(f"Download checksum mismatch for {path.name}")
            path.write_bytes(data)
        elif sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Cached file checksum mismatch for {path}")
        prefix = "runtime/" if path.suffix == ".zip" else "runtime/Lib/site-packages/"
        with ZipFile(path) as source:
            for item in source.infolist():
                if item.is_dir():
                    continue
                name = item.filename
                yield (
                    prefix + name,
                    PTH if name == "python314._pth" else source.read(item),
                )


def application():
    # Ship just the local workbench and its scan readers, never recordings,
    # test fixtures, cached build products, or machine-specific settings.
    desktop = ROOT / "desktop"
    web = desktop / "web"
    for name in ("server.py", "scanio.py", "scan_bag.py", "cloud.py"):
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
        "pi/gravity_frame.py",
        "pi/bag_to_pcd.py",
        "tools/octomap/scan_input.py",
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
