#!/usr/bin/env python3
"""Sync installed Omarchy plugins and sanitized settings from this machine into this repo."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parent
HOME = Path.home()
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
DATA = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share")

PLUGINS = (
    "local.anp-journaal",
    "local.brownnoise",
    "local.roksan-radio",
    "miguel.cliamp-nowplaying",
    "omamail",
)

SKIP = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".pytest_cache",
    ".harp-samples",
    ".greeting-sources",
    ".env",
    ".anp-journaal-owned",
    "waybar.jsonc",
}


def copy_clean_tree(source: Path, target: Path):
    if target.exists():
        shutil.rmtree(target)

    def ignore(directory: str, names: list[str]) -> list[str]:
        excluded = []
        for name in names:
            path = Path(directory) / name
            if path.is_symlink():
                raise RuntimeError(f"Refusing to copy symlink: {path}")
            if name in SKIP or name.endswith((".pyc", ".pyo")) or name.startswith(".env."):
                excluded.append(name)
        return excluded

    shutil.copytree(source, target, ignore=ignore)


def write_json(path: Path, value: object):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    plugin_root = CONFIG / "omarchy/plugins"
    inventory = []

    for plugin_id in PLUGINS:
        src = plugin_root / plugin_id
        if not src.is_dir() or not (src / "manifest.json").is_file():
            raise RuntimeError(f"Installed plugin not found: {src}")
        manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
        dst = REPO / "plugins" / plugin_id
        copy_clean_tree(src, dst)
        inventory.append({k: manifest.get(k, "") for k in ("id", "name", "version", "author")})

    # Copy the Radio Journaal installer bundle and ensure it matches the live plugin copy.
    anp_share = DATA / "omarchy-anp-journaal"
    if not anp_share.is_dir():
        raise RuntimeError(f"Radio Journaal installer directory not found: {anp_share}")
    installer_dst = REPO / "installers/radio-journaal"
    copy_clean_tree(anp_share, installer_dst)

    live_anp = REPO / "plugins/local.anp-journaal"
    for f in live_anp.iterdir():
        if f.is_file() and (installer_dst / f.name).is_file():
            if f.read_bytes() != (installer_dst / f.name).read_bytes():
                raise RuntimeError(f"Mismatch between live plugin and installer for {f.name}")

    # Sanitized Radio Journaal preferences (alarm disabled by default on a fresh machine).
    radio_cfg_path = CONFIG / "anp-journaal/config.json"
    if radio_cfg_path.is_file():
        radio_cfg = json.loads(radio_cfg_path.read_text(encoding="utf-8"))
        radio_cfg["alarm_enabled"] = False
        write_json(REPO / "config/radio-journaal.json", radio_cfg)

    # Sanitized Brown Noise preferences (never export the secret stream token).
    bn_cfg_path = CONFIG / "omarchy/brownnoise.json"
    if bn_cfg_path.is_file():
        bn_cfg = json.loads(bn_cfg_path.read_text(encoding="utf-8"))
        write_json(
            REPO / "config/brownnoise.json",
            {k: bn_cfg[k] for k in ("host", "device_mac", "port") if k in bn_cfg},
        )

    # Save bar layout so setup.py can place plugins in their expected bar sections/positions.
    shell_cfg_path = CONFIG / "omarchy/shell.json"
    if shell_cfg_path.is_file():
        shell_cfg = json.loads(shell_cfg_path.read_text(encoding="utf-8"))
        write_json(REPO / "config/bar-layout.json", shell_cfg.get("bar", {}).get("layout", {}))

    omarchy_ver = ""
    if shutil.which("omarchy"):
        omarchy_ver = subprocess.check_output(["omarchy", "version"], text=True).strip()
    write_json(REPO / "reference/inventory.json", {"omarchy": omarchy_ver, "plugins": inventory})

    packages = [
        "python", "mpv", "libnotify", "ffmpeg", "cliamp", "socat",
        "libsecret", "openssl", "curl", "xdg-utils", "quickshell", "omarchy",
    ]
    if shutil.which("pacman"):
        res = subprocess.run(["pacman", "-Q", *packages], capture_output=True, text=True, check=False)
        (REPO / "reference/packages.txt").write_text(res.stdout + res.stderr, encoding="utf-8")

    # Validate every copied plugin manifest.
    if shutil.which("omarchy"):
        for plugin_id in PLUGINS:
            subprocess.run(["omarchy", "plugin", "validate", str(REPO / "plugins" / plugin_id)], check=True)

    print("Synced plugins into", REPO)
    for item in inventory:
        print(f"  - {item['id']} v{item['version']} ({item['name']})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Sync failed: {exc}", file=sys.stderr)
        sys.exit(1)
