#!/usr/bin/env python3
"""Small, dependency-free BluOS client for this machine's living-room Roksan."""

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


DEVICE_NAME = "Roksan - Woonkamer"
DEVICE_MAC = "905682022D81"
HOSTS = ("Roksan-Woonkamer.local", "192.168.1.113")
PORT = 11000
TIMEOUT = 4
RADIO_SCHEMES = ("TuneIn:", "Airable:", "RadioParadise:", "http://", "https://")


class RadioError(Exception):
    pass


def stream_key(url):
    """Match a TuneIn favourite to its preset despite different stream metadata."""
    match = re.match(r"TuneIn:(s\d+)(?:/|$)", url)
    return "TuneIn:" + match[1] if match else url


def radio_play_path(path):
    parts = urllib.parse.urlsplit(path)
    query = urllib.parse.parse_qs(parts.query)
    url = query.get("url", [""])[0]
    if (parts.scheme or parts.netloc or parts.path != "/Play"
            or parts.fragment or not url.startswith(RADIO_SCHEMES)):
        raise RadioError("This favourite does not contain a radio playback URL.")
    return path


def station_from_item(item, source):
    path = item.get("playURL", "")
    if item.get("type") != "audio" or not path:
        return None
    try:
        radio_play_path(path)
    except RadioError:
        return None
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)["url"][0]
    # TuneIn podcast episodes use t/p identifiers; station favourites use s.
    if url.startswith("TuneIn:") and not re.match(r"TuneIn:s\d+(?:/|$)", url):
        return None
    return {"id": stream_key(url), "name": item.get("text", "Radio"),
            "path": path, "source": source}


def preset_stations(root):
    stations = []
    for item in root.iter("preset"):
        url = item.get("url", "")
        if not url.startswith(RADIO_SCHEMES):
            continue
        if url.startswith("TuneIn:") and not re.match(r"TuneIn:s\d+(?:/|$)", url):
            continue
        stations.append({"id": stream_key(url), "name": item.get("name", "Radio"),
                         "path": "/Play?" + urllib.parse.urlencode({"url": url}),
                         "source": "BluOS preset"})
    return stations


