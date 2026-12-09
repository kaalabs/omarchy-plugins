"""BluOS playback and a short-lived, single-file MP3 server for the Roksan."""
from __future__ import annotations

import contextlib
import http.server
import queue
import re
import secrets
import socket
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

DEVICE_NAME = "Roksan - Woonkamer"
DEVICE_MAC = "905682022D81"
HOSTS = ("Roksan-Woonkamer.local", "192.168.1.123")
PORT = 11000
STREAM_PORT = 18765
TIMEOUT = 2


class RoksanError(Exception):
    pass


def resolve_host(host: str) -> str:
    # libc's mDNS timeout can greatly exceed an HTTP socket timeout.
    try:
        socket.inet_aton(host)
        return host
    except OSError:
        pass
    result = queue.Queue()

    def resolve():
        try:
            result.put(socket.gethostbyname(host))
        except OSError:
            result.put(None)

    threading.Thread(target=resolve, daemon=True).start()
    try:
        address = result.get(timeout=TIMEOUT)
    except queue.Empty:
        address = None
    if not address:
        raise RoksanError(f"Cannot resolve {host}.")
    return address


class Client:
    def __init__(self, hosts=HOSTS, port=PORT):
        self.hosts, self.port = hosts, port
        self.host = ""
        self.base = ""
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, path: str):
        try:
            with self.opener.open(self.base + path, timeout=TIMEOUT) as response:
                root = ET.fromstring(response.read(128 * 1024))
        except (OSError, ValueError, ET.ParseError) as exc:
            raise RoksanError("Roksan - Woonkamer reageert niet. Controleer de stroom en netwerkverbinding.") from exc
        if root.tag.lower() == "error":
            raise RoksanError(root.findtext("message") or "Roksan kon de opdracht niet uitvoeren.")
        return root

    def connect(self):
        for host in self.hosts:
            try:
                self.host = resolve_host(host)
                self.base = f"http://{self.host}:{self.port}"
                identity = self.request("/SyncStatus")
                mac = re.sub(r"[^0-9A-F]", "", identity.get("mac", "").upper())
                if identity.tag == "SyncStatus" and mac == DEVICE_MAC:
                    return self
            except RoksanError:
                continue
        raise RoksanError("Roksan - Woonkamer is offline of niet herkend. Controleer de stroom en netwerkverbinding.")

    def status(self):
        root = self.request("/Status")
        if root.tag != "status":
            raise RoksanError("Roksan gaf een ongeldige afspeelstatus terug.")
        return root

    def play(self, url: str, title: str):
        self.request("/Play?" + urllib.parse.urlencode({"url": url, "title": title}))

    def stop_owned(self, url: str):
        # A phone or the radio widget may have taken over since this bulletin began.
        current = self.status()
        if current.findtext("streamUrl") == url and current.findtext("state") != "stop":
            self.request("/Stop")

    def local_address(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((self.host, self.port))
            return route.getsockname()[0]


def stop_session(session: dict):
    if session.get("host") and session.get("url"):
        client = Client(hosts=(session["host"],))
        client.connect()
        client.stop_owned(session["url"])


class AudioServer:
    """Expose exactly one recording to exactly the verified player, with ranges."""
    def __init__(self, audio: Path, local_address: str, peer: str, port=STREAM_PORT):
        payload = audio.read_bytes()
        path = "/" + secrets.token_urlsafe(24) + "/bulletin.mp3"

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.serve(head=True)

            def do_GET(self):
                self.serve(head=False)

            def serve(self, head):
                if self.client_address[0] != peer or self.path != path:
                    self.send_error(404)
                    return
                size = len(payload)
                start, end = 0, size - 1
                value = self.headers.get("Range")
                if value:
                    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
                    if not match or not any(match.groups()):
                        self.send_error(416)
                        return
                    first, last = match.groups()
                    if first:
                        start = int(first)
                        end = min(int(last), size - 1) if last else size - 1
                    else:
                        start = max(0, size - int(last))
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                self.send_response(206 if value else 200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Cache-Control", "no-store")
                if value:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if not head:
                    with contextlib.suppress(OSError):
                        self.wfile.write(payload[start:end + 1])

            def log_message(self, *_):
                pass

        class Server(http.server.ThreadingHTTPServer):
            def get_request(self):
                connection, address = super().get_request()
                connection.settimeout(5)
                return connection, address

        self.server = Server((local_address, port), Handler)
        self.url = f"http://{local_address}:{self.server.server_port}{path}"
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.1}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
