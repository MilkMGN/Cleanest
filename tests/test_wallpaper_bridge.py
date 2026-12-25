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

    def test_waywallen_active_display_preview_and_rotation(self):
        other = self.root / "other.gif"
        other.write_bytes(b"GIF89a" + b"preview")
        displays = {"displays":[
            {"id":"10","name":"Lock","role":1,"selectable":True,"canvas_id":"lock"},
            {"id":"11","name":"DP-1","role":0,"selectable":True,"canvas_id":"first"},
            {"id":"12","name":"HDMI-A-1","role":0,"selectable":True,"canvas_id":"second"}]}
        current = {"first":"scene1","second":"scene2"}
        def request(command, *args):
            self.assertEqual(command, ["waywallen-switch"])
            if args == ("display", "list"):
                return displays
            if args == ("canvas", "list"):
                return {"canvases":[{"id":key,"wallpaper_id":val} for key,val in current.items()]}
            if args == ("wallpaper", "get", "scene1"):
                return {"wallpaper":{"type":"scene","preview":self.image.as_uri(),
                        "resource":"/not/an/image/project.json"}}
            if args == ("wallpaper", "get", "scene2"):
                return {"wallpaper":{"type":"scene","preview":str(other)}}
            raise AssertionError(args)
        with patch.object(bridge, "waywallen_command", return_value=["waywallen-switch"]), patch.object(
             bridge, "waywallen_json", side_effect=request) as cli:
            item = bridge.Waywallen(display="DP-1")
            self.assertEqual(item.get(), self.image)
            self.assertEqual(item.get(), self.image)
            self.assertEqual(sum(c.args[-3:-1] == ("wallpaper", "get") for c in cli.call_args_list), 1)
            current["first"]="scene2"
            self.assertEqual(item.get(), other)
            self.assertEqual(bridge.Waywallen(screen=1).get(), other)
            self.assertIsNone(bridge.Waywallen(display="Lock").get())

    def test_waywallen_prefers_static_original_and_never_downloads(self):
        self.assertEqual(bridge.waywallen_preview({"resource":str(self.image),
                         "preview":"https://example.org/image.png"}), self.image)
        self.assertIsNone(bridge.waywallen_preview({"resource":"/foo/index.html",
                         "preview":"https://example.org/image.png"}))

    def test_independent_waywallen_displays_without_canvas(self):
        cfg = self.root / "config.toml"
        cfg.write_text('[global]\nlast_wallpaper = "wrong-global"\n'
                       '[displays."kde-monitor-one"]\nlast_wallpaper = "scene1"\n'
                       '[displays."kde-monitor-two"]\nlast_wallpaper = "scene2"\n')
        other = self.root / "other.png"
        other.write_bytes(PNG + b"second")
        command = ["flatpak", "run", "--command=waywallen-switch", "org.waywallen.waywallen"]
        displays = {"displays":[
            {"id":"9","name":"Monitor One","role":0,"selectable":True,
             "canvas_id":"","settings_key":"kde-monitor-one"},
            {"id":"11","name":"Monitor Two","role":0,"selectable":True,
             "canvas_id":"","settings_key":"kde-monitor-two"}]}
        def request(_, *args):
            if args == ("display","list"):
                return displays
            if args == ("wallpaper","get","scene1"):
                return {"wallpaper":{"preview":str(self.image)}}
            if args == ("wallpaper","get","scene2"):
                return {"wallpaper":{"preview":str(other)}}
            raise AssertionError(args)
        with patch.object(bridge, "waywallen_config_path", return_value=cfg), patch.object(
            bridge, "waywallen_command", return_value=command), patch.object(
            bridge, "waywallen_json", side_effect=request):
            item = bridge.Waywallen(display="Monitor One")
            self.assertEqual(item.get(), self.image)
            self.assertEqual(bridge.Waywallen(screen=1).get(), other)
            # Change the independent display, as Waywallen does on apply.
            cfg.write_text('[displays."kde-monitor-one"]\nlast_wallpaper = "scene2"\n')
            self.assertEqual(item.get(), other)
            self.assertIsNone(bridge.Waywallen(screen=1).get())
            cfg.write_text("malformed [")
            self.assertIsNone(item.get())

    def test_waywallen_config_path_native_and_flatpak(self):
        with patch.object(Path, "home", return_value=self.root), patch.dict(
             "os.environ", {"XDG_CONFIG_HOME": str(self.root / "custom-config")}):
            self.assertEqual(bridge.waywallen_config_path(["/usr/bin/flatpak"]),
                             self.root / ".var/app/org.waywallen.waywallen/config/waywallen/config.toml")
            self.assertEqual(bridge.waywallen_config_path(["/usr/bin/waywallen-switch"]),
                             self.root / "custom-config/waywallen/config.toml")

    def test_waywallen_cli_flatpak(self):
        def which(name):
            return "/usr/bin/flatpak" if name == "flatpak" else None
        with patch.object(bridge.shutil, "which", side_effect=which):
            cmd = bridge.waywallen_command()
            self.assertEqual(cmd, ["/usr/bin/flatpak", "run", "--command=waywallen-switch", "org.waywallen.waywallen"])
            with patch.object(bridge.subprocess, "check_output", return_value='{"displays":[]}') as run:
                self.assertEqual(bridge.waywallen_json(cmd, "display","list"), {"displays":[]})
                self.assertEqual(run.call_args.args[0], cmd + ["--json", "display", "list"])

    def test_waywallen_auto_when_plasma_plugin_not_image(self):
        with patch.object(bridge, "plasma_image", return_value=""), patch.object(
            bridge.Waywallen, "get", return_value=self.image):
            self.assertEqual(bridge.Wallpaper().get()[0], PNG)
        with patch.object(bridge, "plasma_image", return_value=self.image.as_uri()) as kde, patch.object(
            bridge.Waywallen, "get", return_value=self.image):
            self.assertEqual(bridge.Wallpaper(waywallen_only=True).get()[0], PNG)
            kde.assert_not_called()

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