class Client:
    def __init__(self, hosts=HOSTS, state_file=None):
        self.hosts = hosts
        self.base = None
        self.identity = None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.state_file = state_file or Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "omarchy/roksan-radio.json"

    def remembered_station(self):
        try:
            saved = json.loads(self.state_file.read_text())
            radio_play_path(saved["path"])
            return saved
        except (OSError, ValueError, TypeError, KeyError, RadioError):
            return {}

    def remember(self, path, name=""):
        radio_play_path(path)
        temporary = None
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=self.state_file.parent, delete=False) as output:
                temporary = Path(output.name)
                json.dump({"path": path, "name": name}, output)
            temporary.replace(self.state_file)
        except OSError as error:
            raise RadioError("Could not remember the station for Play after Stop.") from error
        finally:
            if temporary and temporary.exists():
                temporary.unlink()

    def request(self, path):
        try:
            with self.opener.open(self.base + path, timeout=TIMEOUT) as response:
                root = ET.fromstring(response.read(2 * 1024 * 1024))
        except (OSError, ValueError, ET.ParseError, urllib.error.URLError) as error:
            raise RadioError("Roksan is not responding. Check its power and network connection.") from error
        if root.tag.lower() == "error":
            raise RadioError(root.findtext("message") or "BluOS could not complete the request.")
        return root

    def connect(self):
        for host in self.hosts:
            self.base = f"http://{host}:{PORT}"
            try:
                identity = self.request("/SyncStatus")
            except RadioError:
                continue
            mac = re.sub(r"[^0-9A-F]", "", identity.get("mac", "").upper())
            if identity.tag != "SyncStatus" or mac != DEVICE_MAC:
                continue
            self.identity = identity
            return
        raise RadioError("Roksan - Woonkamer is offline or could not be identified. Check its power and network connection.")

    def status(self):
        root = self.request("/Status")
        if root.tag != "status":
            raise RadioError("BluOS returned an unexpected playback status.")
        def number(key, default=0):
            try:
                return int(root.findtext(key, str(default)))
            except ValueError:
                return default
        remembered = self.remembered_station() if root.findtext("state") == "stop" else {}
        last_url = urllib.parse.parse_qs(urllib.parse.urlsplit(remembered.get("path", "")).query).get("url", [""])[0]
        return {"ok": True, "device": self.identity.get("name", DEVICE_NAME),
                "state": root.findtext("state", "stop"),
                "volume": number("volume"), "muted": root.findtext("mute") == "1",
                "station": root.findtext("title1") or remembered.get("name", ""),
                "track": root.findtext("title2", ""),
                "station_id": stream_key(root.findtext("streamUrl") or last_url),
                "seconds": number("secs"), "format": root.findtext("streamFormat", "")}

    def favourites(self):
        stations, warnings = [], []
        try:
            menu = self.request("/Browse?" + urllib.parse.urlencode({"key": "TuneIn:"}))
            keys = [item.get("browseKey") for item in menu.iter("item")
                    if item.get("browseKey") and
                    ("url=presets" in urllib.parse.unquote(item.get("browseKey", ""))
                     or re.search(r"favou?rites|favorieten", item.get("text", ""), re.I))]
            pending, visited = list(keys), set()
            while pending and len(visited) < 24:
                key = pending.pop(0)
                if key in visited:
                    continue
                visited.add(key)
                page = self.request("/Browse?" + urllib.parse.urlencode({"key": key}))
                for item in page.iter("item"):
                    station = station_from_item(item, "TuneIn favourite")
                    if station:
                        stations.append(station)
                    elif item.get("type") == "link" and item.get("browseKey"):
                        pending.append(item.get("browseKey"))
                if page.get("nextKey"):
                    pending.append(page.get("nextKey"))
            if pending:
                warnings.append("Some favourite folders could not be loaded.")
        except RadioError:
            warnings.append("TuneIn favourites are temporarily unavailable.")
        try:
            stations.extend(preset_stations(self.request("/Presets")))
        except RadioError:
            warnings.append("BluOS presets are temporarily unavailable.")
        unique = {station["id"]: station for station in reversed(stations)}
        if not unique and warnings:
            raise RadioError(" ".join(warnings))
        return {"ok": True, "stations": sorted(unique.values(), key=lambda item: item["name"].casefold()),
                "warning": " ".join(warnings)}

    def control(self, action, path=None):
        if action == "station":
            self.request(radio_play_path(path or ""))
            name = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query).get("title", [""])[0]
            self.remember(path, name)
        elif action == "stop":
            before = self.request("/Status")
            url = before.findtext("streamUrl", "")
            if url.startswith(RADIO_SCHEMES):
                self.remember("/Play?" + urllib.parse.urlencode({"url": url}), before.findtext("title1", ""))
            self.request("/Stop")
        elif action == "play":
            before = self.request("/Status")
            saved = self.remembered_station()
            if before.findtext("state") == "stop" and not before.findtext("streamUrl") and saved:
                self.request(saved["path"])
            else:
                self.request("/Play")
        elif action == "pause":
            self.request("/Pause")
        elif action in ("volume-up", "volume-down"):
            self.request("/Volume?" + urllib.parse.urlencode({
                "db": 2 if action == "volume-up" else -2, "tell_slaves": 0}))
        else:
            raise RadioError("Unknown radio command.")
        # Explicit Play/selection should be audible even if another controller muted it.
        if action in ("play", "station"):
            status = self.status()
            if status["muted"]:
                self.request("/Volume?mute=0&tell_slaves=0")
        return {"ok": True, "action": action}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "favourites", "station", "play", "pause", "stop", "volume-up", "volume-down"))
    parser.add_argument("path", nargs="?")
    args = parser.parse_args()
    try:
        client = Client()
        client.connect()
        if args.action == "status":
            result = client.status()
        elif args.action == "favourites":
            result = client.favourites()
        else:
            result = client.control(args.action, args.path)
    except RadioError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
