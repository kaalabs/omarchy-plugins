#!/usr/bin/env python3
"""User-local installation; no edits to Omarchy's packaged files or bar config."""
from __future__ import annotations
import argparse
import contextlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

ID = "local.anp-journaal"
MARKER = "Managed by omarchy-anp-journaal"
GREETING_FILES = ["greeting-goedemorgen.mp3", "greeting-goedemiddag.mp3", "greeting-goedenavond.mp3"]
FILES = ["anp_journaal.py", "roksan_output.py", "soundbar_output.py", "alarm_clock.py", "alarm-clock.mp3", "install.py", "install.sh", "uninstall.sh", "README.md",
         "LICENSE", "manifest.json", "BarWidget.qml"] + GREETING_FILES


def command(argv, required=False):
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if required:
            raise RuntimeError(f"Could not run {shlex.join(argv)}: {exc}") from exc
        return False
    if required and p.returncode:
        raise RuntimeError(f"{shlex.join(argv)} failed:\n{p.stdout}")
    return p.returncode == 0


def paths():
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    root = data / "omarchy-anp-journaal"
    result = {"config": config, "data": data, "root": root,
              "bin": home / ".local/bin/anp-journaal",
              "desktop": data / "applications/anp-journaal.desktop",
              "plugin": config / "omarchy/plugins" / ID,
              "service": config / "systemd/user/anp-journaal-autoplay.service",
              "timer": config / "systemd/user/anp-journaal-autoplay.timer",
              "alarm_service": config / "systemd/user/anp-journaal-alarm.service",
              "alarm_timer": config / "systemd/user/anp-journaal-alarm.timer"}
    for path in result.values():
        if not path.is_absolute() or any(ord(c) < 32 for c in str(path)):
            raise RuntimeError("HOME and XDG directories must be absolute paths without control characters.")
    return result


def ensure_owned_file(path: Path):
    if path.is_symlink() or (path.exists() and MARKER not in path.read_text(errors="replace")[:2048]):
        raise RuntimeError(f"Refusing to overwrite an unrelated file: {path}")


def write_owned(path: Path, text: str, executable=False):
    ensure_owned_file(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755 if executable else 0o644)


def ensure_owned_dir(path: Path):
    if path.is_symlink() or (path.exists() and not (path / ".anp-journaal-owned").is_file()):
        raise RuntimeError(f"Refusing to replace an existing unowned directory: {path}")


def copy_owned_dir(source: Path, dest: Path, files):
    ensure_owned_dir(dest)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / ".anp-journaal-owned").write_text(MARKER + "\n")
    for name in files:
        target = dest / name
        if target.is_symlink():
            raise RuntimeError(f"Refusing to overwrite a symlink: {target}")
        if (source / name).resolve() != target.resolve():
            shutil.copyfile(source / name, target)
        target.chmod(0o755 if name.endswith(".sh") else 0o644)


def desktop_quote(path: Path):
    # Desktop Exec has both desktop-string escaping and command-line escaping.
    value = str(path).replace("%", "%%")
    for char in ("\\", '"', "`", "$"):
        value = value.replace(char, "\\" + char)
    return '"' + value.replace("\\", "\\\\") + '"'


