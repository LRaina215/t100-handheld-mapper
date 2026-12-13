"""Local-only map workbench. Each import has its own disposable directory."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import time
import traceback
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

if __package__:
    from . import cloud, scanio
else:
    import cloud
    import scanio

WEB = Path(__file__).resolve().parent / "web"
STATIC = {
    f.name: f
    for f in WEB.iterdir()
    if f.is_file() and f.suffix in {".html", ".js", ".css", ".txt", ".svg"}
}
MIME = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".html": "text/html",
    ".svg": "image/svg+xml",
    ".txt": "text/plain",
}
sessions = {}
registry = threading.Lock()


def load_backends():
    try:
        if __package__:
            from . import backends
        else:
            import backends
        return backends
    except (ImportError, OSError) as exc:
        raise ValueError("请完整解压工作台，或安装 desktop/requirements.txt 中的三维重建依赖") from exc


class Scan:
    def __init__(self):
        self.files = tempfile.TemporaryDirectory(prefix="t100-map-")
        self.work = Path(self.files.name) / "project"
        self.work.mkdir()
        self.lock = threading.Lock()
        self.key = secrets.token_hex(16)
        self.phase = "busy"
        self.message = "正在读取"
        self.meta = None
        self.last = time.monotonic()
        self.closed = False

    def progress(self, msg):
        self.message = str(msg)

    def load(self, source):
        meta = scanio.load(source, self.work, self.progress)
        if meta["id"] == source.stem:
            meta["id"] = self.filename.rsplit(".", 1)[0]
        meta["sourceName"] = self.filename
        source.unlink()
        self.meta = meta

    def rebuild(self, lo, hi, method):
        # The disk report uses the private upload filename. Keep the user's
        # display name and ID when publishing the newly built grid to /info.
        updated = scanio.rebuild(self.work, lo, hi, self.progress, method)
        updated.update(id=self.meta["id"], sourceName=self.filename)
        self.meta = updated

    def reconstruct(self, source, method, pairs):
        # Process into a new session. The current map and every edit remain
        # available until the client has received all replacement data.
        target = self.work.parent / "reconstructed"
        target.mkdir()
        with source.lock:
            if source.closed:
                raise ValueError("原始扫描已关闭")
            result = load_backends().run(source.work, target, method, pairs, self.progress)
        self.load(result)
        self.meta["sourceBackend"] = method
        scanio._save(self.work, self.meta)

    def start(self, fn, *args):
        if not self.lock.acquire(blocking=False):
            raise ValueError("上一项处理尚未结束")
        self.phase = "busy"
        self.progress("正在处理")

        def task():
            try:
                fn(*args)
                self.phase = "ready"
                self.progress("已完成")
            except ValueError as exc:
                self.progress(str(exc))
                self.phase = "error"
            except Exception:
                traceback.print_exc()
                self.progress("无法处理文件，请检查文件格式与完整性")
                self.phase = "error"
            finally:
                self.last = time.monotonic()
                self.lock.release()
                if self.closed:
                    self.close()

        threading.Thread(target=task, daemon=True).start()

    def close(self):
        self.closed = True
        if self.lock.acquire(blocking=False):
            try:
                with registry:
                    sessions.pop(self.key, None)
                self.files.cleanup()
            finally:
                self.lock.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, mime="application/json; charset=utf-8"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header(
            "Content-Length",
            str(data.stat().st_size if isinstance(data, Path) else len(data)),
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
        )
        self.end_headers()
        if isinstance(data, Path):
            with data.open("rb") as inp:
                shutil.copyfileobj(inp, self.wfile, 1024 * 1024)
        else:
            self.wfile.write(data)

    def do_GET(self):
        try:
            self.route()
        except (ConnectionResetError, BrokenPipeError):
            pass
        except ValueError as exc:
            self.reply({"error": str(exc)}, 400)
        except Exception:
            traceback.print_exc()
            self.reply({"error": "工作台无法完成处理，请查看启动窗口中的记录"}, 500)

    do_POST = do_GET

    def route(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin", "http://" + host) != "http://" + host
        ):
            return self.reply({"error": "仅允许本机工作台访问"}, 403)
        url = urlsplit(self.path)
        post = self.command == "POST"
        if post and self.headers.get("X-T100") != "1":
            return self.reply({"error": "请求无效"}, 403)
        if not post:
            resource = STATIC.get(url.path[1:] or "index.html")
            if resource:
                return self.reply(resource, 200, MIME[resource.suffix])
        length = int(self.headers.get("Content-Length", "0"))
        if post and url.path == "/api/import":
            name = unquote(self.headers.get("X-Name", "scan.zip"))[:255]
            ext = Path(name).suffix.lower()
            if ext not in (".zip", ".pcd") or not 0 < length <= 16 * 1024**3:
                raise ValueError("请选择非空的 ZIP 或 PCD 文件，最大 16 GiB")
            scan = Scan()
            scan.filename = name
            source = scan.work.parent / (scan.key + ext)
            try:
                with source.open("wb") as f:
                    while length:
                        block = self.rfile.read(min(length, 1024 * 1024))
                        if not block:
                            raise ValueError("文件传输中断")
                        length -= len(block)
                        f.write(block)
                with registry:
                    sessions[scan.key] = scan
                scan.start(scan.load, source)
            except Exception:
                scan.close()
                raise
            return self.reply({"id": scan.key})
        match = re.fullmatch(r"/api/([0-9a-f]{32})/([a-z]+)", url.path)
        scan = sessions.get(match[1]) if match else None
        if not scan or scan.closed:
            return self.reply({"error": "会话已结束，请重新导入"}, 404)
        scan.last = time.monotonic()
        action = match[2]
        if post and action == "close":
            scan.close()
            return self.reply({"ok": True})
        if not post and action == "info":
            return self.reply(
                {"phase": scan.phase, "message": scan.message, "meta": scan.meta}
            )
        if not scan.meta or scan.phase == "busy":
            return self.reply({"error": "地图尚未就绪"}, 409)
        work = scan.work
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        lo = int(params.get("lo", scan.meta["lo"]))
        hi = int(params.get("hi", scan.meta["hi"]))
        if action in ("candidates", "reconstruct") and not scan.meta.get("can_rebuild"):
            raise ValueError("三维重建需要完整的原始扫描包")
        if not post and action == "candidates":
            with scan.lock:
                return self.reply({"pairs": load_backends().candidates(work)})
        if post and action == "reconstruct":
            method = params.get("method")
            if method not in ("loop", "kiss") or not 0 < length <= 16384:
                raise ValueError("请检查三维重建参数")
            pairs = json.loads(self.rfile.read(length))
            if not isinstance(pairs, list) or (method == "loop" and not pairs):
                raise ValueError("请指定至少一对重访时间")
            for pair in pairs:
                if not (isinstance(pair, list) and len(pair) == 2
                        and all(type(t) in (int, float) and math.isfinite(t) for t in pair)
                        and pair[0] >= 0 and pair[1] - pair[0] > 2
                        and pair[1] <= scan.meta["duration"] + .006):
                    raise ValueError("重访时间需在扫描时长内，相隔大于 2 秒")
            child = Scan()
            child.filename = scan.filename
            with registry:
                sessions[child.key] = child
            child.start(child.reconstruct, scan, method, pairs)
            return self.reply({"id": child.key})
        if post and action == "rebuild":
            scan.start(scan.rebuild, lo, hi, params.get("method", "ray"))
            return self.reply({"id": scan.key})
        if post and action == "fusion":
            if not scan.meta["can_rebuild"]:
                raise ValueError("缺少原始录包")
            scan.start(cloud.fuse, work, scan.meta, scan.progress)
            return self.reply({"id": scan.key})
        backend = params.get("backend", "original")
        if backend not in ("original", "fusion"):
            raise ValueError("未知的点云处理方式")
        pcd = work / ("stable.pcd" if backend == "fusion" else "map.pcd")
        with scan.lock:
            if action in ("points", "export") and not pcd.is_file():
                raise ValueError("请先完成点云融合")
            if not post and action == "points":
                return self.reply(
                    cloud.cloud_view(pcd).tobytes(), 200, "application/octet-stream"
                )
            if not post and action == "grid":
                if params.get("original") == "1" and scan.meta.get("legacy_grid"):
                    return self.reply((work / "original.bin").read_bytes(), 200, "application/octet-stream")
                return self.reply(
                    cloud.grid_bytes(work / "map.pgm", scan.meta),
                    200,
                    "application/octet-stream",
                )
            if not post and action == "track":
                path = work / "trajectory.csv"
                return self.reply(path if path.exists() else b"", 200, "text/csv")
            if post and action == "export":
                if (
                    length
                    != cloud.header(pcd)[2] + scan.meta["width"] * scan.meta["height"]
                ):
                    raise ValueError("请重新载入地图")
                out = cloud.export(
                    work,
                    scan.meta,
                    pcd,
                    self.rfile.read(length),
                    lo,
                    hi,
                    params.get("method", scan.meta["grid_method"]),
                    backend,
                )
                return self.reply(out, 200, "application/zip")
        return self.reply({"error": "未知操作"}, 404)


class Server(ThreadingHTTPServer):
    request_queue_size = 64
    def service_actions(self):
        # Discard abandoned projects. Active tabs renew via /info.
        with registry:
            stale = [
                s
                for s in sessions.values()
                if time.monotonic() - s.last > 3600 and s.phase != "busy"
            ]
        for s in stale:
            s.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    opts = parser.parse_args()
    with Server(("127.0.0.1", opts.port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("T100 " + url, flush=True)
        print("地图工作台已启动。使用期间请保留本窗口，按 Ctrl+C 退出。", flush=True)
        if not opts.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            for scan in list(sessions.values()):
                scan.close()


if __name__ == "__main__":
    main()
