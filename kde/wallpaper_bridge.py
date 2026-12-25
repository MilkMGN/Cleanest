#!/usr/bin/env python3
"""Read Plasma's current static wallpaper and expose only that image locally."""
import argparse
import hashlib
import hmac
import json
import mimetypes
from pathlib import Path
import re
import shutil
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import unquote, urlsplit

PORT = 8788
ORIGIN = "https://xpui.app.spotify.com"
MAX_BYTES = 24 * 1024 * 1024
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp"}
TOKEN_RE = re.compile(r"[a-f0-9]{64}")


def parse_wallpaper_map(result):
    """Decode busctl's JSON representation of the wallpaper a{sv} reply."""
    data = result.get("data")
    if not isinstance(data, list) or len(data) != 1:
        return ""
    values = data[0]
    if not isinstance(values, dict):
        return ""
    def variant(name):
        item = values.get(name, {})
        return item.get("data", "") if isinstance(item, dict) and item.get("type") == "s" else ""
    if variant("wallpaperPlugin") in ("org.kde.image", "org.kde.slideshow"):
        value = variant("Image")
        return value if isinstance(value, str) else ""
    return ""


def plasma_image(screen):
    # Plasma 6's read-only wallpaper(uint) returns the current screen's
    # wallpaper configuration directly. No scripting/config writes needed.
    if shutil.which("busctl"):
        try:
            raw = subprocess.check_output(
                ["busctl", "--user", "--json=short", "call", "org.kde.plasmashell",
                 "/PlasmaShell", "org.kde.PlasmaShell", "wallpaper", "u", str(screen)],
                text=True, timeout=4, stderr=subprocess.DEVNULL)
            return parse_wallpaper_map(json.loads(raw))
        except (subprocess.SubprocessError, OSError, ValueError, AttributeError):
            pass
    qdbus = next((p for p in ("qdbus6", "qdbus-qt6", "/usr/lib64/qt6/bin/qdbus", "qdbus")
                  if shutil.which(p)), None)
    if qdbus:
        try:
            raw = subprocess.check_output(
                [qdbus, "org.kde.plasmashell", "/PlasmaShell",
                 "org.kde.PlasmaShell.wallpaper", str(screen)],
                text=True, timeout=4, stderr=subprocess.DEVNULL)
            values = dict(line.split(": ", 1) for line in raw.splitlines() if ": " in line)
            if values.get("wallpaperPlugin") in ("org.kde.image", "org.kde.slideshow"):
                return values.get("Image", "")
        except (subprocess.SubprocessError, OSError):
            pass
    return ""

def image_path(value):
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme:
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            return None
        path = Path(unquote(parsed.path))
    else:
        path = Path(value).expanduser()
    if not path.is_absolute():
        return None
    if path.is_dir():
        # Plasma wallpaper packages may contain several resolutions.
        folder = path / "contents" / "images"
        if not folder.is_dir():
            return None
        candidates = [p for p in folder.iterdir()
                      if p.is_file() and p.suffix.lower() in EXTENSIONS
                      and p.stat().st_size <= MAX_BYTES]
        def pixels(p):
            m = re.fullmatch(r"(\d+)x(\d+)", p.stem)
            return int(m[1]) * int(m[2]) if m else 0
        path = max(candidates, key=lambda p: (pixels(p), p.name), default=None)
    if path and path.is_file() and path.suffix.lower() in EXTENSIONS:
        return path
    return None


class Wallpaper:
    def __init__(self, screen=0, override=None):
        self.screen = screen
        self.override = override
        self.last_check = -float("inf")
        self.key = self.data = self.mime = self.etag = None

    def get(self):
        # Avoid repeated Plasma calls if multiple client requests arrive at once.
        now = time.monotonic()
        if now - self.last_check < 2:
            return self.data, self.mime, self.etag
        self.last_check = now
        try:
            path = image_path(self.override or plasma_image(self.screen))
            if path is None:
                raise FileNotFoundError
            stat = path.stat()
            if stat.st_size > MAX_BYTES:
                raise ValueError("wallpaper too large")
            key = (path, stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if self.key != key:
                with path.open("rb") as f:
                    data = f.read(MAX_BYTES + 1)
                if not data or len(data) > MAX_BYTES:
                    raise ValueError("invalid size")
                self.data = data
                self.mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                self.etag = '"' + hashlib.sha256(data).hexdigest() + '"'
                self.key = key
        except (OSError, ValueError):
            self.key = self.data = self.mime = self.etag = None
        return self.data, self.mime, self.etag


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, *_):
        # Do not log the secret URL, user paths, or wallpaper data.
        pass

    def authorized(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        expected = "/wallpaper/" + self.server.token
        return (host == f"127.0.0.1:{self.server.server_port}"
                and origin in (None, ORIGIN)
                and hmac.compare_digest(self.path.encode(), expected.encode()))

    def reply(self, status, data=b"", mime=None, etag=None):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.headers.get("Origin") == ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "If-None-Match")
            self.send_header("Access-Control-Expose-Headers", "ETag")
            if self.headers.get("Access-Control-Request-Private-Network") == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")
        if mime:
            self.send_header("Content-Type", mime)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_OPTIONS(self):
        if not self.authorized():
            self.reply(404)
            return
        self.reply(204)

    def do_GET(self):
        if not self.authorized():
            self.reply(404)
            return
        data, mime, etag = self.server.wallpaper.get()
        if data is None:
            self.reply(404)
        elif self.headers.get("If-None-Match") == etag:
            self.reply(304, etag=etag)
        else:
            self.reply(200, data, mime, etag)


def make_server(token, wallpaper, port=PORT):
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("Invalid token")
    server = HTTPServer(("127.0.0.1", port), Handler)
    server.token = token
    server.wallpaper = wallpaper
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    screen = config.get("screen", 0)
    if isinstance(screen, bool) or not isinstance(screen, int) or not 0 <= screen <= 32:
        raise ValueError("Screen must be an integer from 0 through 32")
    wallpaper = Wallpaper(screen, config.get("wallpaper"))
    with make_server(config["token"], wallpaper) as server:
        print(f"Cleanest wallpaper bridge listening on loopback port {PORT}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
