"""Daily user-session alarm scheduling. Playback is owned by anp_journaal."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TIMER = "anp-journaal-alarm.timer"
SERVICE = "anp-journaal-alarm.service"
MARKER = "Managed by omarchy-anp-journaal"
SOUND = Path(__file__).with_name("alarm-clock.mp3")
SECONDS = 12
GREETING_SECONDS = 4
GREETING_WORDS = ("Goedemorgen", "Goedemiddag", "Goedenavond")


def greeting(now=None):
    """Choose a bundled Dutch greeting for the actual local alarm start time."""
    now = now or dt.datetime.now().astimezone()
    word = GREETING_WORDS[0 if now.hour < 12 else 1 if now.hour < 18 else 2]
    return word + ", Caroline en Remco", SOUND.with_name("greeting-" + word.lower() + ".mp3")


def validate_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("Gebruik een geldige wekkertijd in HH:MM (00:00–23:59).")
    return value


def due_key(config, last, now=None):
    now = now or dt.datetime.now().astimezone()
    if not config["alarm_enabled"] or now.strftime("%H:%M") != config["alarm_time"]:
        return None
    key = now.date().isoformat() + "T" + config["alarm_time"]
    # One occurrence per local day/time, including repeated DST clock hours.
    return key if last.get("key") != key else None


def next_ring(config, last, now=None):
    if not config["alarm_enabled"]:
        return ""
    now = now or dt.datetime.now().astimezone()
    day = now.date()
    key = day.isoformat() + "T" + config["alarm_time"]
    if now.strftime("%H:%M") >= config["alarm_time"] or last.get("key") == key:
        day += dt.timedelta(days=1)
    return ("Vandaag" if day == now.date() else "Morgen") + " om " + config["alarm_time"]


def unit_paths(config_dir):
    directory = config_dir.parent / "systemd/user"
    return directory / SERVICE, directory / TIMER


def quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def write_units(config_dir, backend, clock_time):
    validate_time(clock_time)
    service, timer = unit_paths(config_dir)
    texts = (
        f'''# {MARKER}
[Unit]
Description=Radio Journaal daily alarm clock
After=pipewire.service wireplumber.service

[Service]
Type=oneshot
ExecStart={quote(sys.executable)} {quote(backend)} _alarm-fire
TimeoutStartSec=20min
''',
        f'''# {MARKER}
[Unit]
Description=Radio Journaal alarm at {clock_time}

[Timer]
OnCalendar=*-*-* {clock_time}:00
AccuracySec=1s
RandomizedDelaySec=0
Persistent=false
Unit={SERVICE}

[Install]
WantedBy=timers.target
''')
    for path in (service, timer):
        if path.is_symlink() or (path.exists() and MARKER not in path.read_text()[:2048]):
            raise ValueError(f"Kan een niet bij deze plugin horend bestand niet vervangen: {path}")
    service.parent.mkdir(parents=True, exist_ok=True)
    for path, text in zip((service, timer), texts):
        fd, temporary = tempfile.mkstemp(prefix=".alarm-", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as output:
                output.write(text)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def systemctl(*args):
    try:
        result = subprocess.run(["systemctl", "--user", *args], text=True,
                                capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Kan de wekker niet instellen: systemd-gebruikerssessie niet bereikbaar.") from exc
    if result.returncode:
        raise ValueError("Kan de wekker niet instellen: " + result.stderr.strip()[:500])


def apply(config_dir, backend, config):
    write_units(config_dir, backend, config["alarm_time"])
    # enable/disable already reload the user manager, including changed units.
    # An explicit daemon-reload here would reload it twice on every toggle.
    if config["alarm_enabled"]:
        systemctl("enable", TIMER)
        systemctl("restart", TIMER)
    else:
        systemctl("disable", "--now", TIMER)