def unit_quote(path: Path):
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def install(args):
    p = paths()
    src = Path(__file__).resolve().parent
    if sys.version_info < (3, 10):
        raise RuntimeError("Python 3.10 or newer is required.")
    for name in FILES:
        if not (src / name).is_file() or (src / name).is_symlink():
            raise RuntimeError(f"Incomplete package: missing regular file {name}")
    if not args.skip_deps and not shutil.which("mpv"):
        raise RuntimeError("mpv is missing. Use ./install.sh to install dependencies.")
    # Check for collisions before changing anything.
    ensure_owned_dir(p["root"])
    for name in ("bin", "desktop", "service", "timer", "alarm_service", "alarm_timer"):
        ensure_owned_file(p[name])
    native = not args.no_native and bool(shutil.which("omarchy") and shutil.which("omarchy-shell"))
    if native:
        command(["omarchy", "plugin", "validate", str(src)], required=True)
        ensure_owned_dir(p["plugin"])
    copy_owned_dir(src, p["root"], FILES)
    write_owned(p["bin"], f'#!/usr/bin/env bash\n# {MARKER}\nexec python3 {shlex.quote(str(p["root"] / "anp_journaal.py"))} "$@"\n', True)
    deskcmd = desktop_quote(p["bin"])
    write_owned(p["desktop"], f'''# {MARKER}
[Desktop Entry]
Version=1.0
Type=Application
Name=ANP Journaal
Comment=Play the newest Dutch ANP radio bulletin via 538
Comment[nl]=Speel het nieuwste Nederlandse ANP-radionieuws via 538
Exec={deskcmd} toggle
Icon=audio-x-generic
Terminal=false
StartupNotify=false
Categories=AudioVideo;Audio;
Keywords=ANP;nieuws;radio;journaal;538;
Actions=Stop;

[Desktop Action Stop]
Name=Stop ANP Journaal
Exec={deskcmd} stop
''')
    write_owned(p["service"], f'''# {MARKER}
[Unit]
Description=Play a newly published ANP radio bulletin once
After=pipewire.service wireplumber.service

[Service]
Type=oneshot
ExecStart={unit_quote(p["bin"])} play --if-new --foreground
TimeoutStartSec=20min
''')
    write_owned(p["timer"], f'''# {MARKER}
[Unit]
Description=Check for a new ANP bulletin every minute (opt-in)

[Timer]
OnStartupSec=30s
OnUnitInactiveSec=60s
AccuracySec=5s
Unit=anp-journaal-autoplay.service

[Install]
WantedBy=timers.target
''')
    config = p["config"] / "anp-journaal/config.json"
    if not config.exists():
        from anp_journaal import DEFAULTS
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps(DEFAULTS, indent=2) + "\n")
    import alarm_clock
    alarm_config = json.loads(config.read_text())
    alarm_clock.write_units(config.parent, p["root"] / "anp_journaal.py", alarm_config.get("alarm_time", "07:00"))
    example = p["root"] / "waybar.jsonc"
    cmd = shlex.quote(str(p["bin"]))
    example.write_text(json.dumps({"custom/anp-journaal": {
        "exec": f"{cmd} status --waybar", "return-type": "json", "interval": 2,
        "format": "{}", "tooltip": True, "on-click": f"{cmd} toggle",
        "on-click-right": f"{cmd} stop"}}, indent=2) + "\n")
    if native:
        copy_owned_dir(src, p["plugin"], ["manifest.json", "BarWidget.qml", "anp_journaal.py", "roksan_output.py", "soundbar_output.py", "alarm_clock.py", "alarm-clock.mp3", "LICENSE"] + GREETING_FILES)
        if not args.no_integrations:
            if command(["omarchy-shell", "shell", "rescanPlugins"]):
                if command(["omarchy", "plugin", "enable", ID]):
                    print("Native Omarchy bar widget enabled.")
                else:
                    print(f"Widget installed but not enabled. Run: omarchy plugin enable {ID}")
            else:
                print(f"Widget installed. In your desktop session run: omarchy-shell shell rescanPlugins; omarchy plugin enable {ID}")
    if not args.no_integrations:
        if shutil.which("systemctl"):
            command(["systemctl", "--user", "daemon-reload"])
            if alarm_config.get("alarm_enabled", False):
                command(["systemctl", "--user", "enable", "--now", alarm_clock.TIMER], required=True)
                command(["systemctl", "--user", "restart", alarm_clock.TIMER], required=True)
        if shutil.which("update-desktop-database"):
            command(["update-desktop-database", str(p["desktop"].parent)])
    print(f"Installed ANP Journaal to {p['root']}")
    print("Open your app launcher and search for ANP Journaal.")
    if not native:
        print(f"No native plugin API detected. Optional Waybar module: {example}")
    print(f"Play now: {p['bin']} play")
    print(f"Check feed and dependencies: {p['bin']} doctor")
    print("Autoplay is OFF unless you enabled it previously. No audio is played by the installer.")
    print("Your existing config.json, keyboard shortcuts and core Omarchy files are unchanged.")


def uninstall(args):
    p = paths()
    if not args.no_integrations:
        if p["bin"].exists() and MARKER in p["bin"].read_text(errors="replace"):
            command([str(p["bin"]), "stop"])
        if shutil.which("systemctl"):
            command(["systemctl", "--user", "disable", "--now", "anp-journaal-alarm.timer"])
            command(["systemctl", "--user", "stop", "anp-journaal-alarm.service"])
            command(["systemctl", "--user", "disable", "--now", "anp-journaal-autoplay.timer"])
            command(["systemctl", "--user", "stop", "anp-journaal-autoplay.service"])
        if (p["plugin"] / ".anp-journaal-owned").is_file() and shutil.which("omarchy"):
            command(["omarchy", "plugin", "disable", ID])
    for name in ("bin", "desktop", "service", "timer", "alarm_service", "alarm_timer"):
        path = p[name]
        if path.exists() and not path.is_symlink() and MARKER in path.read_text(errors="replace")[:2048]:
            path.unlink()
    for name in ("plugin", "root"):
        path = p[name]
        if path.exists() and not path.is_symlink() and (path / ".anp-journaal-owned").is_file():
            shutil.rmtree(path)
    if not args.no_integrations:
        if shutil.which("systemctl"):
            command(["systemctl", "--user", "daemon-reload"])
        if shutil.which("omarchy-shell"):
            command(["omarchy-shell", "shell", "rescanPlugins"])
        if shutil.which("update-desktop-database"):
            command(["update-desktop-database", str(p["desktop"].parent)])
    print("Removed ANP Journaal integration. Preferences, listening history and logs were preserved.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-deps", action="store_true", help="Do not check/install dependencies")
    parser.add_argument("--no-native", action="store_true", help="Install launcher/CLI only")
    parser.add_argument("--no-integrations", action="store_true", help="Write files but do not invoke desktop/systemd commands")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    try:
        if os.geteuid() == 0:
            raise RuntimeError("Run as your normal desktop user, not root.")
        uninstall(args) if args.uninstall else install(args)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"Installation error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
