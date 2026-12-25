#!/usr/bin/env bash
# Installs from this checked-out fork, never downloads or changes system packages.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
command -v spicetify >/dev/null || { echo "Install and configure Spicetify first."; exit 1; }
command -v python3 >/dev/null || { echo "Python 3 is required."; exit 1; }

# Back up the Spicetify configuration and existing fork theme before applying.
config_file="$(spicetify -c)"
[[ -f "$config_file" ]] || { echo "Spicetify config not found: $config_file"; exit 1; }
python3 - "$config_file" "$@" <<'PY'
import argparse
import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import sys

parser = argparse.ArgumentParser(description="Install DeskLight's KDE / Waywallen wallpaper mode")
parser.add_argument("spicetify_config", type=Path)
parser.add_argument("--screen", type=int, choices=range(33), default=None,
                    metavar="0-32", help="Plasma screen number (default 0)")
parser.add_argument("--wallpaper", type=Path, help="Use a particular local image instead")
parser.add_argument("--auto-wallpaper", action="store_true", help="Auto-detect Plasma or Waywallen")
parser.add_argument("--waywallen", action="store_true", help="Prefer the running Waywallen daemon")
parser.add_argument("--waywallen-display", help="Exact Waywallen display name, alias or ID")
args = parser.parse_args()
if sum(bool(v) for v in (args.wallpaper, args.auto_wallpaper, args.waywallen or args.waywallen_display)) > 1:
    parser.error("choose --wallpaper, --auto-wallpaper, or --waywallen / --waywallen-display")
if args.wallpaper and not args.wallpaper.expanduser().is_file():
    parser.error("wallpaper must be a readable local image file")

os.umask(0o077)
home = Path.home()
data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share")) / "cleanest-wallpaper"
config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
service_dir = config / "systemd/user"
theme = args.spicetify_config.resolve().parent / "Themes/DeskLight"
backup = data / "backups" / datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
for directory in (data, service_dir, backup, theme):
    directory.mkdir(parents=True, exist_ok=True)
shutil.copy2(args.spicetify_config, backup / "config-xpui.ini")
if any(theme.iterdir()):
    shutil.copytree(theme, backup / "DeskLight")
settings_file = data / "config.json"
if settings_file.exists():
    settings = json.loads(settings_file.read_text())
else:
    settings = {"token": secrets.token_hex(32), "screen": 0}
if args.screen is not None:
    settings["screen"] = args.screen
if args.auto_wallpaper:
    for key in ("wallpaper", "waywallen_only", "waywallen_display"):
        settings.pop(key, None)
if args.waywallen or args.waywallen_display:
    settings.pop("wallpaper", None)
    settings["waywallen_only"] = True
    if args.waywallen_display:
        settings["waywallen_display"] = args.waywallen_display
    elif args.screen is not None:
        settings.pop("waywallen_display", None)
if args.wallpaper:
    settings["wallpaper"] = str(args.wallpaper.expanduser().resolve())
    settings.pop("waywallen_only", None)
    settings.pop("waywallen_display", None)
settings_file.write_text(json.dumps(settings, indent=2) + "\n")
settings_file.chmod(0o600)
shutil.copy2("kde/wallpaper_bridge.py", data / "wallpaper_bridge.py")
for file in ("color.ini", "user.css", "manifest.json"):
    shutil.copy2(file, theme / file)
client = Path("kde/wallpaper_client.js").read_text()
assert client.count("__CLEANEST_WALLPAPER_TOKEN__") == 1
client = client.replace("__CLEANEST_WALLPAPER_TOKEN__", settings["token"])
installed = theme / "theme.js"
installed.write_text(Path("theme.js").read_text() + "\n" + client)
installed.chmod(0o600)

def systemd_arg(path):
    # Quote paths and escape systemd's specifier expansion.
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'

unit = f"""[Unit]
Description=DeskLight local desktop wallpaper bridge
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart={systemd_arg(sys.executable)} {systemd_arg(data / "wallpaper_bridge.py")} --config {systemd_arg(settings_file)}
Restart=on-failure
RestartSec=3
NoNewPrivileges=true

[Install]
WantedBy=graphical-session.target
"""
(service_dir / "cleanest-wallpaper.service").write_text(unit)
print(f"Backed up previous configuration to {backup}")
PY
systemctl --user daemon-reload
systemctl --user enable cleanest-wallpaper.service
systemctl --user restart cleanest-wallpaper.service
spicetify config current_theme DeskLight color_scheme Base inject_css 1 replace_colors 1 inject_theme_js 1
spicetify apply
echo "DeskLight is installed. KDE wallpaper is enabled by default."
