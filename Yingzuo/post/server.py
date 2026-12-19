"""Loopback-only editor. No API accepts a filesystem path from the browser."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import secrets
import hmac
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Lock
from urllib.parse import parse_qs, urlsplit
import webbrowser

from .model import (ROLES, add_media, asset_path, child, collect, create_project, load, local,
                    make_clip, make_track, problems, relink, require, save, uid)
from .render import render

STATIC = Path(__file__).resolve().parent / "web"
MAX_UPLOAD = 4 * 1024**3
FILES = re.compile(r"(?:film|preview|clean|mix|project)-r[0-9]+-[0-9a-f]{12}\.(?:mp4|wav|zip)")


def payload(folder, doc):
    outputs = local(folder, "exports")
    files = [p for p in outputs.glob("*") if FILES.fullmatch(p.name) and p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
    return dict(doc=doc, issues=problems(folder, doc), files=[p.name for p in files[:50]])


@contextmanager
def exclusive(lock):
    require(lock.acquire(blocking=False), "另一个窗口正在处理工程，请稍后重试")
    try:
        yield
    finally:
        lock.release()


class Editor(BaseHTTPRequestHandler):
    def send_json(self, obj, status=200):
        output = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(output)))
        self.end_headers()
        self.wfile.write(output)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def stream(self, path):
        with path.open("rb") as file:
            size = file.seek(0, 2)
            start, end = 0, size - 1
            requested = self.headers.get("Range")
            if requested:
                match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", requested)
                if match and any(match.groups()):
                    a, b = match.groups()
                    start = int(a) if a else max(0, size - int(b))
                    end = min(end, int(b)) if a and b else end
                else:
                    start = size
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            self.send_response(206 if requested else 200)
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            mime = {".js": "text/javascript", ".css": "text/css", ".wav": "audio/wav",
                    ".mp4": "video/mp4"}.get(path.suffix) or mimetypes.guess_type(path.name)[0]
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            n = end - start + 1
            self.send_header("Content-Length", str(n))
            self.end_headers()
            file.seek(start)
            while n > 0:
                block = file.read(min(n, 256 * 1024))
                if not block:
                    break
                self.wfile.write(block)
                n -= len(block)

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)

    def route(self, write):
        try:
            hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            host = self.headers.get("Host")
            require(host in hosts, "请从本机打开后期台")
            require(self.headers.get("Origin", "http://" + host) == "http://" + host, "来源不匹配")
            require(self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")
                    or (not write and urlsplit(self.path).path == "/"), "仅支持本机编辑页面访问")
            parts = urlsplit(self.path)
            params = {k: v[0] for k, v in parse_qs(parts.query).items()}
            if write and parts.path in ("/api/launcher/pause", "/api/launcher/resume", "/api/launcher/close"):
                token = os.environ.get("YINGZUO_LAUNCH_TOKEN")
                supplied = self.headers.get("X-Yingzuo-Session", "")
                require(bool(token and not self.headers.get("Origin") and supplied.isascii()
                             and secrets.compare_digest(token, supplied)), "仅允许本机启动器协调退出")
                with self.server.guard:
                    if parts.path.endswith("/close"):
                        require(self.server.paused, "请先确认没有活动任务")
                        self.send_json({"pid":os.getpid(),"closing":True})
                        self.server.shutdown()
                        return
                    if parts.path.endswith("/resume") and self.server.paused:
                        self.server.operation.release()
                        self.server.paused = False
                    elif parts.path.endswith("/pause") and not self.server.paused:
                        self.server.paused = self.server.operation.acquire(blocking=False)
                    return self.send_json({"pid": os.getpid(), "paused": self.server.paused,
                        "message": "后期台正在保存、导入或导出。请等待处理完成后再停止。"})
            if write:
                require(self.headers.get("X-Workbench") == "1", "写入请求缺少标识")
                with exclusive(self.server.operation):
                    self.send_json(self.update(parts.path, params))
            else:
                self.read(parts.path, params)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError,
                subprocess.SubprocessError, OverflowError) as exc:
            self.send_json({"error": str(exc)}, 400)

    def read(self, route, params):
        root = self.server.root
        if route in ("/", "/app.js", "/style.css"):
            return self.stream(STATIC / (route[1:] or "index.html"))
        if route == "/api/health":
            state={"ready": True, "service": "yingzuo-post", "pid": os.getpid(),
                   "busy": self.server.operation.locked()}
            token=os.environ.get('YINGZUO_LAUNCH_TOKEN')
            if token:
                marker=f"{self.server.server_port}/{os.getpid()}".encode()
                state["owner"]=hmac.digest(token.encode(),marker,"sha256").hex()
            return self.send_json(state)
        if route == "/api/projects":
            options = []
            for p in sorted(root.iterdir(), key=lambda f: f.name):
                if p.name.startswith(".") or not p.is_dir() or not (p / "edit.json").is_file():
                    continue
                try:
                    folder = child(root, p.name)
                    name = load(folder)["title"]
                except (ValueError, OSError, KeyError, TypeError):
                    name = p.name + " · 需要检查"
                options.append({"id": p.name, "title": name})
            return self.send_json(options)
        if route not in ("/api/state", "/source", "/result"):
            return self.send_json({"error": "未找到页面"}, 404)
        folder = child(root, params["project"])
        doc = load(folder)
        if route == "/api/state":
            return self.send_json(payload(folder, doc))
        if route == "/source":
            key = params["key"]
            return self.stream(asset_path(folder, key, doc["media"][key]))
        name = params["name"]
        require(FILES.fullmatch(name), "导出名称无效")
        return self.stream(local(folder, "exports/" + name))

    def read_json(self):
        size = int(self.headers.get("Content-Length", 0))
        require(0 < size <= 4 * 1024**2, "工程信息过大")
        return json.loads(self.rfile.read(size).decode("utf-8"))

    def update(self, route, params):
        if route == "/api/new":
            code = "edit-" + uid()
            create_project(child(self.server.root, code), self.read_json()["title"],
                           [{"name": "开头黑场", "end": 24}])
            return {"id": code}
        folder = child(self.server.root, params["project"])
        doc = load(folder)
        require(doc["revision"] == int(params["rev"]), "另一窗口已保存新版本，请先重新打开工程")
        if route == "/api/save":
            body = self.read_json()
            for key in ("title", "clips", "tracks", "subtitles", "captions"):
                doc[key] = body[key]
            save(folder, doc)
        elif route == "/api/upload":
            self.upload(folder, doc, params)
        elif route == "/api/render":
            mode = params["mode"]
            require(mode in ("film", "preview", "clean", "mix", "project"), "导出方式无效")
            ext = {"mix": ".wav", "project": ".zip"}.get(mode, ".mp4")
            name = f"{mode}-r{doc['revision']}-{uid()}{ext}"
            out = local(folder, "exports/" + name)
            if mode == "project":
                collect(folder, out)
            else:
                render(folder, out, height=540 if mode == "preview" else 1080,
                       audio=mode == "mix", clean=mode == "clean", doc=doc)
            return {"name": name}
        else:
            raise ValueError("未找到操作")
        return payload(folder, doc)

    def upload(self, folder, doc, params):
        size = int(self.headers.get("Content-Length", "0"))
        require(0 < size <= MAX_UPLOAD, "请选 4 GB 以内的单个媒体文件")
        name = Path(params["name"]).name
        target = params["target"]
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / "upload"
            with path.open("wb") as file:
                while size:
                    block = self.rfile.read(min(size, 1024 * 1024))
                    require(block, "上传中断，原工程未更改")
                    file.write(block)
                    size -= len(block)
            if target == "relink":
                relink(folder, doc, params["key"], path)
                return
            if target == "video":
                key = add_media(folder, doc, path, "video", name)
                obj = doc["media"][key]
                doc["clips"].append(make_clip(key, Path(name).stem, obj["frames"], original=obj["audio"]))
            else:
                require(target in ROLES, "声轨无效")
                key = add_media(folder, doc, path, "audio", name)
                doc["tracks"][target] = make_track(key)
            save(folder, doc)


def serve(root, port, launch=False):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Editor)
    except OSError as exc:
        raise ValueError(f"后期端口 {port} 不可用，请检查已打开的后期台，或用 --port 更换端口。") from exc
    with httpd:
        httpd.root = root
        httpd.operation = Lock()
        httpd.guard = Lock()
        httpd.paused = False
        url = f"http://127.0.0.1:{httpd.server_port}/"
        print(url, flush=True)
        if launch:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
