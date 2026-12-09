#!/usr/bin/env python3
"""Radio Journaal: play the latest bulletin from ANP or NPO Radio 1.

Python standard library only. Network inputs are data, never shell commands.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import email.utils
import fcntl
import hashlib
import html
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import roksan_output
import soundbar_output
import alarm_clock

VERSION = "1.7.0"
UTC = dt.timezone.utc
DEFAULT_FEED = "https://omny.fm/shows/538-anp/playlists/podcast.rss"
# This is the canonical redirect of the public playlist feed, not a second publisher.
CANONICAL_FEED = (
    "https://www.omnycontent.com/d/playlist/"
    "56ccbbb7-0ff7-4482-9d99-a88800f49f6c/"
    "25c8f040-d23c-4776-b211-a8e3009d004d/"
    "6ec59e7c-895f-4ed5-8c28-a8e3009d51ca/podcast.rss"
)
NPO_LATEST = "https://www.nporadio1.nl/api/latestNews"
# The public news player requires its browser request headers for metadata/audio.
NPO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
    "Referer": "https://www.nporadio1.nl/gemist",
    "Origin": "https://www.nporadio1.nl",
    "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty",
    "Accept": "*/*",
}
SOURCES = {
    "anp": {"name": "ANP Journaal · 538", "label": "ANP"},
    "npo-radio1": {"name": "NPO Radio 1 - Laatste Journaal", "label": "NPO 1"},
}
OUTPUTS = {
    "computer": {"name": "Computer", "description": "Standaard audio-uitgang van deze computer"},
    "roksan": {"name": "Roksan - Woonkamer", "description": "Stream naar de woonkamer"},
    "soundbar": {"name": "De soundbar", "description": "Stream naar de soundbar"},
}
DEFAULTS = {"source": "anp", "feed_url": DEFAULT_FEED, "npo_latest_url": NPO_LATEST,
            "output": "computer",
            "alarm_enabled": False, "alarm_time": "07:00",
            "max_age_minutes": 120,
            "volume": 80, "notifications": True, "network_timeout": 15}
MAX_FEED = 2 * 1024 * 1024
MAX_AUDIO = 25 * 1024 * 1024


class AnpError(Exception):
    """An actionable operational error."""


class Cancelled(Exception):
    pass


def clean_text(value: str, limit: int = 500) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(value)).strip()[:limit]


def checked_url(url: str) -> str:
    if not isinstance(url, str) or any(ord(c) < 33 for c in url):
        raise AnpError("Invalid audio/feed URL.")
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        raise AnpError("Only public HTTPS URLs without embedded credentials are accepted.")
    return url


class HttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_https(url: str, timeout: int, method="GET", headers: dict | None = None):
    req = urllib.request.Request(checked_url(url), method=method, headers={
        "User-Agent": f"Omarchy-ANP-Journaal/{VERSION}",
        "Cache-Control": "no-cache", "Pragma": "no-cache",
        "Accept-Encoding": "identity",
        **(headers or {}),
    })
    return urllib.request.build_opener(HttpsRedirect()).open(req, timeout=timeout)


def fetch_feed(url: str, timeout: int, headers: dict | None = None) -> bytes:
    with open_https(url, timeout, headers=headers) as response:
        data = response.read(MAX_FEED + 1)
    if len(data) > MAX_FEED:
        raise AnpError("The news feed exceeds the 2 MiB safety limit.")
    return data


@dataclasses.dataclass(frozen=True)
class Episode:
    title: str
    url: str
    published: dt.datetime
    guid: str
    source: str = "538-ANP"
    source_id: str = "anp"

    @property
    def identity(self) -> str:
        key = self.guid or self.url
        return hashlib.sha256((key + "|" + self.published.isoformat()).encode()).hexdigest()

    def to_dict(self) -> dict:
        return {"title": self.title, "url": self.url, "guid": self.guid,
                "source": self.source, "source_id": self.source_id,
                "published": self.published.isoformat(),
                "id": self.identity, "published_local": local_time(self.published)}


def local_time(value: dt.datetime) -> str:
    try:
        zone = ZoneInfo("Europe/Amsterdam")
    except ZoneInfoNotFoundError:
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return value.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")


def parse_date(text: str) -> dt.datetime:
    try:
        value = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        try:
            value = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            raise AnpError("Invalid publication timestamp.") from exc
    if value.tzinfo is None:
        raise AnpError("Publication timestamp has no timezone.")
    return value.astimezone(UTC)


def parse_feed(data: bytes, now: dt.datetime | None = None) -> list[Episode]:
    now = now or dt.datetime.now(UTC)
    # No DTD/entity definitions are needed by RSS; also reject UTF-16/32 entity tricks.
    normalized = data.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in normalized or b"<!ENTITY" in normalized:
        raise AnpError("RSS containing DTDs or entities is not accepted.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise AnpError("The publisher did not return valid RSS XML.") from exc
    channel = root.find("channel")
    if channel is None:
        raise AnpError("The publisher did not return an RSS channel.")
    source = clean_text(channel.findtext("title") or "538-ANP", 100)
    episodes = []
    for item in channel.findall("item"):
        date = item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date")
        if not date:
            continue
        try:
            published = parse_date(date)
        except AnpError:
            continue
        # Permit a small publisher clock skew, not future-dated scheduled episodes.
        if published > now + dt.timedelta(minutes=2):
            continue
        for enclosure in item.findall("enclosure"):
            mime = enclosure.get("type", "").split(";", 1)[0].lower().strip()
            url = enclosure.get("url", "")
            if mime not in ("audio/mpeg", "audio/mp3", "audio/x-mpeg", ""):
                continue
            try:
                checked_url(url)
            except (AnpError, ValueError):
                continue
            if not mime and not urllib.parse.urlsplit(url).path.lower().endswith(".mp3"):
                continue
            episodes.append(Episode(
                clean_text(item.findtext("title") or "ANP Journaal"), url, published,
                clean_text(item.findtext("guid") or url, 2000), source))
            break
    if not episodes:
        raise AnpError("No dated HTTPS MP3 bulletins were found in the news feed.")
    # Deterministic tie-break, never assume newest means first in the feed.
    return sorted(episodes, key=lambda e: (e.published, e.identity), reverse=True)


def select_latest(episodes: list[Episode], max_age_minutes: int,
                  now: dt.datetime | None = None, allow_stale: bool = False) -> Episode:
    if not episodes:
        raise AnpError("No playable bulletins were found.")
    episode = max(episodes, key=lambda e: (e.published, e.identity))
    now = now or dt.datetime.now(UTC)
    age = (now - episode.published).total_seconds() / 60
    if age > max_age_minutes and not allow_stale:
        raise AnpError(
            f"Newest available bulletin is {int(age)} minutes old "
            f"({local_time(episode.published)}). Not playing stale news. "
            "Check the feed or explicitly use play --allow-stale.")
    return episode


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {} if default is None else default


def write_json(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise AnpError(f"Unsafe state directory: {path}")
    path.chmod(0o700)
    return path


class Paths:
    def __init__(self):
        home = Path.home()
        self.config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "anp-journaal"
        self.cache = private_dir(Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / "anp-journaal")
        self.state = private_dir(Path(os.environ.get("XDG_STATE_HOME", home / ".local/state")) / "anp-journaal")
        base = os.environ.get("XDG_RUNTIME_DIR")
        self.runtime = private_dir((Path(base) if base else self.cache) / "anp-journaal-runtime")
        self.control = self.runtime / "control.json"
        self.status = self.runtime / "status.json"
        self.lock = self.runtime / "control.lock"
        self.latest = self.cache / "latest.json"
        self.played = self.state / "last-played.json"
        self.log = self.state / "player.log"
        self.alarm_last = self.state / "last-alarm.json"

    def latest_for(self, source_id: str) -> Path:
        return self.latest if source_id == "anp" else self.cache / f"latest-{source_id}.json"

    def played_for(self, source_id: str) -> Path:
        return self.played if source_id == "anp" else self.state / f"last-played-{source_id}.json"

    def check_for(self, source_id: str) -> Path:
        return self.cache / f"check-{source_id}.json"


def load_config(paths: Paths) -> dict:
    config = dict(DEFAULTS)
    path = paths.config / "config.json"
    if path.exists():
        try:
            raw = json.loads(path.read_text())
        except (ValueError, OSError) as exc:
            raise AnpError(f"Cannot read {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise AnpError("config.json must contain a JSON object.")
        config.update(raw)
    checked_url(config["feed_url"])
    checked_url(config["npo_latest_url"])
    if config["source"] not in SOURCES:
        raise AnpError("Unknown news source. Choose anp or npo-radio1.")
    if config["output"] not in OUTPUTS:
        raise AnpError("Unknown audio output. Choose computer, roksan or soundbar.")
    for key, low, high in (("max_age_minutes", 1, 10080), ("volume", 0, 100),
                           ("network_timeout", 3, 60)):
        value = config[key]
        if type(value) is not int or not low <= value <= high:
            raise AnpError(f"{key} must be an integer between {low} and {high}.")
    if not isinstance(config["notifications"], bool):
        raise AnpError("notifications must be true or false.")
    if not isinstance(config["alarm_enabled"], bool):
        raise AnpError("alarm_enabled must be true or false.")
    alarm_clock.validate_time(config["alarm_time"])
    return config


def resolve_latest(paths: Paths, config: dict, allow_stale=False) -> Episode:
    if config.get("source", "anp") == "npo-radio1":
        episode = resolve_npo_latest(config, allow_stale)
        write_json(paths.latest_for("npo-radio1"), {
            **episode.to_dict(), "checked_at": dt.datetime.now(UTC).isoformat()})
        return episode
    urls = [config["feed_url"]]
    if urls[0] == DEFAULT_FEED:
        urls.append(CANONICAL_FEED)
    errors = []
    for url in urls:
        try:
            episodes = parse_feed(fetch_feed(url, config["network_timeout"]))
            episode = select_latest(episodes, config["max_age_minutes"], allow_stale=allow_stale)
            write_json(paths.latest, {**episode.to_dict(), "checked_at": dt.datetime.now(UTC).isoformat()})
            return episode
        except (AnpError, OSError, ValueError, urllib.error.URLError) as exc:
            errors.append(str(exc))
    # Do not silently substitute a cached recording or an older item.
    raise AnpError("Cannot obtain a current ANP bulletin: " + "; ".join(dict.fromkeys(errors)))


def npo_audio_url(data: bytes) -> str:
    """The same progressive audio parameter used by the NPO Radio 1 player."""
    try:
        parameters = json.loads(data)["player"]["parameters"]
        url = next(p["value"] for p in parameters if p.get("name") == "progressive")
        return checked_url(url)
    except (KeyError, TypeError, ValueError, StopIteration, AttributeError) as exc:
        raise AnpError("NPO Radio 1 did not provide a playable news bulletin.") from exc


def resolve_npo_latest(config: dict, allow_stale=False) -> Episode:
    # The API signs the URL for only a few minutes: never reuse a cached signature.
    endpoint = config["npo_latest_url"]
    endpoint += ("&" if "?" in endpoint else "?") + "refresh=" + str(time.time_ns())
    url = npo_audio_url(fetch_feed(endpoint, config["network_timeout"], headers=NPO_HEADERS))
    with open_https(url, config["network_timeout"], method="HEAD",
                    headers={**NPO_HEADERS, "Range": "bytes=0-127"}) as response:
        modified = response.headers.get("Last-Modified")
    if not modified:
        raise AnpError("NPO Radio 1 did not provide the bulletin's publication time.")
    published = parse_date(modified)
    if published > dt.datetime.now(UTC) + dt.timedelta(minutes=2):
        raise AnpError("NPO Radio 1 returned a future-dated bulletin.")
    # Signed download URLs expire; their query string does not identify a new bulletin.
    location = urllib.parse.urlsplit(url)
    stable_url = urllib.parse.urlunsplit((location.scheme, location.netloc, location.path, "", ""))
    episode = Episode(SOURCES["npo-radio1"]["name"], url, published, stable_url,
                      SOURCES["npo-radio1"]["name"], "npo-radio1")
    return select_latest([episode], config["max_age_minutes"], allow_stale=allow_stale)


def check_sources(paths: Paths, config: dict, all_sources=False) -> int:
    failed = False
    for source_id in SOURCES if all_sources else (config["source"],):
        error = ""
        try:
            resolve_latest(paths, {**config, "source": source_id})
        except (AnpError, OSError, ValueError, urllib.error.URLError) as exc:
            error = clean_text(str(exc), 500)
            print(f"{SOURCES[source_id]['name']}: {error}", file=sys.stderr)
            failed = True
        write_json(paths.check_for(source_id), {
            "checked_at": dt.datetime.now(UTC).isoformat(), "error": error})
    return int(failed)


def download_audio(episode: Episode, target: Path, timeout: int):
    total = 0
    deadline = time.monotonic() + 90
    try:
        headers = dict(NPO_HEADERS) if episode.source_id == "npo-radio1" else {}
        if episode.source_id == "npo-radio1":
            headers["Range"] = "bytes=0-"
            # This URL is overwritten each hour; do not mark a different edition heard.
            headers["If-Unmodified-Since"] = email.utils.format_datetime(episode.published, usegmt=True)
        with open_https(episode.url, timeout, headers=headers) as response, target.open("wb") as f:
            if episode.source_id == "npo-radio1":
                modified = response.headers.get("Last-Modified")
                if not modified or parse_date(modified) != episode.published:
                    raise AnpError("NPO published a new bulletin during loading. Please try again.")
            while True:
                if time.monotonic() > deadline:
                    raise AnpError("Audio download timed out.")
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_AUDIO:
                    raise AnpError("Audio exceeds the 25 MiB safety limit.")
                f.write(chunk)
        with target.open("rb") as f:
            header = f.read(4096)
        # Only MP3 is passed to the player: reject HTML, redirects and playlists.
        is_mp3 = header.startswith(b"ID3") or (
            len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0)
        if total < 128 or not is_mp3:
            raise AnpError("The audio URL did not return an MP3 recording.")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def notify(config: dict, body: str, error=False):
    exe = shutil.which("notify-send")
    if config.get("notifications") and exe:
        try:
            subprocess.run([exe, "--app-name=Radio Journaal", "--icon=audio-x-generic",
                            "--urgency=" + ("critical" if error else "normal"),
                            "Radio Journaal", html.escape(clean_text(body, 1000))],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass


@contextlib.contextmanager
def control_lock(paths: Paths):
    with paths.lock.open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def proc_start(pid: int) -> str | None:
    """Linux start ticks prevent signalling a reused PID. Ignore zombie processes."""
    try:
        proc = Path(f"/proc/{pid}")
        if proc.stat().st_uid != os.getuid():
            return None
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        return None if fields[0] == "Z" else fields[19]
    except (OSError, IndexError):
        return None


def worker_alive(control: dict) -> bool:
    pid = control.get("pid")
    if type(pid) is not int or pid <= 1 or not control.get("start"):
        return False
    return proc_start(pid) == control["start"]


def write_status(paths: Paths, state: str, message: str = "", episode: Episode | None = None,
                 source_id: str = "anp"):
    value = {"state": state, "message": message,
             "source_id": episode.source_id if episode else source_id,
             "updated_at": dt.datetime.now(UTC).isoformat()}
    if episode:
        value["episode"] = episode.to_dict()
    write_json(paths.status, value)


def stop_locked(paths: Paths) -> bool:
    control = read_json(paths.control)
    alive = worker_alive(control)
    if alive:
        pid = control["pid"]
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGTERM)
                # Worker finalization may wait for our controller lock; bounded wait.
                until = time.monotonic() + 0.5
                while worker_alive(control) and time.monotonic() < until:
                    time.sleep(0.025)
                if worker_alive(control):
                    os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    # The worker is gone before stopping the remote stream, so it cannot send a
    # late Play. Keep the session on failure so another Stop can retry safely.
    if control.get("remote"):
        remote = control["remote"]
        try:
            if remote.get("type") == "soundbar":
                soundbar_output.stop_session(remote)
            else:
                roksan_output.stop_session(remote)
        except (roksan_output.RoksanError, soundbar_output.SoundbarError) as exc:
            write_status(paths, "error", str(exc), source_id=control.get("source_id", "anp"))
            raise AnpError(str(exc)) from exc
    write_json(paths.control, {})
    write_status(paths, "idle", "Stopped")
    return alive


def mpv_time(sockpath: str) -> float | None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.15)
            client.connect(sockpath)
            client.sendall(b'{"command":["get_property","playback-time"],"request_id":42}\n')
            buffer = b""
            while len(buffer) < 32768:
                block = client.recv(4096)
                if not block:
                    break
                buffer += block
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    response = json.loads(line)
                    if response.get("request_id") == 42:
                        value = response.get("data")
                        return float(value) if isinstance(value, (int, float)) else None
    except (OSError, ValueError, TypeError):
        pass
    return None


def already_played(episode: Episode, record: dict) -> bool:
    if not isinstance(record, dict) or record.get("source_id", "anp") != episode.source_id:
        return False
    if record.get("id") == episode.identity:
        return True
    try:
        return parse_date(record["published"]) >= episode.published
    except (KeyError, AnpError, TypeError):
        return False


def play_roksan(paths: Paths, token: str, config: dict, episode: Episode | None, audio: Path,
                *, intro_message: str | None = None, intro_seconds: float = alarm_clock.SECONDS):
    client = roksan_output.Client().connect()
    with roksan_output.AudioServer(audio, client.local_address(), client.host) as server:
        # Serialize Play with Stop/output changes. Persist ownership first, even
        # if the player accepts Play but its HTTP response gets lost.
        with control_lock(paths):
            control = read_json(paths.control)
            if control.get("token") != token:
                raise Cancelled()
            write_json(paths.control, {**control, "remote": {"host": client.host, "url": server.url}})
            client.play(server.url, episode.title if episode else intro_message or "Wekker · Radio Journaal")
        began = False
        audible_since = None
        started = time.monotonic()
        try:
            while True:
                current = client.status()
                state = current.findtext("state", "stop")
                owned = current.findtext("streamUrl") == server.url
                try:
                    elapsed = float(current.findtext("secs", "0"))
                except ValueError:
                    elapsed = 0
                if owned and state in ("play", "stream") and current.findtext("mute") == "1":
                    client.request("/Volume?mute=0&tell_slaves=0")
                if owned and state in ("play", "stream") and elapsed >= 1 and not began:
                    began = True
                    audible_since = time.monotonic() - elapsed
                    if episode:
                        write_status(paths, "playing", "Playing on Roksan - Woonkamer", episode)
                        write_json(paths.played_for(episode.source_id), episode.to_dict())
                        notify(config, f"{episode.title}\nRoksan - Woonkamer · {local_time(episode.published)}")
                    else:
                        write_status(paths, "alarm", intro_message or f"Wekker · {alarm_clock.SECONDS} seconden", source_id=config["source"])
                if began and (not owned or state == "stop"):
                    if episode is None and (state != "stop" or time.monotonic() - audible_since < intro_seconds - 1):
                        # A stop/takeover during the alarm also cancels the news.
                        raise Cancelled()
                    return
                if not began and time.monotonic() - started > 20:
                    raise AnpError("Roksan kon de opname niet afspelen. Controleer of de streamer deze computer via het lokale netwerk kan bereiken.")
                if time.monotonic() - started > 15 * 60:
                    raise AnpError("Playback exceeded the 15-minute safety limit.")
                time.sleep(0.3)
        finally:
            # Never stop a station selected in another app while the bulletin ran.
            client.stop_owned(server.url)


def play_soundbar(paths: Paths, token: str, config: dict, episode: Episode | None, audio: Path,
                  *, intro_message: str | None = None, intro_seconds: float = alarm_clock.SECONDS):
    with soundbar_output.Client().connect() as client:
        with soundbar_output.AudioServer(audio, client.local_address(), client.host) as server:
            session_id, transport_id = client.launch_media_receiver()
            # Serialize Load with Stop/output changes. Persist ownership first, even
            # if the soundbar accepts Load before its response reaches us.
            with control_lock(paths):
                control = read_json(paths.control)
                if control.get("token") != token:
                    raise Cancelled()
                write_json(paths.control, {
                    **control,
                    "remote": {
                        "type": "soundbar",
                        "host": client.host,
                        "url": server.url,
                        "session_id": session_id,
                    },
                })
                load_req_id = client.load(
                    transport_id,
                    server.url,
                    episode.title if episode else intro_message or "Wekker · Radio Journaal",
                )
            began = False
            audible_since = None
            my_media_session_id = None
            started = time.monotonic()
            last_ping = started
            last_poll = started
            finished_cleanly = False
            try:
                while True:
                    now = time.monotonic()
                    if not began and now - started > 25:
                        raise AnpError(
                            "De soundbar kon de opname niet afspelen. Controleer of de soundbar deze computer via het lokale netwerk kan bereiken."
                        )
                    if now - started > 15 * 60:
                        raise AnpError("Playback exceeded the 15-minute safety limit.")
                    if now - last_ping >= 5.0:
                        client.send("receiver-0", soundbar_output.NS_HEARTBEAT, {"type": "PING"})
                        last_ping = now
                    if now - last_poll >= 1.5:
                        client.request_media_status(transport_id)
                        last_poll = now
                    msg = client.recv(timeout=0.4)
                    if msg is None:
                        continue
                    ns = msg["namespace"]
                    payload = msg["payload"]
                    mtype = payload.get("type")
                    if ns == soundbar_output.NS_MEDIA:
                        if mtype == "LOAD_FAILED" and payload.get("requestId") == load_req_id:
                            raise AnpError(
                                "De soundbar kon de opname niet afspelen. Controleer of de soundbar deze computer via het lokale netwerk kan bereiken."
                            )
                        if mtype == "MEDIA_STATUS":
                            statuses = payload.get("status", [])
                            if not statuses:
                                if began:
                                    if episode is None and (audible_since is None or time.monotonic() - audible_since < intro_seconds - 1):
                                        raise Cancelled()
                                    finished_cleanly = True
                                    return
                                continue
                            st = statuses[0]
                            cid = (st.get("media") or {}).get("contentId")
                            msid = st.get("mediaSessionId")
                            if cid == server.url:
                                my_media_session_id = msid
                                owned = True
                            elif cid:
                                owned = False
                            else:
                                owned = my_media_session_id is not None and msid == my_media_session_id
                            state = st.get("playerState", "IDLE")
                            idle_reason = st.get("idleReason")
                            elapsed = float(st.get("currentTime") or 0)
                            if owned and state == "PLAYING" and not began:
                                began = True
                                audible_since = time.monotonic() - elapsed
                                if episode:
                                    write_status(paths, "playing", "Playing on De soundbar", episode)
                                    write_json(paths.played_for(episode.source_id), episode.to_dict())
                                    notify(config, f"{episode.title}\nDe soundbar · {local_time(episode.published)}")
                                else:
                                    write_status(
                                        paths,
                                        "alarm",
                                        intro_message or f"Wekker · {alarm_clock.SECONDS} seconden",
                                        source_id=config["source"],
                                    )
                            if began and (not owned or state == "IDLE"):
                                if not owned:
                                    if episode is None:
                                        raise Cancelled()
                                    return
                                if idle_reason == "ERROR":
                                    raise AnpError("De soundbar kon de opname niet afspelen.")
                                if episode is None and idle_reason != "FINISHED" and (
                                    idle_reason in ("CANCELLED", "INTERRUPTED")
                                    or (audible_since is not None and time.monotonic() - audible_since < intro_seconds - 1)
                                ):
                                    raise Cancelled()
                                finished_cleanly = True
                                return
                    elif ns == soundbar_output.NS_RECEIVER and mtype == "RECEIVER_STATUS":
                        apps = payload.get("status", {}).get("applications", [])
                        if began and not any(a.get("sessionId") == session_id for a in apps):
                            if episode is None:
                                raise Cancelled()
                            return
            finally:
                # Keep the receiver session warm between alarm stages; stop it after
                # the final bulletin or on cancellation/error, only if still ours.
                if episode is not None or not finished_cleanly:
                    with contextlib.suppress(soundbar_output.SoundbarError):
                        client.stop_owned(server.url, session_id)


def play_computer(audio: Path, config: dict, on_started):
    player = None
    with tempfile.TemporaryDirectory(prefix=f"anp-{os.getuid()}-", dir="/tmp") as directory:
        sockpath = str(Path(directory) / "mpv.sock")
        try:
            command = ["mpv", "--no-config", "--load-scripts=no", "--ytdl=no",
                       "--no-video", "--audio-display=no", "--force-window=no",
                       "--no-terminal", "--really-quiet", "--keep-open=no",
                       "--resume-playback=no", "--save-position-on-quit=no",
                       "--demuxer=lavf", "--demuxer-lavf-format=mp3",
                       "--input-ipc-server=" + sockpath,
                       f"--volume={config['volume']}", "--", str(audio)]
            player = subprocess.Popen(command, stdin=subprocess.DEVNULL)
            began = False
            started = time.monotonic()
            while player.poll() is None:
                elapsed = mpv_time(sockpath)
                if elapsed is not None and elapsed >= 0.1 and not began:
                    began = True
                    on_started()
                if time.monotonic() - started > 15 * 60:
                    raise AnpError("Playback exceeded the 15-minute safety limit.")
                time.sleep(0.15)
            if player.returncode != 0:
                raise AnpError(f"mpv failed (exit {player.returncode}). Check your audio output and player.log.")
            if not began:
                on_started()
        finally:
            if player and player.poll() is None:
                player.terminate()
                try:
                    player.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    player.kill()
                    player.wait(timeout=2)


def run_worker(paths: Paths, token: str, if_new: bool, allow_stale: bool,
               source_id: str = "anp", output_id: str = "computer", alarm=False) -> int:
    config = dict(DEFAULTS)
    final_state, final_message = "idle", ""
    episode = None
    scratch = None
    code = 0

    def cancelled(_sig, _frame):
        raise Cancelled()

    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGINT, cancelled)
    try:
        with control_lock(paths):
            control = read_json(paths.control)
            if control.get("token") != token:
                return 0
        config = load_config(paths)
        config["source"] = source_id
        config["output"] = output_id
        if output_id == "computer" and not shutil.which("mpv"):
            raise AnpError("mpv is missing. Install it with: sudo pacman -S --needed mpv")
        if alarm:
            # Choose once, before the harp: crossing noon/evening during the
            # sequence must not change the greeting for this alarm occurrence.
            alarm_started_at = control.get("alarm_started_at")
            greeting_text, greeting_audio = alarm_clock.greeting(
                dt.datetime.fromisoformat(alarm_started_at) if alarm_started_at else None)
            if not alarm_clock.SOUND.is_file() or not greeting_audio.is_file():
                raise AnpError("Het wekgeluid ontbreekt. Installeer de plugin opnieuw.")
            write_status(paths, "loading", "Wekker starten", source_id=source_id)
            if output_id == "roksan":
                play_roksan(paths, token, config, None, alarm_clock.SOUND)
            elif output_id == "soundbar":
                play_soundbar(paths, token, config, None, alarm_clock.SOUND)
            else:
                play_computer(alarm_clock.SOUND, config, lambda: write_status(
                    paths, "alarm", f"Wekker · {alarm_clock.SECONDS} seconden", source_id=source_id))
            greeting_message = "Begroeting · " + greeting_text
            write_status(paths, "alarm", "Begroeting laden…", source_id=source_id)
            if output_id == "roksan":
                play_roksan(paths, token, config, None, greeting_audio,
                            intro_message=greeting_message, intro_seconds=alarm_clock.GREETING_SECONDS)
            elif output_id == "soundbar":
                play_soundbar(paths, token, config, None, greeting_audio,
                              intro_message=greeting_message, intro_seconds=alarm_clock.GREETING_SECONDS)
            else:
                play_computer(greeting_audio, config, lambda: write_status(
                    paths, "alarm", greeting_message, source_id=source_id))
            write_status(paths, "loading", "Finding newest bulletin", source_id=source_id)
        episode = resolve_latest(paths, config, allow_stale)
        if if_new and already_played(episode, read_json(paths.played_for(source_id))):
            final_message = "No new bulletin"
            return 0
        write_status(paths, "loading", "Downloading newest bulletin", episode)
        scratch = tempfile.TemporaryDirectory(prefix="anp-", dir=paths.cache)
        audio = Path(scratch.name) / "bulletin.mp3"
        download_audio(episode, audio, config["network_timeout"])
        if output_id == "roksan":
            write_status(paths, "loading", "Connecting to Roksan - Woonkamer", episode)
            play_roksan(paths, token, config, episode, audio)
            final_message = "Finished"
            return 0
        if output_id == "soundbar":
            write_status(paths, "loading", "Connecting to De soundbar", episode)
            play_soundbar(paths, token, config, episode, audio)
            final_message = "Finished"
            return 0
        def began_news():
            write_status(paths, "playing", "Playing newest bulletin", episode)
            write_json(paths.played_for(source_id), episode.to_dict())
            notify(config, f"{episode.title}\n{local_time(episode.published)}")
        play_computer(audio, config, began_news)
        final_message = "Finished"
    except (Cancelled, KeyboardInterrupt):
        final_message = "Stopped"
    except (AnpError, roksan_output.RoksanError, soundbar_output.SoundbarError, OSError, ValueError, urllib.error.URLError) as exc:
        final_state, final_message, code = "error", clean_text(str(exc), 1500), 1
        print(final_message, file=sys.stderr, flush=True)
        notify(config, final_message, error=True)
    finally:
        if scratch:
            scratch.cleanup()
        # Never overwrite a newer worker's state after a rapid Stop/Play sequence.
        with control_lock(paths):
            if read_json(paths.control).get("token") == token:
                write_status(paths, final_state, final_message, episode, source_id)
                # Preserve remote ownership after a network error, allowing Stop
                # to retry even though this worker has exited.
                if final_state != "error" or not read_json(paths.control).get("remote"):
                    write_json(paths.control, {})
    return code


def start(paths: Paths, toggle=False, if_new=False, allow_stale=False, foreground=False, alarm=False) -> int:
    with control_lock(paths):
        config = load_config(paths)
        source_id, output_id = config["source"], config["output"]
        alarm_now = dt.datetime.now().astimezone()
        alarm_key = alarm_clock.due_key(config, read_json(paths.alarm_last), alarm_now) if alarm else None
        if alarm and not alarm_key:
            return 0
        control = read_json(paths.control)
        if worker_alive(control):
            if toggle or alarm:
                stop_locked(paths)
                control = {}
            # A second Play never overlaps or interrupts an active bulletin.
            if not alarm:
                return 0
        if control.get("remote"):
            stop_locked(paths)
        token = secrets.token_hex(16)
        command = [sys.executable, str(Path(__file__).resolve()), "_worker", token,
                   "--source", source_id, "--output", output_id]
        if if_new:
            command.append("--if-new")
        if allow_stale:
            command.append("--allow-stale")
        if alarm:
            command.append("--alarm")
        # Bound the diagnostic log; do not retain downloaded audio.
        if paths.log.exists() and paths.log.stat().st_size > 1024 * 1024:
            paths.log.replace(paths.log.with_suffix(".log.1"))
        with paths.log.open("a") as log:
            worker = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                stdout=None if foreground else log, stderr=None if foreground else log,
                start_new_session=True, close_fds=True)
        stamp = proc_start(worker.pid)
        if not stamp:
            raise AnpError("The player worker could not start.")
        write_json(paths.control, {"pid": worker.pid, "start": stamp, "token": token,
                                   "source_id": source_id, "output_id": output_id, "alarm": alarm,
                                   "alarm_started_at": alarm_now.isoformat() if alarm else None})
        if alarm:
            write_json(paths.alarm_last, {"key": alarm_key, "started_at": alarm_now.astimezone(UTC).isoformat()})
        write_status(paths, "loading", "Finding newest bulletin", source_id=source_id)
    if foreground:
        try:
            return worker.wait()
        except KeyboardInterrupt:
            with control_lock(paths):
                if read_json(paths.control).get("token") == token:
                    stop_locked(paths)
            return 130
    return 0


def select_source(paths: Paths, source_id: str):
    if source_id not in SOURCES:
        raise AnpError("Unknown news source.")
    with control_lock(paths):
        config = load_config(paths)
        if config["source"] == source_id:
            return
        # A source change stops our player; choosing a source never starts audio.
        stop_locked(paths)
        write_json(paths.config / "config.json", {**config, "source": source_id})
        write_status(paths, "idle", "Ready", source_id=source_id)


def select_output(paths: Paths, output_id: str):
    if output_id not in OUTPUTS:
        raise AnpError("Unknown audio output.")
    with control_lock(paths):
        config = load_config(paths)
        if config["output"] == output_id:
            return
        stop_locked(paths)
        write_json(paths.config / "config.json", {**config, "output": output_id})
        write_status(paths, "idle", "Ready", source_id=config["source"])


def set_alarm(paths: Paths, enabled: bool | None = None, clock_time: str | None = None):
    if clock_time is not None:
        alarm_clock.validate_time(clock_time)
    with control_lock(paths):
        previous = load_config(paths)
        config = {**previous,
                  "alarm_enabled": previous["alarm_enabled"] if enabled is None else enabled,
                  "alarm_time": clock_time or previous["alarm_time"]}
        if not config["alarm_enabled"] and read_json(paths.control).get("alarm"):
            stop_locked(paths)
        try:
            alarm_clock.apply(paths.config, Path(__file__).resolve(), config)
            write_json(paths.config / "config.json", config)
        except (OSError, ValueError):
            with contextlib.suppress(OSError, ValueError):
                alarm_clock.apply(paths.config, Path(__file__).resolve(), previous)
            raise


def latest_is_unplayed(paths: Paths, latest: dict, now: dt.datetime | None = None) -> bool:
    """Only advertise a fresh, playable publication newer than listening history."""
    if not isinstance(latest, dict):
        return False
    try:
        source_id = latest.get("source_id", "anp")
        if source_id not in SOURCES:
            return False
        episode = Episode(latest["title"], checked_url(latest["url"]),
                          parse_date(latest["published"]), latest["guid"],
                          latest.get("source", "538-ANP"), source_id)
        if latest.get("id") != episode.identity:
            return False
        now = now or dt.datetime.now(UTC)
        if episode.published > now + dt.timedelta(minutes=2):
            return False
        select_latest([episode], load_config(paths)["max_age_minutes"], now)
        return not already_played(episode, read_json(paths.played_for(source_id)))
    except (AnpError, KeyError, TypeError, ValueError, AttributeError):
        return False


def status(paths: Paths) -> dict:
    config = load_config(paths)
    source_id, output_id = config["source"], config["output"]
    source = SOURCES[source_id]
    state = read_json(paths.status, {"state": "idle", "message": "Ready"})
    if state.get("state") in ("loading", "playing", "alarm") and not worker_alive(read_json(paths.control)):
        state["state"], state["message"] = "idle", "Ready"
    if state.get("source_id", "anp") != source_id:
        state = {"state": "idle", "message": "Ready"}
    kind = state.get("state", "idle")
    latest = read_json(paths.latest_for(source_id))
    if not isinstance(latest, dict):
        latest = {}
    new_available = latest_is_unplayed(paths, latest)
    # A completed/stopped worker can refer to an older bulletin than the feed.
    ep = (state.get("episode") if kind in ("loading", "playing", "error") else latest)
    ep = ep or latest or state.get("episode") or {}
    label = {"playing": "■ ", "alarm": "⏰ ", "loading": "… ", "error": "! "}.get(kind, "") + source["label"]
    if new_available:
        label = "● " + label
    message = ("New bulletin available (not played)" if new_available and kind == "idle"
               else state.get("message", ""))
    lines = [source["name"], "Audio: " + OUTPUTS[output_id]["name"], message]
    if config["alarm_enabled"]:
        lines += ["Wekker: dagelijks om " + config["alarm_time"]]
    if ep.get("title"):
        lines += [ep["title"], ep.get("published_local", ep.get("published", ""))]
    if new_available and kind != "idle":
        lines += ["New bulletin available (not played)"]
        if ep.get("id") != latest.get("id"):
            lines += [latest.get("title", ""),
                      latest.get("published_local", latest.get("published", ""))]
    check = read_json(paths.check_for(source_id))
    if check.get("error"):
        lines += ["Feed check failed: " + check["error"]]
    lines += ["Links klikken: open journaalpaneel"]
    sources = []
    for key, info in SOURCES.items():
        cached = read_json(paths.latest_for(key))
        if not isinstance(cached, dict):
            cached = {}
        sources.append({"id": key, **info, "selected": key == source_id,
                        "new_available": latest_is_unplayed(paths, cached),
                        "episode": cached, "error": read_json(paths.check_for(key)).get("error", "")})
    return {**state, "source_id": source_id, "source_name": source["name"],
            "alarm_enabled": config["alarm_enabled"], "alarm_time": config["alarm_time"],
            "alarm_next": alarm_clock.next_ring(config, read_json(paths.alarm_last)),
            "output_id": output_id, "output_name": OUTPUTS[output_id]["name"],
            "outputs": [{"id": key, **info, "selected": key == output_id}
                        for key, info in OUTPUTS.items()],
            "sources": sources, "episode": ep, "latest_episode": latest,
            "new_available": new_available, "text": label,
            "class": "new" if new_available and kind == "idle" else kind,
            "tooltip": "\n".join(clean_text(x, 1500) for x in lines if x)}


def autoplay(action: str) -> int:
    if not shutil.which("systemctl"):
        raise AnpError("Autoplay requires a systemd user session.")
    timer = "anp-journaal-autoplay.timer"
    args = {"on": ["enable", "--now", timer], "off": ["disable", "--now", timer],
            "status": ["status", "--no-pager", timer]}[action]
    return subprocess.run(["systemctl", "--user", *args]).returncode


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="command")
    for name in ("play", "toggle", "_worker"):
        p = sub.add_parser(name, help="Play/stop the newest bulletin" if name != "_worker" else argparse.SUPPRESS)
        if name == "_worker":
            p.add_argument("token")
            p.add_argument("--source", choices=SOURCES, default="anp")
            p.add_argument("--output", choices=OUTPUTS, default="computer")
            p.add_argument("--alarm", action="store_true")
        p.add_argument("--if-new", action="store_true", help="Do not repeat an already heard publication")
        p.add_argument("--allow-stale", action="store_true", help="Explicitly allow old news")
        p.add_argument("--foreground", action="store_true", help="Wait and report playback errors")
    sub.add_parser("stop", help="Stop only this app's playback")
    p = sub.add_parser("check", help="Refresh bulletin availability without audio or notifications")
    p.add_argument("--all", action="store_true", help="Check every news source independently")
    p = sub.add_parser("source", help="Show or select the news source (does not play audio)")
    p.add_argument("source_id", nargs="?", choices=SOURCES)
    p = sub.add_parser("output", help="Show or select computer/roksan/soundbar audio output (does not play audio)")
    p.add_argument("output_id", nargs="?", choices=OUTPUTS)
    p = sub.add_parser("alarm", help="Daily alarm: on/off, or set its HH:MM time")
    p.add_argument("setting", nargs="?")
    sub.add_parser("_alarm-fire", help=argparse.SUPPRESS)
    p = sub.add_parser("latest", help="Fetch and print the newest bulletin without playing")
    p.add_argument("--json", action="store_true")
    p.add_argument("--allow-stale", action="store_true")
    p = sub.add_parser("status", help="Local playback status; no network request")
    p.add_argument("--json", action="store_true")
    p.add_argument("--waybar", action="store_true")
    p = sub.add_parser("autoplay", help="Opt-in: check every minute and play each new bulletin once")
    p.add_argument("action", choices=("on", "off", "status"))
    p = sub.add_parser("doctor", help="Check dependencies, configuration and current feed")
    p.add_argument("--offline", action="store_true")
    sub.add_parser("uninstall", help="Remove installed integration; preserve preferences and history")
    args = parser.parse_args(argv)
    paths = None
    try:
        paths = Paths()
        command = args.command or "toggle"
        if command == "_worker":
            return run_worker(paths, args.token, args.if_new, args.allow_stale, args.source, args.output, args.alarm)
        if command == "_alarm-fire":
            return start(paths, foreground=True, alarm=True)
        if command in ("play", "toggle"):
            return start(paths, toggle=command == "toggle", if_new=getattr(args, "if_new", False),
                         allow_stale=getattr(args, "allow_stale", False),
                         foreground=getattr(args, "foreground", False))
        if command == "stop":
            with control_lock(paths):
                stop_locked(paths)
        elif command == "check":
            return check_sources(paths, load_config(paths), args.all)
        elif command == "source":
            if args.source_id:
                select_source(paths, args.source_id)
            print(load_config(paths)["source"])
        elif command == "output":
            if args.output_id:
                select_output(paths, args.output_id)
            print(load_config(paths)["output"])
        elif command == "alarm":
            if args.setting in ("on", "off"):
                set_alarm(paths, enabled=args.setting == "on")
            elif args.setting:
                set_alarm(paths, clock_time=args.setting)
            config = load_config(paths)
            print(json.dumps({"enabled": config["alarm_enabled"], "time": config["alarm_time"]}))
        elif command == "latest":
            ep = resolve_latest(paths, load_config(paths), args.allow_stale)
            print(json.dumps(ep.to_dict(), ensure_ascii=False, indent=2) if args.json
                  else f"{ep.title}\n{local_time(ep.published)}\n{ep.url}")
        elif command == "status":
            value = status(paths)
            if args.waybar:
                value = {"text": value["text"], "class": value["class"],
                         "tooltip": html.escape(value["tooltip"])}
            print(json.dumps(value, ensure_ascii=False) if args.json or args.waybar else value["tooltip"])
        elif command == "autoplay":
            return autoplay(args.action)
        elif command == "uninstall":
            installer = Path(__file__).with_name("install.py")
            if not installer.exists():
                raise AnpError("Use the original package's uninstall.sh to remove the installation.")
            return subprocess.run([sys.executable, str(installer), "--uninstall"]).returncode
        elif command == "doctor":
            config = load_config(paths)
            missing = [name for name in (("mpv",) if config["output"] == "computer" else ()) if not shutil.which(name)]
            print(f"Python: {sys.version.split()[0]} | mpv: {shutil.which('mpv') or 'MISSING'}")
            print(f"Configuration: {paths.config / 'config.json'}")
            print(f"Log: {paths.log}")
            print(f"Source: {SOURCES[config['source']]['name']}")
            print(f"Audio output: {OUTPUTS[config['output']]['name']}")
            print(f"Feed: {config['npo_latest_url'] if config['source'] == 'npo-radio1' else config['feed_url']}")
            if missing:
                raise AnpError("Missing dependency: " + ", ".join(missing))
            if not args.offline:
                if config["output"] == "roksan":
                    roksan_output.Client().connect()
                elif config["output"] == "soundbar":
                    soundbar_output.Client().connect().close()
                ep = resolve_latest(paths, config)
                print(f"Latest: {ep.title} | {local_time(ep.published)}")
            print("Checks passed" + (" (offline; feed not checked)" if args.offline else ""))
        return 0
    except (AnpError, roksan_output.RoksanError, soundbar_output.SoundbarError, OSError, ValueError) as exc:
        print(f"ANP Journaal: {exc}", file=sys.stderr)
        if paths and (args.command or "toggle") in ("play", "toggle", "latest"):
            with contextlib.suppress(Exception):
                notify(DEFAULTS, str(exc), error=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
