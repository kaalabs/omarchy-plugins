#!/usr/bin/env python3
"""Set up custom Omarchy shell plugins on a fresh machine."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

OWN = ("local.anp-journaal", "local.roksan-radio", "local.brownnoise")
EXTRA = ("miguel.cliamp-nowplaying", "omamail")
ALL_PLUGINS = OWN + EXTRA

PACKAGES = {
    "local.anp-journaal": {"mpv": "mpv", "notify-send": "libnotify"},
    "local.brownnoise": {"ffmpeg": "ffmpeg"},
    "miguel.cliamp-nowplaying": {"cliamp": "cliamp"},
    "omamail": {
        "socat": "socat",
        "secret-tool": "libsecret",
        "openssl": "openssl",
        "curl": "curl",
        "xdg-open": "xdg-utils",
    },
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_atomic(path: Path, content: str, mode: int = 0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".omarchy-plugin-setup-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def merge_layout(current: dict, saved: dict, selected: set[str]) -> dict:
    """Insert only the selected plugins into the bar layout, preserving all other machine settings."""
    result = deepcopy(current)
    layout = result.setdefault("bar", {}).setdefault("layout", {})
    for section, items in layout.items():
        layout[section] = [item for item in items if item.get("id") not in selected]
    for section, items in saved.items():
        target = layout.setdefault(section, [])
        for index, item in enumerate(items):
            if item.get("id") not in selected:
                continue
            following = {entry.get("id") for entry in items[index + 1 :]}
            position = next(
                (i for i, entry in enumerate(target) if entry.get("id") in following),
                len(target),
            )
            target.insert(position, deepcopy(item))
    return result


def resolve_paths() -> tuple[Path, Path, Path, Path]:
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    cache = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache")
    for path in (home, config, data, cache):
        if not path.is_absolute() or any(ord(c) < 32 for c in str(path)):
            raise RuntimeError("HOME/XDG paths must be absolute and contain no control characters.")
        if path.is_relative_to("/usr/share/omarchy"):
            raise RuntimeError("Packaged Omarchy files under /usr/share/omarchy are never modified.")
    return home, config, data, cache


def target_paths(home: Path, config: Path, data: Path, selected: tuple[str, ...]) -> list[Path]:
    result = [config / "omarchy/plugins" / plugin for plugin in selected]
    if "local.anp-journaal" in selected:
        result += [
            data / "omarchy-anp-journaal",
            home / ".local/bin/anp-journaal",
            data / "applications/anp-journaal.desktop",
            config / "anp-journaal/config.json",
        ]
        for name in ("alarm", "autoplay"):
            for suffix in ("service", "timer"):
                result.append(config / f"systemd/user/anp-journaal-{name}.{suffix}")
            result.append(config / f"systemd/user/timers.target.wants/anp-journaal-{name}.timer")
    if "local.brownnoise" in selected:
        result += [
            config / "omarchy/brownnoise.json",
            config / "systemd/user/omarchy-brownnoise.service",
        ]
    return result


def check_destinations(destinations: list[Path]):
    for path in destinations:
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise RuntimeError(f"Refusing to follow symlink in target path: {path}")
        if path.exists():
            raise RuntimeError(
                f"Target already exists (nothing overwritten): {path}\n"
                "Run this installer on a fresh Omarchy installation or remove existing plugin files first."
            )


def unit_quote(value: object, escape_dollars: bool = True) -> str:
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if escape_dollars:
        text = text.replace("$", "$$")
    return '"' + text + '"'


def brownnoise_unit(config: Path, cache: Path) -> str:
    backend = config / "omarchy/plugins/local.brownnoise/brownnoise.py"
    return "\n".join([
        "[Unit]",
        "Description=BrownNoise.com audio voor de Roksan in de woonkamer",
        "After=network.target",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart=/usr/bin/python3 {unit_quote(backend)} serve",
        "Environment=" + unit_quote(f"XDG_CONFIG_HOME={config}", escape_dollars=False),
        "Environment=" + unit_quote(f"XDG_CACHE_HOME={cache}", escape_dollars=False),
        "Restart=on-failure",
        "RestartSec=3",
        "TimeoutStopSec=5",
        "KillMode=control-group",
        "NoNewPrivileges=yes",
        "UMask=0077",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def run_cmd(argv: list[str], required: bool = True):
    result = subprocess.run(argv, check=False, timeout=60)
    if result.returncode and required:
        raise RuntimeError(f"Command failed: {' '.join(map(str, argv))}")
    if result.returncode:
        print(f"NOTE: run later inside your desktop session: {' '.join(map(str, argv))}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only-local",
        action="store_true",
        help="Install only the 3 custom local.* plugins (Radio Journaal, Roksan Radio, Brown Noise)",
    )
    parser.add_argument(
        "--plugins",
        nargs="+",
        choices=ALL_PLUGINS,
        help="Install an explicit list of plugins",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Perform installation (without --apply, runs a safe dry-run validation)",
    )
    parser.add_argument(
        "--skip-integrations",
        action="store_true",
        help="Write files without calling systemctl or omarchy-shell rescanPlugins",
    )
    args = parser.parse_args(argv)

    if os.geteuid() == 0:
        raise RuntimeError("Run as your normal desktop user, not root/sudo.")

    repo = Path(__file__).resolve().parent
    if args.plugins:
        selected = tuple(dict.fromkeys(args.plugins))
    elif args.only_local:
        selected = OWN
    else:
        selected = ALL_PLUGINS

    required = {"omarchy": "omarchy", "omarchy-shell": "omarchy", "systemctl": "systemd"}
    for plugin in selected:
        required.update(PACKAGES.get(plugin, {}))
    missing = sorted({pkg for cmd, pkg in required.items() if not shutil.which(cmd)})
    if missing:
        raise RuntimeError(
            "Install missing packages first: omarchy pkg add " + " ".join(missing)
        )

    home, config, data, cache = resolve_paths()
    destinations = target_paths(home, config, data, selected)
    shell = config / "omarchy/shell.json"
    check_destinations(destinations)

    if any(p.is_symlink() for p in (shell, *shell.parents)):
        raise RuntimeError(f"Refusing to follow symlink in shell config path: {shell}")

    default_shell = Path(os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy") / "config/omarchy/shell.json"
    current_shell = load_json(shell if shell.exists() else default_shell)
    merged_shell = merge_layout(current_shell, load_json(repo / "config/bar-layout.json"), set(selected))

    for plugin in selected:
        run_cmd(["omarchy", "plugin", "validate", str(repo / "plugins" / plugin)])

    print("Validated plugins: " + ", ".join(selected), flush=True)
    print("Note: mail credentials are never stored; alarm and autoplay stay OFF until enabled.", flush=True)
    if not args.apply:
        flag = " --only-local" if args.only_local else ""
        print(f"Dry-run passed. Run again with --apply{flag} to install.")
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = config / "omarchy/backups" / ("plugin-setup-" + stamp)
    backup.mkdir(parents=True, mode=0o700)
    if shell.exists():
        shutil.copy2(shell, backup / "shell.json")
    write_atomic(
        backup / "install.json",
        json_text({"plugins": list(selected), "targets": [str(p) for p in destinations]}),
    )

    if "local.anp-journaal" in selected:
        preferences = load_json(repo / "config/radio-journaal.json")
        preferences["alarm_enabled"] = False
        write_atomic(config / "anp-journaal/config.json", json_text(preferences))
        run_cmd([
            sys.executable,
            str(repo / "installers/radio-journaal/install.py"),
            "--skip-deps",
            "--no-integrations",
        ])

    for plugin in selected:
        if plugin != "local.anp-journaal":
            shutil.copytree(repo / "plugins" / plugin, config / "omarchy/plugins" / plugin)

    if "local.brownnoise" in selected:
        preferences = load_json(repo / "config/brownnoise.json")
        preferences["token"] = secrets.token_hex(24)
        write_atomic(config / "omarchy/brownnoise.json", json_text(preferences))
        write_atomic(
            config / "systemd/user/omarchy-brownnoise.service",
            brownnoise_unit(config, cache),
            0o644,
        )

    write_atomic(shell, json_text(merged_shell), 0o644)

    if not args.skip_integrations:
        run_cmd(["systemctl", "--user", "daemon-reload"], required=False)
        run_cmd(["omarchy-shell", "shell", "rescanPlugins"], required=False)

    print(f"Installed plugins cleanly. Previous bar config backup: {backup}")
    if "local.brownnoise" in selected:
        print("Brown Noise service is installed but OFF. Start it when ready:")
        print("  systemctl --user enable --now omarchy-brownnoise.service")
    print("See README.md for UFW firewall rules (Roksan & De soundbar), alarm, Cliamp, and Omamail setup.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Setup aborted: {exc}", file=sys.stderr)
        sys.exit(1)
