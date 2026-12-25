from pathlib import Path
import tempfile
import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
from kde import wallpaper_bridge as bridge

TOKEN = "a" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"test data"


class TestWallpaper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.image = self.root / "wall paper.png"
        self.image.write_bytes(PNG)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_uri_and_package(self):
        self.assertEqual(bridge.image_path(self.image.as_uri()), self.image)
        self.assertIsNone(bridge.image_path("https://example.com/test.png"))
        self.assertIsNone(bridge.image_path("file://example.com/test.png"))
        self.assertIsNone(bridge.image_path("/no/such/file.png"))
        package = self.root / "Test"
        folder = package / "contents/images"
        folder.mkdir(parents=True)
        (folder / "1280x720.png").write_bytes(PNG)
        (folder / "1920x1080.png").write_bytes(PNG)
        self.assertEqual(bridge.image_path(package.as_uri()), folder / "1920x1080.png")

    def test_wallpaper_change_and_missing_file(self):
        other = self.root / "another.png"
        other.write_bytes(PNG + b"second")
        item = bridge.Wallpaper(screen=2)
        with patch.object(bridge, "plasma_image", side_effect=[self.image.as_uri(), other.as_uri(), ""]) as read:
            first = item.get()
            self.assertEqual(item.get(), first)
            item.last_check = -float("inf")
            second = item.get()
            self.assertNotEqual(first[2], second[2])
            self.assertEqual(second[0], PNG + b"second")
            item.last_check = -float("inf")
            self.assertEqual(item.get(), (None, None, None))
            self.assertEqual(read.call_args.args, (2,))

    def test_size_limit(self):
        with patch.object(bridge, "MAX_BYTES", 5):
            self.assertEqual(bridge.Wallpaper(override=str(self.image)).get(), (None, None, None))

    def test_busctl_read_only(self):
        raw = {"type":"a{sv}","data":[{"Image":{"type":"s","data":self.image.as_uri()},
                "wallpaperPlugin":{"type":"s","data":"org.kde.image"}}]}
        with patch.object(bridge.shutil, "which", return_value="/usr/bin/busctl"), patch.object(
            bridge.subprocess, "check_output", return_value=json.dumps(raw)) as run:
            self.assertEqual(bridge.plasma_image(1), self.image.as_uri())
            self.assertEqual(run.call_args.args[0][-3:], ["wallpaper", "u", "1"])
        raw["data"][0]["wallpaperPlugin"]["data"] = "custom.video.plugin"
        self.assertEqual(bridge.parse_wallpaper_map(raw), "")

    def test_qdbus_fallback(self):
        with patch.object(bridge.shutil, "which", side_effect=lambda x: None if x == "busctl" else x), patch.object(
            bridge.subprocess, "check_output", return_value=f"Image: {self.image.as_uri()}\nwallpaperPlugin: org.kde.image\n") as run:
            self.assertEqual(bridge.plasma_image(2), self.image.as_uri())
            self.assertEqual(run.call_args.args[0][-2:], ["org.kde.PlasmaShell.wallpaper", "2"])

    def test_http_access_update_and_privacy(self):
        with bridge.make_server(TOKEN, bridge.Wallpaper(override=str(self.image)), 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            path = "/wallpaper/" + TOKEN
            def request(method, url, headers=None):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request(method, url, headers=headers or {})
                    res = conn.getresponse()
                    return res.status, dict(res.getheaders()), res.read()
                finally:
                    conn.close()
            try:
                self.assertEqual(request("GET", "/")[0], 404)
                self.assertEqual(request("GET", path+"bad")[0], 404)
                self.assertEqual(request("GET", path, {"Origin": "https://evil.example"})[0], 404)
                self.assertEqual(request("GET", path, {"Host": "evil.example"})[0], 404)
                status, headers, data = request("GET", path, {"Origin": bridge.ORIGIN})
                self.assertEqual((status, data), (200, PNG))
                self.assertEqual(headers["Content-Type"], "image/png")
                self.assertEqual(headers["Access-Control-Allow-Origin"], bridge.ORIGIN)
                self.assertEqual(request("GET", path, {"If-None-Match": headers["ETag"]})[0], 304)
                status, headers, _ = request("OPTIONS", path, {"Origin": bridge.ORIGIN, "Access-Control-Request-Private-Network": "true"})
                self.assertEqual(status, 204)
                self.assertEqual(headers["Access-Control-Allow-Private-Network"], "true")
                self.image.write_bytes(PNG + b"new")
                server.wallpaper.last_check = -float("inf")
                self.assertEqual(request("GET", path)[2], PNG + b"new")
            finally:
                server.shutdown()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
